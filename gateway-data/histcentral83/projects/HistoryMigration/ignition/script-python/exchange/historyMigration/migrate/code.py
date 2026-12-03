"""History Migration engine (Ignition 8.3.8+).

Tools (names match exchange.historyMigration.jobs.TOOLS):
	InternalMigrator  SQL Historian -> same database, another system/provider (server-side copy).
	CrossDBMigrator   SQL Historian -> SQL Historian in another database.
	SqlToNative       SQL Historian tables -> any historian provider via system.historian.storeDataPoints.
	NativeMigrator    Any historian provider -> any historian provider (queryRawPoints -> storeDataPoints).
	CsvMigrator       CSV file -> any historian provider.
	VirtualMigrator   Re-points historical paths in place (system.historian.updateRegisteredNodePath).

Start every tool with startMigration(tool, config, sessionId, resume). The config is a plain
JSON-serialisable dict (see each class docstring); it is saved with the job so a paused or
interrupted job resumes with exactly the same inputs.
"""
import csv
import os
import shutil
import java.lang
import java.util

logger = system.util.getLogger("exchange.historyMigration.script.migrate.Migrate")

NQ_ROOT = "Exchange/HistoryMigration/"
DAY_MS = 86400000
STORE_ATTEMPTS = 5
STORE_BACKOFF_MS = 2000
# Adaptive read windows for tools that store through system.historian (one store call per window)
MIN_WINDOW_MS = 60000
MAX_WINDOW_MS = 31 * DAY_MS
TIMESTAMP_INDEX_SUFFIX = "t_stampndx"
# CREATE TABLE query per database dialect (CrossDB/CreateSchema/<name>); other dialects cannot be SQL targets
CREATE_SCHEMA_QUERIES = {"mssql": "Mssql", "postgresql": "PostgreSql", "mysql": "MySql", "mariadb": "MariaDb", "sqlite": "Sqlite"}

# Rows per multi-row INSERT, bounded by each driver's bind-parameter limit (7 parameters per row)
MAX_ROWS_PER_STATEMENT = {
	"mssql": 280,
	"postgresql": 4000,
	"mysql": 5000,
	"mariadb": 5000,
	"sqlite": 140,
	"generic": 100,
}

try:
	from com.inductiveautomation.ignition.common.sqltags.model.types import DataQuality
except ImportError:
	DataQuality = None

_qualityCache = {192: 192}


class HistorianStoreError(Exception):
	"""Raised when a historian rejects a write after every retry."""


# =============================================================================
# HELPERS
# =============================================================================
def legacyQualityToUserCode(dataIntegrity):
	"""Convert a SQL Historian dataintegrity value to the user code storeDataPoints expects.

	The SQL Historian stores legacy DataQuality ints (192 = Good). storeDataPoints reads
	QualityCode user codes. 192 is the same in both; other values must be translated.

	Args:
		dataIntegrity (int): Value from a sqlt_data_* dataintegrity column.

	Returns:
		int: The QualityCode user code.
	"""
	if dataIntegrity is None:
		return 192
	value = int(dataIntegrity)
	if value in _qualityCache:
		return _qualityCache[value]
	converted = value
	if DataQuality is not None:
		try:
			converted = int(DataQuality.getQualityFor(value).getQualityCode().getUserCode())
		except (Exception, java.lang.Throwable):
			converted = value
	_qualityCache[value] = converted
	return converted


def _isGoodResult(result):
	"""Return True when a system.historian write result reports Good."""
	if result is None:
		return False
	if isinstance(result, (list, tuple)) or hasattr(result, "__iter__") and not hasattr(result, "isGood"):
		return all(_isGoodResult(item) for item in result)
	if hasattr(result, "isGood"):
		return bool(result.isGood())
	return False


def storeDataPoints(paths, values, timestamps, qualities, log=None):
	"""Store points and verify the historian accepted them.

	system.historian.storeDataPoints reports failures through its returned QualityCode
	instead of raising, so the result is checked and the write retried with backoff.

	Args:
		paths (list): Fully qualified historical paths.
		values (list): Values.
		timestamps (list): java.util.Date timestamps.
		qualities (list): QualityCode user codes (192 = Good).
		log (Logger): Logger for retry messages.

	Returns:
		int: Number of points accepted.

	Raises:
		HistorianStoreError: If the write is still rejected after STORE_ATTEMPTS tries.
	"""
	if not paths:
		return 0
	log = log or logger
	lastResult = None
	for attempt in range(STORE_ATTEMPTS):
		try:
			lastResult = system.historian.storeDataPoints(paths=paths, values=values, timestamps=timestamps, qualities=qualities, blockForResult=True)
			if _isGoodResult(lastResult):
				return len(paths)
		except (Exception, java.lang.Throwable), error:
			lastResult = error
		log.warn("Historian write of %d points to %s rejected (%s); attempt %d of %d." % (
			len(paths), paths[0], lastResult, attempt + 1, STORE_ATTEMPTS))
		java.lang.Thread.sleep(STORE_BACKOFF_MS * (attempt + 1))
	raise HistorianStoreError("Historian rejected %d points for %s: %s" % (len(paths), paths[0], lastResult))


def _nextWindow(windowMs, rows, batchSize):
	"""Return the next read window: double it while windows are sparse, halve it when dense.

	Each system.historian store call has a fixed cost (about a second on the Core
	Historian), so sparse data in small windows is slow; dense data in big windows uses
	memory. Growth is at most 2x per window and capped at MAX_WINDOW_MS.
	"""
	if rows > batchSize * 2:
		return max(windowMs / 2, MIN_WINDOW_MS)
	if rows < batchSize / 4:
		return min(windowMs * 2, max(MAX_WINDOW_MS, windowMs))
	return windowMs


def _datasetRows(dataset):
	"""Return a PyDataSet for iteration by column name."""
	if dataset is None:
		return []
	return system.dataset.toPyDataSet(dataset)


def _toMillis(value):
	"""Return epoch milliseconds for a Date or a number, or None."""
	if value is None:
		return None
	if hasattr(value, "getTime"):
		return long(value.getTime())
	return long(value)


def _countText(count, noun):
	"""Return a count with a thousands separator and a singular or plural noun, such as "1 row" or "2,500 rows"."""
	return "{:,} {}{}".format(int(count), noun, "" if int(count) == 1 else "s")


def _formatMillis(value):
	return system.date.format(system.date.fromMillis(long(value)), "yyyy-MM-dd HH:mm")


# =============================================================================
# BASE CLASSES
# =============================================================================
class BaseMigrator(object):
	"""Shared job control, progress reporting and named-query access."""

	toolName = None

	def __init__(self, config, sessionId=None):
		self.config = dict(config or {})
		self.sessionId = sessionId
		self.project = system.util.getProjectName()
		self.logger = system.util.getLogger("exchange.historyMigration.script.migrate.%s" % self.toolName)
		self.startTime = system.date.now()
		self.lastMessageMs = 0
		self.totalRows = 0
		self.failedRows = 0
		self.warnings = []

	# --- named queries ---------------------------------------------------------
	# Keyword arguments: execUpdate's 4th positional argument is getKey, not project
	def _select(self, path, parameters, tx=None):
		return _datasetRows(system.db.execQuery(path=NQ_ROOT + path, parameters=parameters, tx=tx, project=self.project))

	def _update(self, path, parameters, tx=None):
		return system.db.execUpdate(path=NQ_ROOT + path, parameters=parameters, tx=tx, project=self.project)

	def _scalar(self, path, parameters, tx=None):
		return system.db.execScalar(path=NQ_ROOT + path, parameters=parameters, tx=tx, project=self.project)

	# --- job control -------------------------------------------------------------
	def _control(self, tagIndex, lastTimestamp, step, message):
		"""Record progress, send a throttled UI update, and stop if the user asked."""
		exchange.historyMigration.jobs.checkpoint(self.toolName, tagIndex=tagIndex, lastTimestamp=lastTimestamp,
			totalRows=self.totalRows, failedRows=self.failedRows, message=message)
		self._sendUpdate(step, message)
		try:
			exchange.historyMigration.jobs.checkControl(self.toolName)
		except (exchange.historyMigration.jobs.JobPaused, exchange.historyMigration.jobs.JobCancelled):
			exchange.historyMigration.jobs.checkpoint(self.toolName, tagIndex=tagIndex, lastTimestamp=lastTimestamp,
				totalRows=self.totalRows, failedRows=self.failedRows, force=True)
			raise

	def _sendUpdate(self, step, message, status="Running", force=False):
		"""Send a jobProgress message to the session that started the job (at most once a second)."""
		if not self.sessionId:
			return
		nowMs = system.date.toMillis(system.date.now())
		if not force and nowMs - self.lastMessageMs < 1000:
			return
		self.lastMessageMs = nowMs
		payload = {
			"tool": self.toolName,
			"status": status,
			"step": step,
			"message": message,
			"totalRows": self.totalRows,
			"failedRows": self.failedRows,
			"elapsedMs": system.date.millisBetween(self.startTime, system.date.now()),
		}
		try:
			system.perspective.sendMessage("exchange.historyMigration.jobProgress", payload, scope="session", sessionId=self.sessionId)
		except (Exception, java.lang.Throwable), error:
			self.logger.debug("Progress message not delivered: %s" % error)

	def _complete(self, sourceName, sourceType, targetName, targetType):
		"""Mark the job complete and write the benchmarking row."""
		message = "Complete: %s migrated." % _countText(self.totalRows, "row")
		if self.failedRows:
			message += " %s rejected (see gateway log)." % _countText(self.failedRows, "row")
		if self.warnings:
			message += " Warnings: " + " | ".join(self.warnings[:5])
		exchange.historyMigration.jobs.logMigrationMetrics(self.toolName, sourceName, sourceType, targetName, targetType,
			self.startTime, self.totalRows, self.config)
		exchange.historyMigration.jobs.finishJob(self.toolName, exchange.historyMigration.jobs.STATUS_COMPLETE, message,
			self.totalRows, self.failedRows)
		self.logger.info(message)
		return self.totalRows

	def run(self, state):
		"""Run the job. state is exchange.historyMigration.jobs.getState(tool)."""
		raise NotImplementedError()


class SqlSourceMigrator(BaseMigrator):
	"""Base for tools that read a SQL Historian's partition tables directly."""

	def __init__(self, config, sessionId=None):
		super(SqlSourceMigrator, self).__init__(config, sessionId)
		self.sourceDatabase = self.config.get("sourceDatabase") or self.config.get("database")
		self.sourceMap = dict(self.config.get("sourceMap") or {})
		self.tagMapList = [dict(item) for item in (self.config.get("tagMapList") or [])]
		self.chunkSizeMs = long(self.config.get("chunkSizeMs") or DAY_MS)
		self.retireSourceTags = bool(self.config.get("retireSourceTags", False))
		self.sourceDialect = exchange.historyMigration.gatewayConfig.getDialect(self.sourceDatabase)
		if self.sourceDialect == "oracle":
			raise ValueError("Oracle SQL Historian databases are not supported.")
		self.sourcePartitions = self._fetchPartitions(self.sourceDatabase)
		self.sourceTables = self._sourceTables()

	def _fetchPartitions(self, database):
		"""Return every data partition row (blocksize 0) in a historian database."""
		rows = self._select("Migration/GetAllPartitions", {"database": database})
		return [{"pname": row["pname"], "drvid": row["drvid"], "start": _toMillis(row["start_time"]), "end": _toMillis(row["end_time"])} for row in rows]

	def _sourceTables(self):
		"""Return the distinct source tables for the source system, oldest first."""
		systemId = self.sourceMap.get("physicalid")
		earliest = {}
		for partition in self.sourcePartitions:
			if partition["drvid"] != systemId:
				continue
			current = earliest.get(partition["pname"])
			if current is None or partition["start"] < current:
				earliest[partition["pname"]] = partition["start"]
		return sorted(earliest.keys(), key=lambda name: earliest[name])

	def _tagRanges(self, oldTagId, resumeMs=None):
		"""Yield (table, startMs, endMs) for the data a tag actually has in each source table.

		Bounds come from MIN/MAX(t_stamp), so empty stretches of a 50-year single-table
		partition are never scanned.
		"""
		for table in self.sourceTables:
			bounds = self._select("TagData/GetTagTimeBounds", {"database": self.sourceDatabase, "tableName": table, "tagId": oldTagId})
			if not bounds or bounds[0]["min_t"] is None:
				continue
			start = _toMillis(bounds[0]["min_t"])
			end = _toMillis(bounds[0]["max_t"]) + 1
			if resumeMs is not None:
				start = max(start, resumeMs)
			if start < end:
				yield table, start, end

	def _sourceTagEntity(self, tagId):
		rows = self._select("Migration/GetTagEntity", {"database": self.sourceDatabase, "tagId": tagId})
		return rows[0] if rows else None

	def _retireSourceTag(self, oldTagId):
		if not self.retireSourceTags:
			return
		try:
			self._update("Migration/RetireSourceTag", {"database": self.sourceDatabase, "oldTagId": oldTagId,
				"timestamp": system.date.toMillis(system.date.now())})
		except (Exception, java.lang.Throwable), error:
			self.warnings.append("Could not retire source tag %s" % oldTagId)
			self.logger.error("Failed to retire source tag id %s: %s" % (oldTagId, error))


class SqlTargetMigrator(SqlSourceMigrator):
	"""Base for SQL Historian -> SQL Historian tools (Internal and Cross-DB)."""

	def __init__(self, config, sessionId=None):
		super(SqlTargetMigrator, self).__init__(config, sessionId)
		self.targetMap = dict(self.config.get("targetMap") or {})
		self.targetDatabase = self.config.get("targetDatabase") or self.sourceDatabase
		self.targetDialect = exchange.historyMigration.gatewayConfig.getDialect(self.targetDatabase)
		if self.targetDialect == "oracle":
			raise ValueError("Oracle SQL Historian databases are not supported.")
		if self.targetDialect not in CREATE_SCHEMA_QUERIES:
			raise ValueError("Database '%s' is not a supported target. The SQL tools write to SQL Server, PostgreSQL, MySQL, MariaDB and SQLite." % self.targetDatabase)
		if self.targetDatabase == self.sourceDatabase:
			targetPartitions = self.sourcePartitions
		else:
			targetPartitions = self._fetchPartitions(self.targetDatabase)
		self.router = PartitionRouter(self, self.targetDatabase, self.targetDialect, self.targetMap.get("physicalid"),
			targetPartitions, self.sourceMap.get("physicalid"), self.sourcePartitions)

	def _copyRange(self, sourceTable, targetTable, tagMap, start, end):
		"""Copy one tag's rows in [start, end) and return the number of rows moved."""
		raise NotImplementedError()

	def _copyAnnotations(self, tagMap):
		raise NotImplementedError()

	def run(self, state):
		startIndex = state.get("tagIndex") or 0
		resumeMs = state.get("lastTimestamp")
		self.totalRows = state.get("totalRows") or 0
		self.failedRows = state.get("failedRows") or 0
		tagCount = len(self.tagMapList)
		for tagIndex in range(startIndex, tagCount):
			tagMap = self.tagMapList[tagIndex]
			label = "Tag %d/%d" % (tagIndex + 1, tagCount)
			minMigrated = None
			maxMigrated = None
			for sourceTable, start, end in self._tagRanges(tagMap["oldId"], resumeMs):
				current = start
				while current < end:
					self._control(tagIndex, current, "Moving Data", "%s - %s" % (label, _formatMillis(current)))
					targetTable, windowEnd = self.router.route(current, sourceTable)
					# Never let a chunk cross the end of the target partition that owns its start
					chunkEnd = min(current + self.chunkSizeMs, end, windowEnd)
					self.totalRows += self._copyRange(sourceTable, targetTable, tagMap, current, chunkEnd)
					minMigrated = current if minMigrated is None else min(minMigrated, current)
					maxMigrated = chunkEnd - 1
					current = chunkEnd
			resumeMs = None
			self._finishTag(tagMap, minMigrated, maxMigrated)
			self._control(tagIndex + 1, None, "Moving Data", "%s done" % label)
		return self._complete(self.sourceDatabase, self.sourceDialect, self.targetDatabase, self.targetDialect)

	def _finishTag(self, tagMap, minMigrated, maxMigrated):
		"""Fix sqlth_te lineage dates, copy annotations, optionally retire the source tag."""
		self._copyAnnotations(tagMap)
		target = self._targetTagEntity(tagMap["newId"])
		if target is None:
			self.warnings.append("Target tag id %s not found in sqlth_te" % tagMap["newId"])
			return
		source = self._sourceTagEntity(tagMap["oldId"])
		# A te row is only read between created and retired, so created must not be after the first migrated value
		candidates = [value for value in (_toMillis(target["created"]), _toMillis(source["created"]) if source else None, minMigrated) if value is not None]
		if candidates:
			earliest = min(candidates)
			if target["created"] is None or earliest < _toMillis(target["created"]):
				self._update("Migration/UpdateCreatedDate", {"database": self.targetDatabase, "tagId": tagMap["newId"], "createdDate": earliest})
		if target["retired"] is not None and maxMigrated is not None and _toMillis(target["retired"]) <= maxMigrated:
			message = "Target tag %s is retired at %s, before the last migrated value; later rows will not trend" % (
				target["tagpath"], _formatMillis(target["retired"]))
			self.warnings.append(message)
			self.logger.warn(message)
		self._retireSourceTag(tagMap["oldId"])

	def _targetTagEntity(self, tagId):
		rows = self._select("Migration/GetTagEntity", {"database": self.targetDatabase, "tagId": tagId})
		return rows[0] if rows else None


class PartitionRouter(object):
	"""Find, or create and register, the target partition that owns a timestamp.

	Ignition reads a partition table only between the start_time and end_time of its
	sqlth_partitions rows, so every migrated row must land inside a registered window.
	A single table can have several rows (extra windows), which is how older history is
	made visible in a single-table (partitioning disabled) historian.
	"""

	def __init__(self, migrator, database, dialect, systemId, partitions, sourceSystemId, sourcePartitions):
		if systemId is None:
			raise ValueError("Target system id (physicalid) is required.")
		self.migrator = migrator
		self.database = database
		self.dialect = dialect
		self.systemId = systemId
		self.sourceSystemId = sourceSystemId
		self.rows = [dict(row) for row in partitions if row["drvid"] == systemId]
		self._closeGaps()
		self.knownTables = set([row["pname"] for row in partitions])
		self.sourceRows = [row for row in sourcePartitions if row["drvid"] == sourceSystemId]
		self.singleTable = "sqlth_%s_data" % systemId
		self.singleTableMode = any(row["pname"] == self.singleTable for row in self.rows)

	def route(self, timestampMs, sourceTable):
		"""Return (targetTable, windowEndMs) for the partition that owns timestampMs."""
		for row in self.rows:
			if row["start"] <= timestampMs < row["end"]:
				return row["pname"], row["end"]
		sourceRow = None
		for row in self.sourceRows:
			if row["pname"] == sourceTable and row["start"] <= timestampMs < row["end"]:
				sourceRow = row
				break
		earlierEnds = [row["end"] for row in self.rows if row["end"] <= timestampMs]
		laterStarts = [row["start"] for row in self.rows if row["start"] > timestampMs]
		floor = min(sourceRow["start"], timestampMs) if sourceRow else timestampMs
		windowStart = max(earlierEnds) if earlierEnds else floor
		if laterStarts:
			windowEnd = min(laterStarts)
		elif sourceRow and sourceRow["end"] > timestampMs:
			windowEnd = sourceRow["end"]
		else:
			windowEnd = timestampMs + 30L * DAY_MS
		if self.singleTableMode:
			table = self.singleTable
		else:
			table = self._targetName(sourceTable)
		self._ensureTable(table)
		# The historian reads each window with t_stamp >= start AND t_stamp <= end, so two windows
		# of the same table must not share an endpoint or a row on it is returned twice
		storedStart, storedEnd = windowStart, windowEnd
		if any(row["pname"] == table and row["end"] == windowStart for row in self.rows):
			storedStart += 1
		if any(row["pname"] == table and row["start"] == windowEnd for row in self.rows):
			storedEnd -= 1
		if storedStart <= storedEnd:
			self.migrator._update("Migration/RegisterPartition", {"database": self.database, "partitionName": table, "driverId": self.systemId,
				"startTime": storedStart, "endTime": storedEnd})
			self.migrator.logger.info("Registered partition window %s [%s, %s] in %s." % (table, _formatMillis(storedStart), _formatMillis(storedEnd), self.database))
		self.rows.append({"pname": table, "drvid": self.systemId, "start": windowStart, "end": windowEnd})
		return table, windowEnd

	def _closeGaps(self):
		"""Treat same-table windows stored 1 ms apart (see route) as contiguous half-open windows."""
		starts = set([(row["pname"], row["start"]) for row in self.rows])
		for row in self.rows:
			if row["end"] is not None and (row["pname"], row["end"] + 1) in starts:
				row["end"] += 1

	def _targetName(self, sourceTable):
		"""Map a source table name to the target system's naming (sqlt_data_<sys>_<yyyy>_<mm>)."""
		sourceMarker = "_%s_" % self.sourceSystemId
		targetMarker = "_%s_" % self.systemId
		if sourceMarker in sourceTable:
			return sourceTable.replace(sourceMarker, targetMarker, 1)
		return "sqlt_data_%s_%s" % (self.systemId, sourceTable)

	def _ensureTable(self, table):
		"""Create a partition table with Ignition's schema and t_stamp index if it is missing."""
		if table in self.knownTables:
			return
		try:
			self.migrator._update("CrossDB/CreateSchema/" + CREATE_SCHEMA_QUERIES[self.dialect], {"database": self.database, "tableName": table})
		except (Exception, java.lang.Throwable), error:
			# The table can exist without a partition row (an earlier run stopped part way)
			self.migrator.logger.warn("CREATE TABLE %s failed (%s); assuming it already exists." % (table, error))
		try:
			self.migrator._update("CrossDB/CreateTimestampIndex", {"database": self.database, "tableName": table,
				"indexName": table + TIMESTAMP_INDEX_SUFFIX})
		except (Exception, java.lang.Throwable), error:
			self.migrator.logger.debug("Index on %s not created: %s" % (table, error))
		self.knownTables.add(table)


# =============================================================================
# TOOL: INTERNAL MIGRATOR (same database)
# =============================================================================
class InternalMigrator(SqlTargetMigrator):
	"""Copy tag history between systems/providers inside one SQL Historian database.

	The copy runs server-side (INSERT ... SELECT), one target partition window at a time.

	Config:
		database (str): Database connection.
		sourceMap (dict): {"physicalid": int, "logicalid": int} of the source system.
		targetMap (dict): {"physicalid": int, "logicalid": int} of the target system.
		tagMapList (list): [{"oldId": int, "newId": int}] sqlth_te ids.
		deleteSourceData (bool): Delete each copied range from the source. Default False.
		retireSourceTags (bool): Retire the source sqlth_te rows when done. Default False.
		chunkSizeMs (int): Copy window. Default 30 days.
	"""

	toolName = "InternalMigrator"

	def __init__(self, config, sessionId=None):
		config = dict(config or {})
		config.setdefault("chunkSizeMs", 30 * DAY_MS)
		config["targetDatabase"] = config.get("database") or config.get("sourceDatabase")
		super(InternalMigrator, self).__init__(config, sessionId)
		self.deleteSourceData = bool(self.config.get("deleteSourceData", False))
		self._skippedDeletes = 0

	def _finishTag(self, tagMap, minMigrated, maxMigrated):
		retire = self.retireSourceTags
		if self._skippedDeletes:
			message = "Source tag %s kept (not deleted or retired): %d rows share a timestamp with existing target rows and were not copied" % (
				tagMap["oldId"], self._skippedDeletes)
			self.warnings.append(message)
			self.logger.warn(message)
			self._skippedDeletes = 0
			# A retired tag is not read, so the kept rows would vanish from trends
			self.retireSourceTags = False
		try:
			super(InternalMigrator, self)._finishTag(tagMap, minMigrated, maxMigrated)
		finally:
			self.retireSourceTags = retire

	def _copyRange(self, sourceTable, targetTable, tagMap, start, end):
		parameters = {"database": self.sourceDatabase, "targetTable": targetTable, "sourceTable": sourceTable,
			"newTagId": tagMap["newId"], "oldTagId": tagMap["oldId"], "startTime": start, "endTime": end}
		txId = system.db.beginTransaction(self.sourceDatabase)
		try:
			rows = self._update("Migration/ConsolidateTagData", parameters, txId) or 0
			if self.deleteSourceData and not (sourceTable == targetTable and tagMap["newId"] == tagMap["oldId"]):
				window = {"database": self.sourceDatabase, "tableName": sourceTable, "tagId": tagMap["oldId"], "startTime": start, "endTime": end}
				sourceRows = self._scalar("TagData/CountTagRows", window, txId) or 0
				# The copy skips timestamps the target already has; deleting those source rows would lose their values
				if rows >= sourceRows:
					self._update("TagData/DeleteTagDataChunk", window, txId)
				else:
					self._skippedDeletes += sourceRows - rows
			system.db.commitTransaction(txId)
			return rows
		except:
			system.db.rollbackTransaction(txId)
			raise
		finally:
			system.db.closeTransaction(txId)

	def _copyAnnotations(self, tagMap):
		path = "Migration/MoveAnnotations" if self.deleteSourceData else "Migration/CopyAnnotations"
		self._update(path, {"database": self.sourceDatabase, "newTagId": tagMap["newId"], "oldTagId": tagMap["oldId"]})


# =============================================================================
# TOOL: CROSS-DB MIGRATOR (SQL Historian -> SQL Historian in another database)
# =============================================================================
class CrossDBMigrator(SqlTargetMigrator):
	"""Copy tag history from one SQL Historian database into another.

	Config:
		sourceDatabase (str): Source database connection.
		targetDatabase (str): Target database connection.
		sourceMap (dict): {"physicalid", "logicalid"} of the source system.
		targetMap (dict): {"physicalid", "logicalid"} of the target system.
		tagMapList (list): [{"oldId": int, "newId": int}] (source id -> target id).
		batchSize (int): Rows per INSERT (capped per database). Default 5000.
		chunkSizeMs (int): Rows are read in windows of this size. Default 1 day.
		retireSourceTags (bool): Retire source sqlth_te rows when done. Default False.
		prepareTimescale (bool): Convert the target single table to a TimescaleDB hypertable
			before copying. Only for PostgreSQL targets with partitioning disabled. Default False.
	"""

	toolName = "CrossDBMigrator"

	def __init__(self, config, sessionId=None):
		super(CrossDBMigrator, self).__init__(config, sessionId)
		self.batchSize = int(self.config.get("batchSize") or 5000)
		self.rowsPerStatement = max(1, min(self.batchSize, MAX_ROWS_PER_STATEMENT.get(self.targetDialect, 100)))
		if self.targetDatabase == self.sourceDatabase:
			raise ValueError("Source and target are the same database; use the Internal migrator.")

	def run(self, state):
		if self.config.get("prepareTimescale"):
			self._prepareTimescale()
		return super(CrossDBMigrator, self).run(state)

	def _prepareTimescale(self):
		"""Turn the target's single data table into a hypertable (explicit opt-in)."""
		if self.targetDialect != "postgresql":
			self.warnings.append("Timescale preparation skipped: target is not PostgreSQL")
			return
		if not self.router.singleTableMode:
			self.warnings.append("Timescale preparation skipped: disable partitioning on the target provider first")
			return
		installed = self._scalar("TimescalePrep/CheckTimescaleExtension", {"database": self.targetDatabase})
		if not installed or int(installed) == 0:
			self.warnings.append("Timescale preparation skipped: timescaledb extension not installed")
			return
		self._scalar("TimescalePrep/CreateHypertable", {"database": self.targetDatabase, "tableName": self.router.singleTable})
		self.logger.info("Converted %s to a TimescaleDB hypertable." % self.router.singleTable)

	def _copyRange(self, sourceTable, targetTable, tagMap, start, end):
		data = self._select("CrossDB/GetPartitionData", {"database": self.sourceDatabase, "tableName": sourceTable,
			"tagId": tagMap["oldId"], "startTime": start, "endTime": end})
		rows = [[tagMap["newId"], row["intvalue"], row["floatvalue"], row["stringvalue"], row["datevalue"], row["dataintegrity"], row["t_stamp"]] for row in data]
		moved = 0
		for index in range(0, len(rows), self.rowsPerStatement):
			moved += self._insertRows(targetTable, rows[index:index + self.rowsPerStatement])
		return moved

	def _insertSql(self, table, rowCount):
		columns = "tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp"
		values = ", ".join(["(?, ?, ?, ?, ?, ?, ?)"] * rowCount)
		if self.targetDialect in ("mysql", "mariadb"):
			return "INSERT IGNORE INTO %s (%s) VALUES %s" % (table, columns, values)
		if self.targetDialect == "postgresql":
			return "INSERT INTO %s (%s) VALUES %s ON CONFLICT (tagid, t_stamp) DO NOTHING" % (table, columns, values)
		if self.targetDialect == "sqlite":
			return "INSERT OR IGNORE INTO %s (%s) VALUES %s" % (table, columns, values)
		if self.targetDialect == "mssql":
			return ("INSERT INTO %s (%s) SELECT v.tagid, v.intvalue, v.floatvalue, v.stringvalue, v.datevalue, v.dataintegrity, v.t_stamp "
				"FROM (VALUES %s) AS v (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) "
				"WHERE NOT EXISTS (SELECT 1 FROM %s x WHERE x.tagid = v.tagid AND x.t_stamp = v.t_stamp)") % (table, columns, values, table)
		return "INSERT INTO %s (%s) VALUES %s" % (table, columns, values)

	def _insertRows(self, table, rows):
		"""Insert rows, skipping ones already present. Returns the rows actually inserted."""
		arguments = [value for row in rows for value in row]
		try:
			# Rows already in the target are skipped by the statement and not counted
			return max(system.db.runPrepUpdate(self._insertSql(table, len(rows)), arguments, self.targetDatabase), 0)
		except (Exception, java.lang.Throwable), error:
			if len(rows) == 1:
				self.failedRows += 1
				self.logger.error("Row rejected by %s (tagid %s, t_stamp %s): %s" % (table, rows[0][0], rows[0][6], error))
				return 0
			self.logger.warn("Batch insert into %s failed (%s); retrying row by row." % (table, error))
			return sum([self._insertRows(table, [row]) for row in rows])

	def _copyAnnotations(self, tagMap):
		notes = self._select("CrossDB/GetAnnotations", {"database": self.sourceDatabase, "oldTagId": tagMap["oldId"]})
		for note in notes:
			parameters = {"database": self.targetDatabase, "newTagId": tagMap["newId"], "start": note["start_time"],
				"type": note["type"], "annotationId": note["annotationid"]}
			if self._scalar("CrossDB/CountAnnotations", parameters):
				continue
			parameters.update({"end": note["end_time"], "dataValue": note["datavalue"]})
			self._update("CrossDB/InsertAnnotation", parameters)


# =============================================================================
# TOOL: SQL HISTORIAN TABLES -> ANY HISTORIAN PROVIDER
# =============================================================================
class SqlToHistorianMigrator(SqlSourceMigrator):
	"""Replay SQL Historian rows into a historian provider through system.historian.

	Config:
		sourceDatabase (str): Source SQL Historian database connection.
		sourceMap (dict): {"physicalid", "logicalid"} of the source system.
		historyProvider (str): Target historian provider name.
		tagProvider (str): Target tag provider name.
		gatewayName (str): System name to record the history under.
		tagMapList (list): [{"oldId": int, "targetPath": str (optional)}]; targetPath defaults
			to the source tag path.
		batchSize (int): Points per storeDataPoints call. Default 5000.
		chunkSizeMs (int): Read window. Default 2 hours.
		deleteSourceData (bool): Delete each range from the source after the historian accepts
			it. For a SQL Historian target, "accepted" means queued in store-and-forward.
		retireSourceTags (bool): Retire source sqlth_te rows when done. Default False.
	"""

	toolName = "SqlToNative"

	def __init__(self, config, sessionId=None):
		config = dict(config or {})
		config.setdefault("chunkSizeMs", 2 * 3600000)
		super(SqlToHistorianMigrator, self).__init__(config, sessionId)
		self.historyProvider = self.config["historyProvider"]
		self.tagProvider = self.config["tagProvider"]
		self.gatewayName = self.config.get("gatewayName") or exchange.historyMigration.gatewayConfig.getSystemName()
		self.batchSize = int(self.config.get("batchSize") or 5000)
		self.deleteSourceData = bool(self.config.get("deleteSourceData", False))
		if exchange.historyMigration.gatewayConfig.getHistoryProvider(self.historyProvider) is None:
			raise ValueError("Historian provider '%s' does not exist." % self.historyProvider)

	def run(self, state):
		startIndex = state.get("tagIndex") or 0
		resumeMs = state.get("lastTimestamp")
		self.totalRows = state.get("totalRows") or 0
		self.failedRows = state.get("failedRows") or 0
		tagCount = len(self.tagMapList)
		for tagIndex in range(startIndex, tagCount):
			tagMap = self.tagMapList[tagIndex]
			label = "Tag %d/%d" % (tagIndex + 1, tagCount)
			tagPath = tagMap.get("targetPath")
			if not tagPath:
				entity = self._sourceTagEntity(tagMap["oldId"])
				tagPath = entity["tagpath"] if entity else None
			if not tagPath:
				self.warnings.append("No tag path for source id %s" % tagMap["oldId"])
				resumeMs = None
				continue
			historyPath = exchange.historyMigration.gatewayConfig.buildHistoryPath(self.historyProvider, self.gatewayName, self.tagProvider, tagPath)
			windowMs = self.chunkSizeMs
			for sourceTable, start, end in self._tagRanges(tagMap["oldId"], resumeMs):
				current = start
				while current < end:
					self._control(tagIndex, current, "Moving Data", "%s - %s" % (label, _formatMillis(current)))
					chunkEnd = min(current + windowMs, end)
					rows = self._storeRange(sourceTable, tagMap["oldId"], historyPath, current, chunkEnd)
					windowMs = _nextWindow(windowMs, rows, self.batchSize)
					current = chunkEnd
			resumeMs = None
			self._storeAnnotations(tagMap["oldId"], historyPath)
			self._retireSourceTag(tagMap["oldId"])
			self._control(tagIndex + 1, None, "Moving Data", "%s done" % label)
		return self._complete(self.sourceDatabase, self.sourceDialect, self.historyProvider, "historian")

	def _storeRange(self, sourceTable, oldTagId, historyPath, start, end):
		data = self._select("CrossDB/GetPartitionData", {"database": self.sourceDatabase, "tableName": sourceTable,
			"tagId": oldTagId, "startTime": start, "endTime": end})
		values, timestamps, qualities = [], [], []
		for row in data:
			value = row["floatvalue"]
			for column in ("intvalue", "stringvalue", "datevalue"):
				if value is None:
					value = row[column]
			values.append(value)
			timestamps.append(system.date.fromMillis(long(row["t_stamp"])))
			qualities.append(legacyQualityToUserCode(row["dataintegrity"]))
		for index in range(0, len(values), self.batchSize):
			batch = slice(index, index + self.batchSize)
			self.totalRows += storeDataPoints([historyPath] * len(values[batch]), values[batch], timestamps[batch], qualities[batch], self.logger)
		# Only delete what the historian has accepted; a rejected store raised above
		if self.deleteSourceData and values:
			self._update("TagData/DeleteTagDataChunk", {"database": self.sourceDatabase, "tableName": sourceTable,
				"tagId": oldTagId, "startTime": start, "endTime": end})
		return len(values)

	def _storeAnnotations(self, oldTagId, historyPath):
		notes = self._select("CrossDB/GetAnnotations", {"database": self.sourceDatabase, "oldTagId": oldTagId})
		if not notes:
			return
		starts, ends, types, data = [], [], [], []
		for note in notes:
			starts.append(system.date.fromMillis(long(note["start_time"])) if note["start_time"] is not None else system.date.now())
			ends.append(system.date.fromMillis(long(note["end_time"])) if note["end_time"] is not None else None)
			types.append(note["type"])
			data.append(note["datavalue"])
		result = system.historian.storeAnnotations([historyPath] * len(starts), starts, ends, types, data)
		if not _isGoodResult(result):
			self.warnings.append("Annotations for %s not stored (%s)" % (historyPath, result))
			self.logger.warn("storeAnnotations for %s returned %s." % (historyPath, result))


# =============================================================================
# TOOL: ANY HISTORIAN PROVIDER -> ANY HISTORIAN PROVIDER
# =============================================================================
class NativeToAnywhereMigrator(BaseMigrator):
	"""Copy raw history between historian providers through system.historian.

	Config:
		targetHistoryProvider (str): Target historian provider name.
		targetTagProvider (str): Target tag provider name.
		gatewayName (str): System name to record the history under.
		tagMapList (list): [{"sourcePath": qualified historical path,
			"targetPath": tag path or qualified historical path}].
		startTime (int): Epoch ms to start from. Default 2000-01-01.
		endTime (int): Epoch ms to stop at. Default now.
		chunkHours (int): Query window. Default 12.
		batchSize (int): Points per storeDataPoints call. Default 5000.
	"""

	toolName = "NativeMigrator"

	def __init__(self, config, sessionId=None):
		super(NativeToAnywhereMigrator, self).__init__(config, sessionId)
		self.targetHistoryProvider = self.config["targetHistoryProvider"]
		self.targetTagProvider = self.config["targetTagProvider"]
		self.gatewayName = self.config.get("gatewayName") or exchange.historyMigration.gatewayConfig.getSystemName()
		self.tagMapList = [dict(item) for item in (self.config.get("tagMapList") or [])]
		self.chunkMs = long(self.config.get("chunkHours") or 12) * 3600000L
		self.batchSize = int(self.config.get("batchSize") or 5000)
		self.startMs = long(self.config.get("startTime") or system.date.toMillis(system.date.getDate(2000, 0, 1)))
		self.endMs = long(self.config.get("endTime") or system.date.toMillis(system.date.now()))
		if exchange.historyMigration.gatewayConfig.getHistoryProvider(self.targetHistoryProvider) is None:
			raise ValueError("Historian provider '%s' does not exist." % self.targetHistoryProvider)

	def _targetPath(self, tagMap):
		target = str(tagMap.get("targetPath") or "")
		if target.startswith("histprov:"):
			return target
		return exchange.historyMigration.gatewayConfig.buildHistoryPath(self.targetHistoryProvider, self.gatewayName, self.targetTagProvider, target)

	def run(self, state):
		startIndex = state.get("tagIndex") or 0
		resumeMs = state.get("lastTimestamp")
		self.totalRows = state.get("totalRows") or 0
		self.failedRows = state.get("failedRows") or 0
		tagCount = len(self.tagMapList)
		for tagIndex in range(startIndex, tagCount):
			tagMap = self.tagMapList[tagIndex]
			label = "Tag %d/%d" % (tagIndex + 1, tagCount)
			sourcePath = str(tagMap.get("sourcePath") or "")
			targetPath = self._targetPath(tagMap)
			if not sourcePath or not tagMap.get("targetPath"):
				self.warnings.append("Skipped incomplete mapping %s" % tagMap)
				resumeMs = None
				continue
			if sourcePath == targetPath:
				self.warnings.append("Skipped %s: source and target are the same path" % sourcePath)
				resumeMs = None
				continue
			current = max(self.startMs, resumeMs) if resumeMs is not None else self.startMs
			# Newest source timestamp already stored for this tag; nothing at or before it is copied again
			self.lastCopiedMs = current - 1
			windowMs = self.chunkMs
			while current < self.endMs:
				self._control(tagIndex, max(current, self.lastCopiedMs + 1), "Moving Data", "%s - %s" % (label, _formatMillis(current)))
				chunkEnd = min(current + windowMs, self.endMs)
				rows = self._copyWindow(sourcePath, targetPath, current, chunkEnd)
				windowMs = _nextWindow(windowMs, rows, self.batchSize)
				current = chunkEnd
			resumeMs = None
			self._control(tagIndex + 1, None, "Moving Data", "%s done" % label)
		return self._complete("historian", "historian", self.targetHistoryProvider, "historian")

	def _copyWindow(self, sourcePath, targetPath, start, end):
		"""Copy the source points read for [start, end) that are newer than the last copied point.

		Historians do not agree on window edges: a raw read can include the first point after the
		end, and the next read can then leave that point out. Every point the read returns inside
		the job's time range is therefore copied once, in timestamp order, whichever window it
		arrives in.

		Returns:
			int: Points read for the window, used to size the next window.
		"""
		dataset = system.historian.queryRawPoints(paths=[sourcePath], startTime=system.date.fromMillis(start - 1),
			endTime=system.date.fromMillis(end + 1), returnFormat="TALL")
		columns = [str(name).lower() for name in dataset.getColumnNames()]
		valueIndex = columns.index("value") if "value" in columns else 1
		qualityIndex = columns.index("quality") if "quality" in columns else 2
		timeIndex = columns.index("timestamp") if "timestamp" in columns else 3
		points = []
		for row in range(dataset.getRowCount()):
			timestampMs = _toMillis(dataset.getValueAt(row, timeIndex))
			if timestampMs is None or timestampMs <= self.lastCopiedMs or timestampMs < self.startMs or timestampMs >= self.endMs:
				continue
			quality = dataset.getValueAt(row, qualityIndex)
			points.append((timestampMs, dataset.getValueAt(row, valueIndex), int(quality) if quality is not None else 192))
		points.sort(key=lambda point: point[0])
		values = [point[1] for point in points]
		timestamps = [system.date.fromMillis(point[0]) for point in points]
		qualities = [point[2] for point in points]
		for index in range(0, len(values), self.batchSize):
			batch = slice(index, index + self.batchSize)
			self.totalRows += storeDataPoints([targetPath] * len(values[batch]), values[batch], timestamps[batch], qualities[batch], self.logger)
		if points:
			self.lastCopiedMs = points[-1][0]
		return dataset.getRowCount()


# =============================================================================
# TOOL: CSV -> ANY HISTORIAN PROVIDER
# =============================================================================
class CsvMigrator(BaseMigrator):
	"""Load a CSV export (DATE, TIME, value columns) into one historical tag.

	Config:
		sourceFilePath (str): CSV path on the gateway.
		historyProvider (str): Target historian provider name.
		tagProvider (str): Target tag provider name.
		tagPath (str): Target tag path.
		gatewayName (str): System name to record the history under.
		timezoneOffset (str): Offset appended to each DATE TIME, e.g. "-0500". Default "+0000".
		deleteSourceFile (bool): Delete the CSV once every chunk is stored. Default False.
		batchSize (int): Points per storeDataPoints call. Default 1000.
		rowsPerFile (int): Rows per temporary chunk file. Default 50000.
	"""

	toolName = "CsvMigrator"
	TIMESTAMP_FORMAT = "M/d/yyyy H:mm:ss.SSS Z"
	CHUNK_PREFIX = "csv_chunk_"

	def __init__(self, config, sessionId=None):
		super(CsvMigrator, self).__init__(config, sessionId)
		self.sourceFilePath = self.config["sourceFilePath"]
		self.historyProvider = self.config["historyProvider"]
		self.tagProvider = self.config["tagProvider"]
		self.tagPath = self.config["tagPath"]
		self.gatewayName = self.config.get("gatewayName") or exchange.historyMigration.gatewayConfig.getSystemName()
		self.timezoneOffset = self.config.get("timezoneOffset") or "+0000"
		self.deleteSourceFile = bool(self.config.get("deleteSourceFile", False))
		self.batchSize = int(self.config.get("batchSize") or 1000)
		self.rowsPerFile = int(self.config.get("rowsPerFile") or 50000)
		self.historyPath = exchange.historyMigration.gatewayConfig.buildHistoryPath(self.historyProvider, self.gatewayName, self.tagProvider, self.tagPath)

	def run(self, state):
		self.totalRows = state.get("totalRows") or 0
		self.failedRows = state.get("failedRows") or 0
		# The chunk folder is per job, so a resume finds exactly the chunks this job has left
		tempDir = os.path.join(os.path.dirname(self.sourceFilePath), "temp_csv_chunks_%s" % str(state["jobId"])[:8])
		if not os.path.isdir(tempDir):
			if not os.path.isfile(self.sourceFilePath):
				raise ValueError("CSV file not found: %s" % self.sourceFilePath)
			self._sendUpdate("Splitting CSV", "Splitting %s" % os.path.basename(self.sourceFilePath), force=True)
			# Split into a scratch folder and rename it only when complete, so a crash mid-split
			# never leaves a partial chunk set that a resume would treat as the whole file
			partialDir = tempDir + ".partial"
			shutil.rmtree(partialDir, True)
			self._splitCsv(partialDir)
			os.rename(partialDir, tempDir)
		chunkFiles = sorted([name for name in os.listdir(tempDir) if name.startswith(self.CHUNK_PREFIX)],
			key=lambda name: int(name[len(self.CHUNK_PREFIX):-4]))
		lastChunk = int(chunkFiles[-1][len(self.CHUNK_PREFIX):-4]) if chunkFiles else 0
		for name in chunkFiles:
			chunkNumber = int(name[len(self.CHUNK_PREFIX):-4])
			self._control(chunkNumber, None, "Moving Data", "Chunk %d of %d" % (chunkNumber, lastChunk))
			chunkPath = os.path.join(tempDir, name)
			points = self._readChunk(chunkPath)
			for index in range(0, len(points), self.batchSize):
				batch = points[index:index + self.batchSize]
				self.totalRows += storeDataPoints([self.historyPath] * len(batch), [point[1] for point in batch],
					[point[0] for point in batch], [192] * len(batch), self.logger)
			# Remove the chunk only after every point in it was accepted
			os.remove(chunkPath)
		shutil.rmtree(tempDir, True)
		if self.deleteSourceFile:
			try:
				os.remove(self.sourceFilePath)
			except (Exception, java.lang.Throwable), error:
				self.warnings.append("Could not delete %s" % self.sourceFilePath)
				self.logger.warn("Could not delete %s: %s" % (self.sourceFilePath, error))
		return self._complete("CSV File", "file", self.historyProvider, "historian")

	def _splitCsv(self, tempDir):
		"""Split the CSV into numbered chunk files, each with the header row."""
		os.makedirs(tempDir)
		sourceFile = open(self.sourceFilePath, "rb")
		output = None
		try:
			reader = csv.reader(sourceFile)
			try:
				header = reader.next()
			except StopIteration:
				return
			fileNumber = 0
			rowCount = self.rowsPerFile
			for row in reader:
				if rowCount >= self.rowsPerFile:
					if output:
						output.close()
					fileNumber += 1
					output = open(os.path.join(tempDir, "%s%d.csv" % (self.CHUNK_PREFIX, fileNumber)), "wb")
					writer = csv.writer(output)
					writer.writerow(header)
					rowCount = 0
				writer.writerow(row)
				rowCount += 1
		finally:
			sourceFile.close()
			if output:
				output.close()

	def _readChunk(self, chunkPath):
		"""Return [(Date, float)] for a chunk; unparsable rows are counted as failed."""
		points = []
		chunkFile = open(chunkPath, "rb")
		try:
			reader = csv.DictReader(chunkFile, delimiter=",")
			headers = reader.fieldnames
			if not headers or len(headers) < 3:
				raise ValueError("CSV needs DATE, TIME and a value column; found %s." % headers)
			valueColumn = headers[2]
			for row in reader:
				try:
					timestamp = system.date.parse("%s %s %s" % (row["DATE"], row["TIME"], self.timezoneOffset), self.TIMESTAMP_FORMAT)
					points.append((timestamp, float(row[valueColumn])))
				except (Exception, java.lang.Throwable):
					self.failedRows += 1
		finally:
			chunkFile.close()
		return points


# =============================================================================
# TOOL: VIRTUAL MIGRATOR (re-point historical paths in place)
# =============================================================================
class CoreHistorianVirtualMigrator(BaseMigrator):
	"""Rename historical paths without moving data (system.historian.updateRegisteredNodePath).

	Config:
		tagMapList (list): [{"sourcePath": qualified path, "targetPath": qualified path}].
			The keys "Source" / "Target" are also accepted.
	"""

	toolName = "VirtualMigrator"

	def run(self, state):
		mappings = [dict(item) for item in (self.config.get("tagMapList") or [])]
		startIndex = state.get("tagIndex") or 0
		self.totalRows = state.get("totalRows") or 0
		self.failedRows = state.get("failedRows") or 0
		for tagIndex in range(startIndex, len(mappings)):
			mapping = mappings[tagIndex]
			oldPath = mapping.get("sourcePath") or mapping.get("Source")
			newPath = mapping.get("targetPath") or mapping.get("Target")
			self._control(tagIndex, None, "Updating Paths", "Path %d/%d" % (tagIndex + 1, len(mappings)))
			if not oldPath or not newPath or oldPath == newPath:
				continue
			try:
				result = system.historian.updateRegisteredNodePath(oldPath, newPath, True)
				if _isGoodResult(result):
					self.totalRows += 1
				else:
					self.failedRows += 1
					self.logger.error("updateRegisteredNodePath %s -> %s returned %s." % (oldPath, newPath, result))
			except (Exception, java.lang.Throwable), error:
				self.failedRows += 1
				self.logger.error("updateRegisteredNodePath %s -> %s failed: %s" % (oldPath, newPath, error))
		self._control(len(mappings), None, "Updating Paths", "Done")
		return self._complete("historian", "metadata", "historian", "metadata")


# =============================================================================
# ENTRY POINT
# =============================================================================
MIGRATORS = {
	"InternalMigrator": InternalMigrator,
	"CrossDBMigrator": CrossDBMigrator,
	"SqlToNative": SqlToHistorianMigrator,
	"NativeMigrator": NativeToAnywhereMigrator,
	"CsvMigrator": CsvMigrator,
	"VirtualMigrator": CoreHistorianVirtualMigrator,
}


def startMigration(tool, config=None, sessionId=None, resume=False):
	"""Start (or resume) a migration job on a background thread.

	Args:
		tool (str): A key of MIGRATORS.
		config (dict): Tool inputs (see the tool's class docstring). Ignored on resume.
		sessionId (str): Perspective session that receives exchange.historyMigration.jobProgress messages.
		resume (bool): Continue the tool's paused or interrupted job.

	Returns:
		dict: The job state (status Running).

	Raises:
		ValueError: Unknown tool, unsupported gateway, tool busy, or nothing to resume.
	"""
	if tool not in MIGRATORS:
		raise ValueError("Unknown migration tool '%s'." % tool)
	version = exchange.historyMigration.gatewayConfig.checkVersion()
	if not version["ok"]:
		raise ValueError(version["message"])
	migratorClass = MIGRATORS[tool]
	if not resume:
		# Validate inputs on the caller's thread: a bad config is reported straight back and
		# never becomes a failed (resumable) job that would replay the same inputs
		migratorClass(config or {}, None)

	def work(state):
		migrator = migratorClass(state["config"], sessionId)
		migrator.run(state)

	return exchange.historyMigration.jobs.runJob(tool, config, work, resume, sessionId)


REQUIRED_CONFIG = {
	"InternalMigrator": ("database", "sourceMap", "targetMap", "tagMapList"),
	"CrossDBMigrator": ("sourceDatabase", "targetDatabase", "sourceMap", "targetMap", "tagMapList"),
	"SqlToNative": ("sourceDatabase", "sourceMap", "historyProvider", "tagProvider", "gatewayName", "tagMapList"),
	"NativeMigrator": ("targetHistoryProvider", "targetTagProvider", "gatewayName", "tagMapList"),
	"CsvMigrator": ("sourceFilePath", "historyProvider", "tagProvider", "tagPath", "gatewayName"),
	"VirtualMigrator": ("tagMapList",),
}


def toPlain(value):
	"""Convert Perspective property objects (and Dates) into plain, JSON-safe Python values."""
	if value is None or isinstance(value, (basestring, bool, int, long, float)):
		return value
	if isinstance(value, java.util.Date):
		return long(value.getTime())
	if hasattr(value, "keys"):
		return dict([(str(key), toPlain(value[key])) for key in value.keys()])
	if hasattr(value, "__iter__"):
		return [toPlain(item) for item in value]
	return value


def startFromUi(tool, config, sessionId):
	"""Start a new job, or resume the tool's paused job, from a Perspective button.

	When the tool has a paused, interrupted or failed job, it is resumed with its saved
	inputs and config is ignored. Use the Reset button to discard it and start fresh.

	Args:
		tool (str): A key of MIGRATORS.
		config (dict): Inputs built from the view (Perspective objects are accepted).
		sessionId (str): The calling session; receives exchange.historyMigration.jobProgress messages.

	Returns:
		dict: {"ok": bool, "message": str}. Failures are also sent to the session as a
		jobProgress message with status "Error" so the status popup shows them.
	"""
	try:
		state = exchange.historyMigration.jobs.getState(tool, "none")
		if state["canResume"]:
			startMigration(tool, None, sessionId, resume=True)
			return {"ok": True, "message": "Resumed job %s." % state["jobId"]}
		config = toPlain(config) or {}
		missing = [key for key in REQUIRED_CONFIG.get(tool, ()) if config.get(key) in (None, "", [], {})]
		if missing:
			raise ValueError("Missing input: %s." % ", ".join(missing))
		startMigration(tool, config, sessionId)
		return {"ok": True, "message": "Started."}
	except (Exception, java.lang.Throwable), error:
		message = str(error)
		logger.warn("%s did not start: %s" % (tool, message))
		if sessionId:
			payload = {"tool": tool, "status": "Error", "step": "Not started", "message": message,
				"totalRows": 0, "failedRows": 0, "elapsedMs": 0}
			system.perspective.sendMessage("exchange.historyMigration.jobProgress", payload, scope="session", sessionId=sessionId)
		return {"ok": False, "message": message}


# =============================================================================
# HISTORIAN BROWSING
# =============================================================================
def parseHistorianPaths(pathList):
	"""Collect the distinct history providers, systems and tag providers in historical paths.

	Returns:
		dict: {"histprov": options, "sys": options, "prov": options}; each option is
		{"label", "value"}.
	"""
	found = {"histprov": set(), "sys": set(), "prov": set()}
	for path in pathList or []:
		parts = exchange.historyMigration.gatewayConfig.parseHistoryPath(path)
		for key in found:
			if parts[key]:
				found[key].add(parts[key])
	return dict([(key, [{"label": item, "value": item} for item in sorted(values)]) for key, values in found.items()])


def browseHistorian(historyProvider=None, gatewayName=None, tagProvider=None, folderPath=None):
	"""Recursively list the historical tag paths under a provider / system / tag provider.

	Args:
		historyProvider (str): Historian provider. When empty, every provider is browsed.
		gatewayName (str): Optional system name filter.
		tagProvider (str): Optional tag provider filter.
		folderPath (str): Optional tag folder to start from.

	Returns:
		list: Fully qualified historical tag paths (leaf nodes only).
	"""
	browseLogger = system.util.getLogger("exchange.historyMigration.script.migrate.Browse")
	if not historyProvider:
		paths = []
		for provider in exchange.historyMigration.gatewayConfig.getHistoryProviders(includeDisabled=False):
			paths.extend(browseHistorian(provider["name"], gatewayName, tagProvider, folderPath))
		return paths
	startPath = "histprov:%s:/" % historyProvider
	if gatewayName:
		startPath += "sys:%s:/" % gatewayName
		if tagProvider:
			startPath += "prov:%s:/" % tagProvider
			if folderPath:
				startPath += "tag:%s" % folderPath
	found = []

	def matches(pathText):
		parts = exchange.historyMigration.gatewayConfig.parseHistoryPath(pathText)
		if parts["histprov"] and parts["histprov"] != historyProvider:
			return False
		if gatewayName and parts["sys"] and parts["sys"] != gatewayName:
			return False
		if tagProvider and parts["prov"] and parts["prov"] != tagProvider:
			return False
		return True

	def crawl(currentPath):
		try:
			results = system.historian.browse(currentPath)
		except (Exception, java.lang.Throwable), error:
			browseLogger.warn("Failed to browse %s: %s" % (currentPath, error))
			return
		items = results.getResults() if hasattr(results, "getResults") else results
		for item in items or []:
			if hasattr(item, "getPath"):
				pathText = str(item.getPath())
			elif isinstance(item, dict):
				pathText = str(item.get("fullPath") or item.get("path"))
			else:
				pathText = str(getattr(item, "path", item))
			if not matches(pathText):
				continue
			hasChildren = False
			if isinstance(item, dict):
				hasChildren = bool(item.get("hasChildren"))
			elif hasattr(item, "hasChildren"):
				hasChildren = item.hasChildren() if callable(item.hasChildren) else bool(item.hasChildren)
			if hasChildren:
				crawl(pathText)
			elif "/tag:" in pathText:
				# SQL Historian browses as /drv:GW:TP:; return the canonical /sys:/prov: form
				parts = exchange.historyMigration.gatewayConfig.parseHistoryPath(pathText)
				if parts["sys"] and parts["prov"]:
					pathText = exchange.historyMigration.gatewayConfig.buildHistoryPath(parts["histprov"] or historyProvider,
						parts["sys"], parts["prov"], parts["tag"])
				found.append(pathText)

	crawl(startPath)
	return found


# =============================================================================
# DATA WIPER
# =============================================================================
def deleteTagHistory(tagId, database, chunkDays=1):
	"""Delete every data row, annotation and the sqlth_te row for one SQL Historian tag id.

	Deletes run in time chunks to keep each statement (and its lock) small.

	Args:
		tagId (int): sqlth_te id.
		database (str): Database connection.
		chunkDays (int): Days per DELETE.

	Returns:
		int: Data rows deleted.
	"""
	wiperLogger = system.util.getLogger("exchange.historyMigration.script.migrate.DataWiper")
	project = system.util.getProjectName()
	chunkMs = long(chunkDays) * DAY_MS
	totalDeleted = 0
	partitions = _datasetRows(system.db.execQuery(path=NQ_ROOT + "TagData/GetPartitions", parameters={"database": database}, project=project))
	for partition in partitions:
		table = partition["pname"]
		bounds = _datasetRows(system.db.execQuery(path=NQ_ROOT + "TagData/GetTagTimeBounds",
			parameters={"database": database, "tableName": table, "tagId": tagId}, project=project))
		if not bounds or bounds[0]["min_t"] is None:
			continue
		current = _toMillis(bounds[0]["min_t"])
		end = _toMillis(bounds[0]["max_t"]) + 1
		while current < end:
			chunkEnd = min(current + chunkMs, end)
			totalDeleted += system.db.execUpdate(path=NQ_ROOT + "TagData/DeleteTagDataChunk", parameters={"database": database,
				"tableName": table, "tagId": tagId, "startTime": current, "endTime": chunkEnd}, project=project) or 0
			current = chunkEnd
	system.db.execUpdate(path=NQ_ROOT + "TagData/DeleteAnnotations", parameters={"database": database, "tagId": tagId}, project=project)
	system.db.execUpdate(path=NQ_ROOT + "TagData/DeleteTagEntity", parameters={"database": database, "tagId": tagId}, project=project)
	wiperLogger.info("Deleted %d rows and the sqlth_te entry for tag id %s in %s." % (totalDeleted, tagId, database))
	return totalDeleted


def deleteTagHistoryFromUi(tagId, database, chunkDays, tagPath, sessionId, pageId):
	"""Start deleting one SQL Historian tag's history for the Delete SQL History view.

	Turns off history logging for the tag (when it is on this gateway), then runs
	deleteTagHistory() in the background. The page is told when it finishes through
	exchange.historyMigration.deleteSqlHistory.deleteComplete ({"rows", "database"} or
	{"error"}), exchange.historyMigration.refreshTagList and, always last,
	exchange.historyMigration.deleteSqlHistory.deleteFinished.

	Args:
		tagId (int): sqlth_te id of the tag.
		database (str): Database connection of the SQL Historian.
		chunkDays (int): Days per DELETE statement.
		tagPath (str): Full tag path on this gateway, or None for a tag of another system.
		sessionId (str): Perspective session to notify.
		pageId (str): Perspective page to notify.

	Returns:
		dict: {"ok": bool, "message": str}. Nothing is changed when ok is False.
	"""
	wiperLogger = system.util.getLogger("exchange.historyMigration.script.migrate.DataWiper")
	try:
		chunkDays = int(chunkDays or 0)
	except (TypeError, ValueError):
		chunkDays = 0
	if tagId is None or not database or chunkDays <= 0:
		return {"ok": False, "message": "Select a tag and a chunk size of at least 1 day first."}
	if exchange.historyMigration.gatewayConfig.getDialect(database) in exchange.historyMigration.gatewayConfig.SQL_TOOL_UNSUPPORTED_DIALECTS:
		return {"ok": False, "message": "Database '%s' is not supported by the SQL tools." % database}
	if tagPath:
		# Stop new history for the tag before deleting what is stored
		system.tag.writeBlocking([tagPath + ".historyEnabled"], [False])

	target = {"scope": "page", "sessionId": sessionId, "pageId": pageId}

	def work():
		try:
			rows = deleteTagHistory(tagId, database, chunkDays)
			result = {"rows": rows, "tagId": tagId, "database": database}
		except (Exception, java.lang.Throwable), error:
			wiperLogger.error("Delete of tag id %s in %s failed: %s" % (tagId, database, error))
			result = {"error": str(error), "tagId": tagId, "database": database}
		try:
			system.perspective.sendMessage("exchange.historyMigration.deleteSqlHistory.deleteComplete", payload=result, **target)
			system.perspective.sendMessage("exchange.historyMigration.refreshTagList", payload={}, **target)
		finally:
			system.perspective.sendMessage("exchange.historyMigration.deleteSqlHistory.deleteFinished", payload={}, **target)

	wiperLogger.info("Deleting history of tag id %s in %s (%d day chunks)." % (tagId, database, chunkDays))
	system.util.invokeAsynchronous(work, description="exchange.historyMigration.deleteTagHistory")
	return {"ok": True, "message": "Deleting..."}
