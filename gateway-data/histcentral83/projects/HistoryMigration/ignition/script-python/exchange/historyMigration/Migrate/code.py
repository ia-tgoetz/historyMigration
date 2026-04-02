"""
module: exchange.historyMigration.Migrate
Description: Enterprise Historian Migration Suite (v5.0 - Final)
		- Full Support: Internal SQL, Cross-DB SQL, CSV, SQL-to-Historian, Native-to-Anywhere, and Virtual Metadata.
		- Integrated Annotation migration for both SQL and Core Historian sources.
		- Ignition 8.3 Compliant: Strict URN translation and Java Date Normalizers.
		- Exchange Compliant Auto-Generated UDTs for Pause, Cancel, and Stateless Checkpoint (Smart Resume).
"""
import os
import csv
import system
import java.lang.Exception as JavaException



BENCHMARKING={
	"storageDB": "sqliteBenchMark"
	}


	
DEFAULTPROVIDER="default"
CONFIGUREDTOOLS=["InternalMigrator", "CrossDBMigrator", "CsvMigrator", "SqlToNative", "NativeMigrator", "VirtualMigrator"]

def checkBenchMarkStatus(status=False):
	msg="Errors"
	validDB=system.db.getConnectionInfo("sqliteBenchMark").getRowCount()==1
	if not validDB:
		msg+="\nDatabase not configured"
	
	validTable=False
	
	
	
	if validDB:
		query = "SELECT name FROM sqlite_master WHERE type='table' AND name=?;"
		
		# Run the query against your SQLite database connection
		result = system.db.runPrepQuery(query, ["migration_audit_log"], "sqliteBenchMark")
		
		# If the row count is greater than 0, the table is there!
		if result.getRowCount() > 0:
			validTable=True
		else:
			msg+="\nDatabase Table not configured"
	tagExists=system.tag.exists("[default]Exchange/HistoryMigration/benchmarkingEnabled")
	if not tagExists:
		msg+="\nbenchmarkingEnabled Tag not configured"
	benchmarkingEnabled=False
	
	if tagExists:
		benchmarkingEnabled=system.tag.readBlocking(["[default]Exchange/HistoryMigration/benchmarkingEnabled"])[0].value
		if not benchmarkingEnabled:
			msg+="\nBenchmarking currently set to disabled"
	if status==True:
		return msg
	else:
		return validDB and validTable and tagExists and benchmarkingEnabled





def createMigrationTable():
	version=str(system.util.getVersion())[:3]
	name=BENCHMARKING['storageDB']
	path="Exchange/HistoryMigration/Setup/SetupAuditTable"
	parameters={"database": name}
	project=system.util.getProjectName()
	if version=="8.1":
		system.db.runNamedQuery(path=path, parameters=parameters, project=project)
		return True
	elif version=="8.3":
		system.db.execUpdate(path=path, parameters=parameters, project=project)
		return True
	return False

def setupAuditDB():
	logger = system.util.getLogger("exchange.historyMigration.AuditLog")
	jdbcDriver="SQLite"
	name=BENCHMARKING['storageDB']
	tableCreated=False
	if name not in [row["Name"] for row in system.dataset.toPyDataSet(system.db.getConnections())]:
		connectUrl="jdbc:sqlite:${data}/sqliteBenchMark.db"
		system.db.addDatasource(jdbcDriver=jdbcDriver, name=name, description="auditLogForMigrationTool", connectUrl=connectUrl)
		logger.debug("Audit DB Connected")
	
	query = "SELECT name FROM sqlite_master WHERE type='table' AND name=?;"
	# Run the query against your SQLite database connection
	result = system.db.runPrepQuery(query, ["migration_audit_log"], name)
	if result.getRowCount() > 0:
		tableCreated=False
	else:
		tableCreated= exchange.historyMigration.Migrate.createMigrationTable()
		tableCreated=True
	return tableCreated
		
# =============================================================================
# UDT, TAG INITIALIZATION, & METRIC CONTROLS (Exchange Style Guide Compliant)
# =============================================================================
def log_migration_metrics(tool_name, src_name, src_type, tgt_name, tgt_type, start_time, rows_migrated, config_dict, audit_db=BENCHMARKING['storageDB']):
	import java.lang.management.ManagementFactory as ManagementFactory
	import java.lang.Runtime as Runtime
	import system
	
	logger = system.util.getLogger("exchange.historyMigration.AuditLog")
	end_time = system.date.now()
	elapsed_ms = system.date.millisBetween(start_time, end_time)
	
	rt = Runtime.getRuntime()
	used_mem_mb = float(rt.totalMemory() - rt.freeMemory()) / (1024.0 * 1024.0)
	
	os_bean = ManagementFactory.getOperatingSystemMXBean()
	cpu_pct = 0.0
	if hasattr(os_bean, 'getSystemCpuLoad'):
		cpu_load = os_bean.getSystemCpuLoad()
		if cpu_load >= 0: cpu_pct = float(cpu_load * 100.0)
			
	config_json = system.util.jsonEncode(config_dict)
	
	query = """
		INSERT INTO migration_audit_log 
		(tool, source_name, source_type, target_name, target_type, elapsed_ms, rows_migrated, os_cpu_pct, os_mem_used_mb, config_settings)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
	"""
	try:
		system.db.runPrepUpdate(query, [tool_name, src_name, src_type, tgt_name, tgt_type, elapsed_ms, rows_migrated, cpu_pct, used_mem_mb, config_json], audit_db)
		logger.info("Successfully saved audit log for {}.".format(tool_name))
	except Exception as e:
		logger.error("Failed to save audit log: {}".format(str(e)))
		
def getConfigs():
	return {"provider": DEFAULTPROVIDER, "tools":CONFIGUREDTOOLS}

def setup_control_tags(provider= DEFAULTPROVIDER ):
	"""
	Auto-generates the UDT Definition and instances for all Migration Tools.
	Complies with Ignition Exchange encapsulation guidelines (Exchange/ResourceName).
	"""
	logger = system.util.getLogger("exchange.historyMigration.Setup")

	# 1. BUILD THE UDT DEFINITION
	udt_base_path = "[{}]_types_/Exchange/HistoryMigration".format(provider)
	udt_def = {
		"name": "ToolControl",
		"tagType": "UdtType",
		"tags": [
			{"name": "Pause", "tagType": "AtomicTag", "valueSource": "memory", "dataType": "Boolean", "value": False},
			{"name": "Cancel", "tagType": "AtomicTag", "valueSource": "memory", "dataType": "Boolean", "value": False},
			{"name": "LastTimestamp", "tagType": "AtomicTag", "valueSource": "memory", "dataType": "DateTime"},
			{"name": "TotalRows", "tagType": "AtomicTag", "valueSource": "memory", "dataType": "Int4", "value": 0},
			{"name": "CurrentTagIndex", "tagType": "AtomicTag", "valueSource": "memory", "dataType": "Int4", "value": 0},
			{"name": "Config", "tagType": "AtomicTag", "valueSource": "memory", "dataType": "Document", "value": {}}
		]
	}
	system.tag.configure(udt_base_path, [udt_def], "m")

	# 2. BUILD THE UDT INSTANCES
	instances_base_path = "[{}]Exchange/HistoryMigration/ToolControls".format(provider)
	tools = CONFIGUREDTOOLS
	instance_defs = []
	
	for tool in tools:
		instance_defs.append({
			"name": tool,
			"tagType": "UdtInstance",
			"typeId": "Exchange/HistoryMigration/ToolControl" ,
		})

	system.tag.configure(instances_base_path, instance_defs, "m")
	logger.debug("History Migration control tags successfully verified/created at: {}".format(instances_base_path))
	# ========================================================
	# 3. BUILD THE GLOBAL BENCHMARKING TAG (Outside the UDT)
	# ========================================================
	global_base_path = "[{}]Exchange/HistoryMigration".format(provider)
	benchmark_tag_def = {
		"name": "benchmarkingEnabled",
		"tagType": "AtomicTag",
		"valueSource": "memory",
		"dataType": "Boolean",
		"value": True
	}
	
	# Merge the standalone tag into the parent folder
	system.tag.configure(global_base_path, [benchmark_tag_def], "m")

def reset_tool_metrics(tool_name, provider=DEFAULTPROVIDER):
	logger = system.util.getLogger("exchange.historyMigration.ResetMetrics")
	"""
	Wipes the saved UDT metrics back to 0. 
	Call this from your UI "Start" button before executing a brand new migration.
	"""

	base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(provider, tool_name)
	if system.tag.exists(base_tag):
		tags = [base_tag + "TotalRows", base_tag + "CurrentTagIndex", base_tag + "LastTimestamp", base_tag + "Config", base_tag + "Pause"]
		values = [0, 0, None,{},False]
		system.tag.writeBlocking(tags, values)
	else:
		logger.debug("UDT Instance for {} does not exist".format(tool_name))


# =============================================================================
# BASE CLASS (Shared Utilities & Guardrails)
# =============================================================================
class BaseMigrator(object):
	def __init__(self, dbName, sourceMap, targetMap, retire_source_tags=False, session_id=None):
		self.db = dbName
		self.srcMap = sourceMap
		self.tgtMap = targetMap
		self.retire_source_tags = retire_source_tags
		self.session_id = session_id # Save the session ID!
		self.logger = system.util.getLogger("exchange.history.Migration")

		self.messageUpdateTimeMs = 1000
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self.project = system.util.getProjectName()

		if self.db:
			self.dialect = self._get_db_dialect(self.db)
			self.partitions = self._fetch_partition_list(self.db)
			self.existing_tables = [p['pname'] for p in self.partitions]

	def _check_pause_and_cancel(self, tool_name, provider=DEFAULTPROVIDER):
		"""
		Reads the UDT instance tags to safely terminate the thread if paused or cancelled.
		Stateless Checkpoint Strategy: Does NOT use time.sleep.
		"""
		base_path = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(provider, tool_name)
		pause_tag = base_path + "Pause"
		cancel_tag = base_path + "Cancel"
		
		reads = system.tag.readBlocking([pause_tag, cancel_tag])
		is_paused = reads[0].value if reads[0].quality.isGood() else False
		is_cancelled = reads[1].value if reads[1].quality.isGood() else False

		if is_cancelled:
			self.logger.warn("[{}] Migration thread received CANCEL command. Aborting.".format(tool_name))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Cancelled", tool=tool_name, message="Migration Cancelled by User.", total_rows="N/A", timed=False)
			system.tag.writeBlocking([cancel_tag], [False])
			raise ValueError("CANCELLED_BY_USER")

		if is_paused:
			self.logger.info("[{}] Migration paused. Terminating thread safely. State saved in UDT.".format(tool_name))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Paused", step="Paused", tool=tool_name, message="Thread safely stopped. Click Start to resume.", total_rows="N/A", timed=False)
			raise ValueError("PAUSED_BY_USER")

	def _run_query(self, path, params, tx=None):
		if tx is not None:
			return system.db.runNamedQuery(self.project, path, params, tx)
		else:
			return system.db.runNamedQuery(self.project, path, params)

	def _get_db_dialect(self, db_name):
		try:
			ci = system.db.getConnectionInfo(db_name)
			if ci.getRowCount() > 0:
				raw = ci.getValueAt(0, "DBType").lower()
				if "sql server" in raw: return "mssql"
				if "postgres" in raw: return "postgresql"
				if "mysql" in raw or "maria" in raw: return "mysql"
				if "oracle" in raw: return "oracle"
				return "mssql"
		except: pass
		return "mssql"

	def _fetch_partition_list(self, db_name):
		ds = self._run_query("Exchange/HistoryMigration/Migration/GetAllPartitions", {"database": db_name})
		return [{"pname": r["pname"], "drvid": r["drvid"], "start": r["start_time"], "end": r["end_time"]} for r in ds]

	def _resolve_existing_partition(self, source_start, source_end, target_phys_id, target_partitions):
		for tp in target_partitions:
			if tp["drvid"] == target_phys_id:
				if (tp["start"] <= source_start) and (tp["end"] >= source_end):
					return tp["pname"]
		return None

	def _calculate_target_name(self, source_name):
		src_marker = "_{}_".format(self.srcMap['physicalid'])
		tgt_marker = "_{}_".format(self.tgtMap['physicalid'])
		if src_marker in source_name:
			return source_name.replace(src_marker, tgt_marker, 1)
		return "sqlt_tgt_{}_{}".format(self.tgtMap['physicalid'], source_name)

	def _register_partition(self, table_name, start, end, db_override=None):
		target_db = db_override if db_override else self.db
		params = {"pName": table_name, "drvId": self.tgtMap['physicalid'], "startTime": start, "endTime": end, "database": target_db}
		self._run_query("Exchange/HistoryMigration/Migration/RegisterPartition", params)
		if not db_override: self.existing_tables.append(table_name)

	def _update_metadata(self, tag_map_list, db_override=None):
		target_db = db_override if db_override else self.db
		for tagMap in tag_map_list:
			self._run_query("Exchange/HistoryMigration/Migration/UpdateTagScanClass", {"newLogId": self.tgtMap['logicalid'], "tagId": tagMap['newId'], "database": target_db})
			try:
				orig_ds = self._run_query("Exchange/HistoryMigration/Migration/GetCreatedDate", {"tagId": tagMap['oldId'], "database": self.db})
				new_ds = self._run_query("Exchange/HistoryMigration/Migration/GetCreatedDate", {"tagId": tagMap['newId'], "database": target_db})
				if orig_ds.getRowCount() > 0 and new_ds.getRowCount() > 0:
					orig_created = orig_ds.getValueAt(0, "created")
					new_created = new_ds.getValueAt(0, "created")
					if orig_created is not None and (new_created is None or orig_created < new_created):
						self._run_query("Exchange/HistoryMigration/Migration/UpdateCreatedDate", {"createdDate": orig_created, "tagId": tagMap['newId'], "database": target_db})
			except: pass

			if self.retire_source_tags:
				try:
					timestamp = system.date.toMillis(system.date.now())
					self._run_query("Exchange/HistoryMigration/Migration/RetireSourceTag", {"oldTagId": tagMap['oldId'], "timestamp": timestamp, "database": self.db})
				except Exception as e:
					self.logger.error("Failed to retire source tag ID {}. Error: {}".format(tagMap['oldId'], str(e)))

	def _sendSessionMessage(self, messageType, step="N/A", status="N/A", message="Running Update", total_rows="N/A", tool="Migrate", timed=True):
		nowTime = system.date.now()
		if system.date.isAfter(nowTime, system.date.addMillis(self.messageUpdateSent, self.messageUpdateTimeMs)) or timed == False:
			# Check if we have a session ID and route the message directly to it!
			if self.session_id:
				system.perspective.sendMessage(messageType=messageType, payload={"tool": tool, "message": message, "status": status, "step": step, "totalRows": total_rows, "elapseTime": system.date.millisBetween(self.messageStartTime, nowTime)}, scope="session", sessionId=self.session_id)
			else:
				# Fallback for synchronous scripts
				system.perspective.sendMessage(messageType=messageType, payload={"tool": tool, "message": message, "status": status, "step": step, "totalRows": total_rows, "elapseTime": system.date.millisBetween(self.messageStartTime, nowTime)}, scope="session")
			self.messageUpdateSent = nowTime

	def prepare_timescale_target(self, target_db):
		try:
			ext_check = self._run_query("Exchange/HistoryMigration/TimescalePrep/CheckTimescaleExtension", {"database": target_db})
			if hasattr(ext_check, 'getRowCount'): 
				if ext_check.getRowCount() == 0 or int(ext_check.getValueAt(0, 0)) == 0: return
			else:
				try:
					if int(ext_check) == 0: return
				except: return

			active_table = self._run_query("Exchange/HistoryMigration/TimescalePrep/GetActivePartition", {"database": target_db})
			if not active_table: return
			self._run_query("Exchange/HistoryMigration/TimescalePrep/UpdatePartitionBounds", {"tableName": active_table, "database": target_db})
			self._run_query("Exchange/HistoryMigration/TimescalePrep/CreateHypertable", {"tableName": active_table, "database": target_db})
			if hasattr(self, 'tgt_partitions') and target_db == getattr(self, 'tgt_db', None):
				self.tgt_partitions = self._fetch_partition_list(target_db)
		except Exception as e:
			self.logger.error("Error preparing TimescaleDB: " + str(e))

	def _fetch_tag_path(self, tag_id):
		try:
			target_db = getattr(self, 'db', None) 
			if not target_db: return None
			ds = self._run_query("Exchange/HistoryMigration/Migration/GetTagPath", {"tagId": tag_id, "database": target_db})
			if ds.getRowCount() > 0: return ds.getValueAt(0, "tagpath")
		except: pass
		return None

	def _migrate_annotations_to_historian(self, tag_map_list, history_provider, tag_provider, gateway_name, is_v83_or_newer):
		for tagMap in tag_map_list:
			tag_path = tagMap.get('targetPath') or self._fetch_tag_path(tagMap.get('oldId'))
			if not tag_path: continue

			if is_v83_or_newer:
				formatted_path = self._build_83_path(history_provider, gateway_name, tag_provider, tag_path)
			else:
				formatted_path = "[{}/{}:{}]{}".format(history_provider, gateway_name, tag_provider, tag_path)

			notes = self._run_query("Exchange/HistoryMigration/CrossDB/GetAnnotations", {"oldTagId": tagMap.get('oldId'), "database": getattr(self, 'db', None)})
			if notes and notes.getRowCount() > 0:
				paths, starts, ends, types, data = [], [], [], [], []
				for i in range(notes.getRowCount()):
					paths.append(formatted_path)
					start_ms, end_ms = notes.getValueAt(i, "start_time"), notes.getValueAt(i, "end_time")
					starts.append(system.date.fromMillis(start_ms) if start_ms else system.date.now())
					ends.append(system.date.fromMillis(end_ms) if end_ms else None)
					types.append(notes.getValueAt(i, "type"))
					data.append(notes.getValueAt(i, "datavalue"))
				try:
					if is_v83_or_newer: system.historian.storeAnnotations(paths, starts, ends, types, data)
					else: system.tag.storeAnnotations(paths, starts, ends, types, data)
				except Exception as e:
					self.logger.error("Failed to migrate annotations for %s: %s" % (tag_path, str(e)))

	def purge_retired_tag_data(self, tag_map_list, target_db):
		tag_ids = [t['oldId'] for t in tag_map_list if t.get('oldId') is not None]
		if not tag_ids: return 0
		partitions = self._fetch_partition_list(target_db)
		partition_names = list(set([p['pname'] for p in partitions]))
		total_deleted = 0
		tag_chunks = [tag_ids[i:i + 500] for i in range(0, len(tag_ids), 500)]
		dialect = self._get_db_dialect(target_db)

		for pname in partition_names:
			safe_pname = "[%s]" % pname if "mssql" in dialect else "`%s`" % pname if "mysql" in dialect else '"%s"' % pname
			for chunk in tag_chunks:
				id_string = ",".join(map(str, chunk))
				try:
					rows = self._run_query("Exchange/HistoryMigration/Migration/PurgeRetiredData", {"tableName": safe_pname, "idString": id_string, "database": target_db})
					if rows: total_deleted += rows
				except Exception as e:
					self.logger.error("Purge failed on table %s: %s" % (safe_pname, str(e)))
		return total_deleted

	def _build_83_path(self, history_provider, gateway_name, tag_provider, raw_tag_path):
		hp = str(history_provider).strip('/')
		gw = str(gateway_name).strip('/')
		tp = str(tag_provider).strip('/')
		tag = str(raw_tag_path).strip('/')
		if "/tag:" in tag: tag = tag.split("/tag:")[1]
		return "histprov:{}:/sys:{}:/prov:{}:/tag:{}".format(hp, gw, tp, tag)

	def _detect_single_table(self, partition_list, target_drvid):
		INFINITE_THRESHOLD = 4102444800000 
		for p in partition_list:
			if p.get('drvid') == target_drvid:
				if p.get('end', 0) >= INFINITE_THRESHOLD or p.get('start', -1) == 0:
					return True, p['pname']
		return False, None

	def _get_target_table_by_time(self, timestamp_ms, target_drvid, target_partitions):
		for p in target_partitions:
			if p.get('drvid') == target_drvid:
				if p.get('start', 0) <= timestamp_ms < p.get('end', 0):
					return p['pname']
		return None

	def _batch_insert(self, target_db, target_dialect, table, dataset, new_id, batch_size):
		batch_data = []
		for i in range(dataset.getRowCount()):
			batch_data.append([new_id, dataset.getValueAt(i, "intvalue"), dataset.getValueAt(i, "floatvalue"), dataset.getValueAt(i, "stringvalue"), dataset.getValueAt(i, "datevalue"), dataset.getValueAt(i, "dataintegrity"), dataset.getValueAt(i, "t_stamp")])
			if len(batch_data) >= batch_size:
				self._flush_batch(target_db, target_dialect, table, batch_data)
				batch_data = []
		if len(batch_data) > 0: 
			self._flush_batch(target_db, target_dialect, table, batch_data)

	def _flush_batch(self, target_db, target_dialect, table, data):
		placeholders = ", ".join(["(?, ?, ?, ?, ?, ?, ?)"] * len(data))
		query = "INSERT INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES %s" % (table, placeholders)
		
		if target_dialect == "mysql": query = "INSERT IGNORE INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES %s" % (table, placeholders)
		elif target_dialect == "postgresql": query = query + " ON CONFLICT (tagid, t_stamp) DO NOTHING"
		
		flat_args = [item for sublist in data for item in sublist]
		txId = system.db.beginTransaction(target_db)
		try: 
			system.db.runPrepUpdate(query, flat_args, target_db, tx=txId)
			system.db.commitTransaction(txId)
		except JavaException as e: 
			system.db.rollbackTransaction(txId)
			self._fallback_single_insert(target_db, target_dialect, table, data)
		except Exception as e:
			system.db.rollbackTransaction(txId)
			self.logger.error("DATABASE INSERT FAILED on table %s. Error: %s" % (table, str(e)))
		finally:
			system.db.closeTransaction(txId)

	def _fallback_single_insert(self, target_db, target_dialect, table, data):
		base_query = "INSERT INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES (?, ?, ?, ?, ?, ?, ?)" % table
		if target_dialect == "mysql": 
			base_query = "INSERT IGNORE INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES (?, ?, ?, ?, ?, ?, ?)" % table
		elif target_dialect == "postgresql": 
			base_query = base_query + " ON CONFLICT (tagid, t_stamp) DO NOTHING"
			
		success_count = 0
		for row in data:
			try:
				system.db.runPrepUpdate(base_query, row, target_db)
				success_count += 1
			except JavaException: pass 
			except Exception: pass 


# =============================================================================
# TOOL 1: INTERNAL MIGRATOR (Same Database Transfer)
# =============================================================================
class InternalMigrator(BaseMigrator):
	def migrate(self, tag_map_list):
		if self.dialect == "oracle":
			self.logger.error("Oracle strictly unsupported.")
			return 0

		tool_name = "InternalMigrator"
		base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(DEFAULTPROVIDER,tool_name)
		
		# --- METRIC RESTORE ---
		reads = system.tag.readBlocking([base_tag + "TotalRows", base_tag + "CurrentTagIndex"])
		total_rows = reads[0].value if reads[0].value else 0
		start_idx = reads[1].value if reads[1].value else 0

		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]
		self.messageStartTime = system.date.now()
		
		# ==========================================
		# NEW: THROTTLE TRACKER
		# Update the UDT periodically instead of every loop
		# ==========================================
		last_udt_update = system.date.now()
		udt_update_interval_ms = 3000 # 3 seconds
		
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool=tool_name, message="InternalMigrator", total_rows=total_rows, timed=True)

		try:
			for tag_index in range(start_idx, len(tag_map_list)):
				tagMap = tag_map_list[tag_index]
				
				for part in source_parts:
					self._check_pause_and_cancel(tool_name)
					
					target_table = self._resolve_existing_partition(part["start"], part["end"], self.tgtMap['physicalid'], self.partitions)
					if not target_table:
						target_table = self._calculate_target_name(part["pname"])
						if not target_table: continue
						if target_table not in self.existing_tables:
							self._run_query("Exchange/HistoryMigration/Migration/Mirror/Mirror_%s" % self.dialect, {"targetTable": target_table, "sourceTable": part["pname"], "database": self.db})
							self._register_partition(target_table, part["start"], part["end"])
							self.partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})
					
					txId = system.db.beginTransaction(self.db)
					try:
						rows = self._run_query("Exchange/HistoryMigration/Migration/ConsolidateTagData", {"targetTable": target_table, "sourceTable": part["pname"], "newTagId": tagMap['newId'], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)
						self._run_query("Exchange/HistoryMigration/Migration/MoveAnnotations", {"newTagId": tagMap['newId'], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)
						if rows > 0:
							total_rows += rows
							self._run_query("Exchange/HistoryMigration/Migration/DeleteSourceData", {"sourceTable": part["pname"], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)
						system.db.commitTransaction(txId)
					except Exception as e:
						system.db.rollbackTransaction(txId)
						if str(e) in ("PAUSED_BY_USER", "CANCELLED_BY_USER"): raise
						self.logger.error("Error migrating partition %s" % part["pname"], e)
					finally:
						system.db.closeTransaction(txId)
					
					# ==========================================
					# THROTTLED UDT UPDATE
					# Only ping the UDT if 3 seconds have passed
					# ==========================================
					now = system.date.now()
					if system.date.millisBetween(last_udt_update, now) > udt_update_interval_ms:
						system.tag.writeAsync([base_tag + "TotalRows"], [total_rows])
						last_udt_update = now
					
					# Frequent UI Updates per partition chunk
					self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="Internal Migrator", message="InternalMigrator", total_rows=total_rows, timed=True)
				
				# Save Tag Index Progress to UDT once the *entire tag* is successfully done
				system.tag.writeAsync([base_tag + "CurrentTagIndex", base_tag + "TotalRows"], [tag_index + 1, total_rows])
				last_udt_update = system.date.now() # Reset the throttle timer
				
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool=tool_name, message="Processed Tag {}/{}".format(tag_index+1, len(tag_map_list)), total_rows=total_rows, timed=True)

		except ValueError as ve:
			# ==========================================
			# PERFECT ACCURACY GUARANTEE
			# If the user pauses, push one final update before the thread dies!
			# ==========================================
			system.tag.writeBlocking([base_tag + "TotalRows"], [total_rows])
			raise ve

		self._update_metadata(tag_map_list)
		if checkBenchMarkStatus():
		# --- AUDIT LOGGING ---
			try:
				config_val = system.tag.readBlocking([base_tag + "Config"])[0].value
				config_json = str(config_val) if config_val is not None else "{}"
				log_migration_metrics(tool_name, self.db, self.dialect, self.db, self.dialect, self.messageStartTime, total_rows, config_json)
			except Exception as e:
				self.logger.warn("Audit log skipped: {}".format(str(e)))
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool=tool_name, message="InternalMigrator", total_rows=total_rows, timed=False)
		return total_rows

# =============================================================================
# TOOL 2: CROSS-DB MIGRATOR (SQL to SQL Transfer)
# =============================================================================
class CrossDBMigrator(BaseMigrator):
	def __init__(self, source_db, target_db, sourceMap, targetMap, retire_source_tags=False, BATCH_SIZE=10000, CHUNK_SIZE=86400000, session_id=None):
		# Pass the session_id up into the BaseMigrator
		super(CrossDBMigrator, self).__init__(source_db, sourceMap, targetMap, retire_source_tags, session_id=session_id)
		self.logger = system.util.getLogger("exchange.historyMigration.SqlToSql")
		self.tgt_db = target_db
		self.tgt_dialect = self._get_db_dialect(self.tgt_db)
		self.tgt_partitions = self._fetch_partition_list(self.tgt_db)
		self.tgt_existing_tables = [p['pname'] for p in self.tgt_partitions]

		self.src_single_table, self.src_master_table = self._detect_single_table(self.partitions, self.srcMap['physicalid'])
		self.single_table_mode, self.master_target_table = self._detect_single_table(self.tgt_partitions, self.tgtMap['physicalid'])

		# BLINDLY TRUST THE CALLER
		self.BATCH_SIZE = BATCH_SIZE
		self.CHUNK_SIZE = CHUNK_SIZE

	def migrate(self, tag_map_list):
		if self.dialect == "oracle" or self.tgt_dialect == "oracle": return 0
		if self.src_single_table and not self.single_table_mode: return 0
		
		tool_name = "CrossDBMigrator"
		base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(DEFAULTPROVIDER,tool_name)
		bookmark_tag = base_tag + "LastTimestamp"
		
		# --- METRIC RESTORE ---
		reads = system.tag.readBlocking([base_tag + "TotalRows", base_tag + "CurrentTagIndex", bookmark_tag])
		total_rows = reads[0].value if reads[0].value else 0
		start_idx = reads[1].value if reads[1].value else 0
		
		# Store the resume timestamp in a local Python variable
		last_time_val = reads[2].value
		resume_time_ms = system.date.toMillis(last_time_val) if last_time_val else None

		if self.single_table_mode:
			try: system.db.runPrepUpdate("UPDATE sqlth_partitions SET start_time = 0 WHERE pname = ?", [self.master_target_table], self.tgt_db)
			except: pass

		self.messageStartTime = system.date.now()
		
		# --- THROTTLE TRACKER ---
		last_udt_update = system.date.now()
		udt_update_interval_ms = 3000 # 3 seconds

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated",  tool=tool_name, message="CrossDBMigrator", total_rows=total_rows, timed=True)

		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]

		try:
			for tag_index in range(start_idx, len(tag_map_list)):
				tagMap = tag_map_list[tag_index]
				
				for part in source_parts:
					curr = part["start"]
					end = part["end"]
					
					# --- SPILLOVER BUFFER ---
					spillover_end = end + 86400000 
					
					# --- SMART RESUME TIMESTAMP ---
					if resume_time_ms and spillover_end <= resume_time_ms: 
						continue
					elif resume_time_ms and curr < resume_time_ms < spillover_end:
						curr = resume_time_ms
					
					while curr < spillover_end:
						self._check_pause_and_cancel(tool_name)
						
						# Apply self.CHUNK_SIZE
						next_chunk = min(curr + self.CHUNK_SIZE, spillover_end)
						target_table = self.master_target_table if self.single_table_mode else self._get_target_table_by_time(curr, self.tgtMap['physicalid'], self.tgt_partitions)
						
						if not target_table and not self.single_table_mode:
							target_table = self._calculate_target_name(part["pname"])
							if target_table and target_table not in self.tgt_existing_tables:
								self._run_query("Exchange/HistoryMigration/CrossDB/CreateSchema_%s" % self.tgt_dialect, {"tableName": target_table, "database": self.tgt_db})
								self._register_partition(target_table, part["start"], part["end"], db_override=self.tgt_db)
								self.tgt_existing_tables.append(target_table)
								self.tgt_partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})
								if self.tgt_dialect == 'postgresql':
									self.prepare_timescale_target(self.tgt_db)
									self.single_table_mode, self.master_target_table = self._detect_single_table(self.tgt_partitions, self.tgtMap['physicalid'])
									if self.single_table_mode: target_table = self.master_target_table

						if not target_table: 
							curr = next_chunk
							continue

						data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", {"tableName": part["pname"], "tagId": tagMap['oldId'], "startTime": curr, "endTime": next_chunk, "database": self.db})
						if data.getRowCount() > 0:
							# Apply self.BATCH_SIZE
							self._batch_insert(self.tgt_db, self.tgt_dialect, target_table, data, tagMap['newId'], self.BATCH_SIZE)
							total_rows += data.getRowCount()

						curr = next_chunk
						self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Starting Chunk: {}".format(system.date.format(system.date.fromMillis(curr),"MM/dd/yyyy")),  tool=tool_name, message="CrossDBMigrator", total_rows=total_rows, timed=True)
						
						# --- THROTTLED UDT UPDATE ---
						now = system.date.now()
						if system.date.millisBetween(last_udt_update, now) > udt_update_interval_ms:
							system.tag.writeAsync([bookmark_tag, base_tag + "TotalRows"], [system.date.fromMillis(curr), total_rows])
							last_udt_update = now
					
					# Periodic UI updates
					self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool=tool_name, message="Tag {}/{} - Processing".format(tag_index+1, len(tag_map_list)), total_rows=total_rows, timed=True)		

				# CLEAR LOCAL VARIABLE
				resume_time_ms = None
				system.tag.writeAsync([base_tag + "CurrentTagIndex", bookmark_tag], [tag_index + 1, None])
				last_udt_update = system.date.now() # Reset throttle timer

		except ValueError as ve:
			# --- PERFECT ACCURACY GUARANTEE (On Pause/Cancel) ---
			if 'curr' in locals():
				system.tag.writeBlocking([bookmark_tag, base_tag + "TotalRows"], [system.date.fromMillis(curr), total_rows])
			raise ve

		self._migrate_annotations(tag_map_list)
		self._update_metadata(tag_map_list, db_override=self.tgt_db)
		
		if checkBenchMarkStatus():
			# --- AUDIT LOGGING ---
			try:
				config_val = system.tag.readBlocking([base_tag + "Config"])[0].value
				config_json = str(config_val) if config_val is not None else "{}"
				log_migration_metrics(tool_name, self.db, self.dialect, self.tgt_db, self.tgt_dialect, self.messageStartTime, total_rows, config_json, audit_db=BENCHMARKING['storageDB'])
			except Exception as e:
				self.logger.warn("Audit log skipped: {}".format(str(e)))
			
		# Final UI Success Update
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete",  tool=tool_name, message="CrossDBMigrator", total_rows=total_rows, timed=False)
		
		return total_rows

	def _migrate_annotations(self, tag_map_list):
		for tagMap in tag_map_list:
			notes = self._run_query("Exchange/HistoryMigration/CrossDB/GetAnnotations", {"oldTagId": tagMap['oldId'], "database": self.db})
			if notes.getRowCount() > 0:
				for i in range(notes.getRowCount()):
					params = {"newTagId": tagMap['newId'], "start": notes.getValueAt(i, "start_time"), "end": notes.getValueAt(i, "end_time"), "type": notes.getValueAt(i, "type"), "dataVal": notes.getValueAt(i, "datavalue"), "annoId": notes.getValueAt(i, "annotationid"), "database": self.tgt_db}
					self._run_query("Exchange/HistoryMigration/CrossDB/InsertAnnotation", params)


# =============================================================================
# TOOL 3: CSV TO HISTORIAN MIGRATOR
# =============================================================================
class CsvMigrator(BaseMigrator):
	def __init__(self, source_filepath, history_provider, tag_provider, tag_path, gateway_name, selected_tz_value="+0000", delete_source_file=False, batchSize=1000, rows_per_file=50000, session_id=None):
		# Pass the session_id up into the BaseMigrator!
		super(CsvMigrator, self).__init__(None, {}, {}, False, session_id=session_id)
		
		self.logger = system.util.getLogger("exchange.historyMigration.CSV")
		self.batchSize = batchSize
		self.source_filepath = source_filepath
		self.history_provider = history_provider
		self.tag_provider = tag_provider
		self.tag_path = tag_path
		self.gateway_name = gateway_name
		self.tz_value = selected_tz_value
		self.delete_source_file = delete_source_file 
		self.TIMESTAMP_FORMAT = "M/d/yyyy H:mm:ss.SSS Z" 
		self.is_v83_or_newer = str(system.util.getVersion())[:3] in ("8.3", "8.4")
		self.rows_per_file = rows_per_file

	def migrate(self):
		tool_name = "CsvMigrator"
		base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(DEFAULTPROVIDER, tool_name)
		
		# --- METRIC RESTORE ---
		reads = system.tag.readBlocking([base_tag + "TotalRows", base_tag + "CurrentTagIndex"])
		total_written = reads[0].value if reads[0].value else 0
		start_chunk_idx = reads[1].value if reads[1].value else 0

		try:
			source_dir = os.path.dirname(self.source_filepath)
			temp_dir = os.path.join(source_dir, "temp_csv_chunks")
			chunk_files = []

			# ==========================================
			# THE FIX: Only split the file if we are starting a brand new job!
			# ==========================================
			if start_chunk_idx == 0:
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="CsvMigrator", message="Starting CSV parsing & chunking...", total_rows=total_written, timed=True)
				chunk_files, temp_dir = self._split_csv(self.source_filepath, "csv_chunk", self.rows_per_file)
			else:
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Resumed", tool="CsvMigrator", message="Locating remaining CSV chunks...", total_rows=total_written, timed=True)
				
				if os.path.exists(temp_dir):
					# Scan the temp directory for the remaining unprocessed files
					for f in os.listdir(temp_dir):
						if f.startswith("csv_chunk_") and f.endswith(".csv"):
							chunk_files.append(os.path.join(temp_dir, f))
					
					# Sort them mathematically so chunk_2 processes before chunk_10!
					chunk_files.sort(key=lambda x: int(os.path.basename(x).replace("csv_chunk_", "").replace(".csv", "")))

			if not chunk_files: 
				return 0

			for chunk_path in chunk_files:
				self._check_pause_and_cancel(tool_name)
				
				# Extract the actual chunk number from the filename (e.g., "csv_chunk_5.csv" -> 5)
				current_chunk_num = int(os.path.basename(chunk_path).replace("csv_chunk_", "").replace(".csv", ""))
				
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="CsvMigrator", message="Processing chunk #{}".format(current_chunk_num), total_rows=total_written, timed=True)
				
				data = self._convert_chunk_file(chunk_path)
				if data and len(data) > 0:
					written = self._batchWrites(data, batchSize=self.batchSize)
					total_written += written
				
				# SAVE METRICS: We use the extracted chunk number so the UDT is always 100% accurate
				system.tag.writeAsync([base_tag + "CurrentTagIndex", base_tag + "TotalRows"], [current_chunk_num, total_written])

				# INSTANT TEMP FILE CLEANUP
				try:
					os.remove(chunk_path)
				except Exception as e:
					self.logger.warn("Could not delete temporary chunk file {}: {}".format(chunk_path, str(e)))

			# Final Cleanup of the original source file and empty temp folder once EVERYTHING is done
			if self.delete_source_file:
				import shutil
				try:
					shutil.rmtree(temp_dir) 
					os.remove(self.source_filepath) 
				except: pass

			if checkBenchMarkStatus():
		# --- AUDIT LOGGING ---
				try:
					# Grab the JSON config
					config_val = system.tag.readBlocking([base_tag + "Config"])[0].value
					config_json = str(config_val) if config_val is not None else "{}"
					
					# CSV Migrator doesn't have a src_prov. The source is a file, the target is the Historian.
					src_name = "CSV File"
					tgt_name = getattr(self, "history_provider", "Native Historian") 
					total_rows = total_written
					# Make sure 'total_rows' matches the exact variable your CSV script returns on the next line!
					log_migration_metrics(tool_name, src_name, "File", tgt_name, "Native API", self.messageStartTime, total_rows, config_json, audit_db=BENCHMARKING['storageDB'])
					
				except Exception as e:
					self.logger.warn("Audit log skipped: {}".format(str(e)))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="CsvMigrator", message="Successfully migrated CSV!", total_rows=total_written, timed=False)		
			self._sendSessionMessage(
				messageType="CSVMigrationComplete", 
				status="DONE", 
				step="DONE", 
				tool="CsvMigrator", 
				message="DONE", 
				total_rows=total_written, # Fixed: this was previously sending the file list instead of row count
				timed=False
			)
			return total_written

		except ValueError as ve:
			raise ve # Let the pause explicitly bubble up
		except Exception as e:
			if str(e) in ("PAUSED_BY_USER", "CANCELLED_BY_USER"): raise
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Error", tool="CsvMigrator", message="Crashed: " + str(e), total_rows=0, timed=False)
			return 0

	def _batchWrites(self, data, batchSize=1000):
		# ==========================================
		# ULTIMATE SAFEGUARD: Bulletproof the loop
		# Forcibly strip out None, null, or bad strings from UDTs
		# ==========================================
		try:
			if batchSize is None:
				safe_batch = 1000
			else:
				safe_batch = int(batchSize)
				if safe_batch <= 0: 
					safe_batch = 1000
		except Exception:
			safe_batch = 1000
		# ==========================================

		if self.is_v83_or_newer: 
			formatted_path = self._build_83_path(self.history_provider, self.gateway_name, self.tag_provider, self.tag_path)
		else: 
			formatted_path = self.tag_path

		count = len(data)
		total_written = 0

		# Make absolutely sure safe_batch is used here!
		for i in range(0, count, safe_batch):
			start = i
			end = min(i + safe_batch, count)
			values, paths, timestamps, qualities = [], [], [], []
			for j in range(start, end):
				values.append(data[j]["value"] * 1.0)
				timestamps.append(data[j]["timestamp"])
				qualities.append(192) 
				paths.append(formatted_path)

			if self.is_v83_or_newer: 
				system.historian.storeDataPoints(paths=paths, values=values, qualities=qualities, timestamps=timestamps)
			else: 
				system.tag.storeTagHistory(self.history_provider, self.tag_provider, paths, values, qualities, timestamps)
			
			total_written += (end - start)
			
		return total_written	

	def _split_csv(self, source_filepath, result_file_prefix, rows_per_file):
		source_dir = os.path.dirname(source_filepath)
		dest_folder = os.path.join(source_dir, "temp_csv_chunks")
		created_chunk_files = [] 
		if not os.path.exists(dest_folder): os.makedirs(dest_folder)

		with open(source_filepath, 'rb') as source_file:
			reader = csv.reader(source_file)
			try: header = next(reader) 
			except StopIteration: return [], dest_folder 

			file_number, row_counter = 1, 0
			current_output_file, current_writer = None, None

			try:
				for row in reader:
					if row_counter == 0 or row_counter >= rows_per_file:
						if current_output_file: current_output_file.close()
						filenameCSV = "{}_{}.csv".format(result_file_prefix, file_number)
						output_filepath = os.path.join(dest_folder, filenameCSV)
						created_chunk_files.append(output_filepath)
						current_output_file = open(output_filepath, 'wb')
						current_writer = csv.writer(current_output_file)
						current_writer.writerow(header)
						row_counter = 0
						file_number += 1
						self._sendSessionMessage(
							messageType="MigrationUpdate", 
							status="Running", 
							step="Splitting CSV", 
							tool="CSV Migrator", 
							message="Created chunk: " + filenameCSV, 
							total_rows=0,
							timed=True
						)
					current_writer.writerow(row)
					row_counter += 1
			finally:
				if current_output_file and not current_output_file.closed:
					current_output_file.close()
		return created_chunk_files, dest_folder

	def _convert_chunk_file(self, chunk_filepath):
		data_list = []
		with open(chunk_filepath, 'rb') as csv_file:
			reader = csv.DictReader(csv_file, delimiter=',')
			headers = reader.fieldnames
			if not headers or len(headers) < 3: return []
			value_column_name = headers[2]
			for row in reader:
				try:
					datetime_str = row['DATE'] + " " + row['TIME'] + " " + self.tz_value
					parsed_timestamp = system.date.parse(datetime_str, self.TIMESTAMP_FORMAT)
					data_list.append({"timestamp": parsed_timestamp, "value": float(row[value_column_name])})
				except: pass 
		return data_list

# =============================================================================
# TOOL 4: SQL TO NATIVE HISTORIAN MIGRATOR
# =============================================================================
class SqlToHistorianMigrator(BaseMigrator):
	def __init__(self, source_db, history_provider, tag_provider, gateway_name, sourceMap, targetMap, delete_source_data=False, retire_source_tags=False, BATCH_SIZE=10000, CHUNK_SIZE=7200000, session_id=None):
		# Pass session_id up to the BaseMigrator
		super(SqlToHistorianMigrator, self).__init__(source_db, sourceMap, targetMap, retire_source_tags, session_id=session_id)
		self.history_provider = history_provider
		self.tag_provider = tag_provider
		self.gateway_name = gateway_name
		self.delete_source_data = delete_source_data
		self.is_v83_or_newer = str(system.util.getVersion())[:3] in ("8.3", "8.4")
		
		# BLINDLY TRUST THE CALLER: The UI Script handles all validation now.
		# Just casting to int as a tiny safety net in case the UI passes a float.
		self.BATCH_SIZE = int(BATCH_SIZE)
		self.CHUNK_SIZE = int(CHUNK_SIZE) 

	def migrate(self, tag_map_list):
		tool_name = "SqlToNative"
		base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(DEFAULTPROVIDER,tool_name)
		bookmark_tag = base_tag + "LastTimestamp"
		
		# --- METRIC RESTORE ---
		# Read the bookmark exactly ONCE at the start of the job
		reads = system.tag.readBlocking([base_tag + "TotalRows", base_tag + "CurrentTagIndex", bookmark_tag])
		total_rows = reads[0].value if reads[0].value else 0
		start_idx = reads[1].value if reads[1].value else 0
		
		# Store the resume timestamp in a local Python variable to prevent async race conditions
		last_time_val = reads[2].value
		resume_time_ms = system.date.toMillis(last_time_val) if last_time_val else None
		
		self.messageStartTime = system.date.now()
		
		# --- THROTTLE TRACKER ---
		last_udt_update = system.date.now()
		udt_update_interval_ms = 3000 # 3 seconds

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool=tool_name, message="Starting SQL Extraction...", total_rows=total_rows, timed=True)

		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]
		
		try:
			for tag_index in range(start_idx, len(tag_map_list)):
				tagMap = tag_map_list[tag_index]
				tag_path = tagMap.get('targetPath') or self._fetch_tag_path(tagMap.get('oldId'))
				if not tag_path: continue

				for part in source_parts:
					curr = part["start"]
					end = part["end"]

					# --- SPILLOVER BUFFER ---
					# Add 24 hours to the theoretical end time to catch trailing data
					spillover_end = end + 86400000 

					# --- SMART RESUME CHECK ---
					# Use the local variable instead of reading from the Gateway
					if resume_time_ms and spillover_end <= resume_time_ms: 
						continue
					elif resume_time_ms and curr < resume_time_ms < spillover_end:
						curr = resume_time_ms
						self.logger.info("Resuming migration from bookmark...")

					while curr < spillover_end:
						self._check_pause_and_cancel(tool_name)
						
						# Apply the exact CHUNK_SIZE dictated by the UI
						next_chunk = min(curr + self.CHUNK_SIZE, spillover_end)
						
						data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", {"tableName": part["pname"], "tagId": tagMap['oldId'], "startTime": curr, "endTime": next_chunk, "database": self.db})

						if data.getRowCount() > 0:
							# Apply the exact BATCH_SIZE dictated by the UI
							total_rows += self._batch_write_to_historian(data, tag_path, self.BATCH_SIZE)
							if self.delete_source_data:
								try: self._run_query("Exchange/HistoryMigration/Migration/DeleteSourceData", {"sourceTable": part["pname"], "oldTagId": tagMap['oldId'], "database": self.db})
								except: pass
						
						curr = next_chunk
						
						# --- THROTTLED UDT UPDATE ---
						now = system.date.now()
						if system.date.millisBetween(last_udt_update, now) > udt_update_interval_ms:
							system.tag.writeAsync([bookmark_tag, base_tag + "TotalRows"], [system.date.fromMillis(curr), total_rows])
							last_udt_update = now

						# Frequent UI Updates per chunk
						self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Extracting Data", tool=tool_name, message="Routing through Gateway Engine", total_rows=total_rows, timed=True)

				# ==========================================
				# CLEAR LOCAL VARIABLE
				# Wipe the local resume time so the next tag starts from the beginning!
				# ==========================================
				resume_time_ms = None

				# Tag fully processed: Increment index and wipe bookmark for next tag
				system.tag.writeAsync([base_tag + "CurrentTagIndex", bookmark_tag], [tag_index + 1, None])
				last_udt_update = system.date.now() # Reset throttle
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Extracting Data", tool=tool_name, message="Processed Tag {}/{}".format(tag_index+1, len(tag_map_list)), total_rows=total_rows, timed=True)		

		except ValueError as ve:
			# --- PERFECT ACCURACY GUARANTEE (On Pause/Cancel) ---
			# Added locals() check to ensure 'curr' is defined before saving
			if 'curr' in locals():
				system.tag.writeBlocking([bookmark_tag, base_tag + "TotalRows"], [system.date.fromMillis(curr), total_rows])
			raise ve

		self._migrate_annotations_to_historian(tag_map_list, self.history_provider, self.tag_provider, self.gateway_name, self.is_v83_or_newer)
		
		if checkBenchMarkStatus():
			# --- AUDIT LOGGING ---
			try:
				config_val = system.tag.readBlocking([base_tag + "Config"])[0].value
				config_json = str(config_val) if config_val is not None else "{}"
				log_migration_metrics(tool_name, self.db, self.dialect, self.history_provider, "systemNativeWrite", self.messageStartTime, total_rows, config_json, audit_db=BENCHMARKING['storageDB'])
			except Exception as e:
				self.logger.warn("Audit log skipped: {}".format(str(e)))
			
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool=tool_name, message="Migration Complete", total_rows=total_rows, timed=False)		
		return total_rows

	def _batch_write_to_historian(self, dataset, base_tag_path, batchSize=1000):
		import time
		import java.lang.Exception as JavaException
		if self.is_v83_or_newer: formatted_path = self._build_83_path(self.history_provider, self.gateway_name, self.tag_provider, base_tag_path)
		else: formatted_path = "[{}]{}".format(self.tag_provider, base_tag_path)

		count = dataset.getRowCount()
		total_written = 0
		max_retries = 5

		for i in range(0, count, batchSize):
			start = i
			end = min(i + batchSize, count)
			values, paths, timestamps, qualities = [], [], [], []
			
			for j in range(start, end):
				raw_tstamp = dataset.getValueAt(j, "t_stamp")
				if raw_tstamp is None: continue 
				
				try:
					if hasattr(raw_tstamp, 'getTime'): epoch_ms = long(raw_tstamp.getTime())
					else: epoch_ms = long(raw_tstamp)
					clean_tstamp = system.date.fromMillis(epoch_ms)
				except: continue 

				float_val = dataset.getValueAt(j, "floatvalue")
				int_val = dataset.getValueAt(j, "intvalue")
				str_val = dataset.getValueAt(j, "stringvalue")
				
				actual_value = float_val if float_val is not None else int_val if int_val is not None else str_val
				quality = dataset.getValueAt(j, "dataintegrity") or 192

				values.append(actual_value)
				timestamps.append(clean_tstamp) 
				qualities.append(quality)
				paths.append(formatted_path)

			if len(paths) == 0: continue

			for attempt in range(max_retries):
				try:
					if self.is_v83_or_newer: 
						system.historian.storeDataPoints(paths=paths, values=values, qualities=qualities, timestamps=timestamps)
					else: 
						system.tag.storeTagHistory(self.history_provider, self.tag_provider, paths, values, qualities, timestamps)
					total_written += len(paths)
					break 
				except JavaException as je:
					err_str = str(je.getMessage())
					if "DataOverflowException" in err_str or "buffer full" in err_str.lower():
						time.sleep(2)
						if attempt == max_retries - 1: self.logger.error("Max retries reached.")
					else: break 
				except: break 
		return total_written

# =============================================================================
# TOOL 5: NATIVE-TO-ANYWHERE MIGRATOR (Core Historian to Anything)
# =============================================================================
class NativeToAnywhereMigrator(BaseMigrator):
	# Added BATCH_SIZE to the initialization arguments
	def __init__(self, source_history_provider, target_history_provider, target_tag_provider, gateway_name, delete_source_data=False, chunk_hrs=12, BATCH_SIZE=2500, session_id=None):
		# Pass session_id up to the BaseMigrator
		super(NativeToAnywhereMigrator, self).__init__(None, {}, {}, False, session_id=session_id)
		self.logger = system.util.getLogger("exchange.historyMigration.NativeMigrator")
		self.src_prov = source_history_provider
		self.tgt_prov = target_history_provider
		self.tgt_tag_prov = target_tag_provider
		self.tgt_gw = gateway_name
		self.delete_source = delete_source_data
		self.is_v83 = str(system.util.getVersion())[:3] in ("8.3", "8.4")
		
		# BLINDLY TRUST THE CALLER
		self.chunk_hrs = int(chunk_hrs)
		self.BATCH_SIZE = int(BATCH_SIZE)

	def migrate(self, tag_map_list, start_time=None, end_time=None):
		import time 
		import java.lang.Exception as JavaException 
		
		tool_name = "NativeMigrator"
		base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(DEFAULTPROVIDER,tool_name)
		bookmark_tag = base_tag + "LastTimestamp"

		self.messageStartTime = system.date.now()

		# --- METRIC RESTORE ---
		# Read the bookmark exactly ONCE at the start of the job
		reads = system.tag.readBlocking([base_tag + "TotalRows", base_tag + "CurrentTagIndex", bookmark_tag])
		success_count = reads[0].value if reads[0].value else 0
		start_idx = reads[1].value if reads[1].value else 0
		
		# Store the resume timestamp in a local Python variable (Tool 5 uses Date objects, not ms!)
		resume_time = reads[2].value

		total_tags = len(tag_map_list)
		if not end_time: end_time = system.date.now()
		if not start_time: start_time = system.date.parse("2000-01-01 00:00:00")
		
		# --- THROTTLE TRACKER ---
		last_udt_update = system.date.now()
		udt_update_interval_ms = 3000 # 3 seconds

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool=tool_name, message="Preparing {} tags".format(total_tags), total_rows=success_count, timed=True)

		try:
			for tag_index in range(start_idx, total_tags):
				tagMap = tag_map_list[tag_index]
				
				src_urn = tagMap.get('sourcePath')
				tgt_urn = tagMap.get('targetPath')

				if not src_urn or not tgt_urn: continue
				if self.is_v83: tgt_urn = self._build_83_path(self.tgt_prov, self.tgt_gw, self.tgt_tag_prov, tgt_urn)

				curr_start = start_time
				
				# --- SMART RESUME TIMESTAMP ---
				# Use the local variable instead of reading from the Gateway
				if resume_time and system.date.isBefore(curr_start, resume_time):
					curr_start = resume_time
					self.logger.info("Resuming {} from bookmark...".format(src_urn))

				while system.date.isBefore(curr_start, end_time):
					self._check_pause_and_cancel(tool_name)
					
					current_date_str = system.date.format(curr_start, "yyyy-MM-dd HH:mm")
					self._sendSessionMessage(
						messageType="MigrationUpdate", status="Running", step="Moving Data", tool=tool_name, 
						message="Tag {}/{} - Extracting {}...".format(tag_index + 1, total_tags, current_date_str), 
						total_rows=success_count, timed=True 
					)
					
					curr_end = system.date.addHours(curr_start, long(self.chunk_hrs))
					if system.date.isAfter(curr_end, end_time): curr_end = end_time

					try:
						if self.is_v83:
							ds = system.historian.queryRawPoints(paths=[src_urn], startTime=curr_start, endTime=curr_end, returnFormat="TALL", includeBounds=False)
						else:
							ds = system.tag.queryTagHistory(paths=[src_urn], startDate=curr_start, endDate=curr_end, returnSize=-1, noInterpolation=True, ignoreBadQuality=False)

						if ds.getRowCount() > 0:
							paths, values, qualities, timestamps = [], [], [], []

							for row in range(ds.getRowCount()):
								if self.is_v83:
									raw_val, raw_qual, raw_tstamp = ds.getValueAt(row, 1), ds.getValueAt(row, 2), ds.getValueAt(row, 3)
								else:
									raw_val = ds.getValueAt(row, 1)
									if raw_val is None: continue
									raw_qual, raw_tstamp = 192, ds.getValueAt(row, 0)
									
								if raw_tstamp is None: continue
									
								try:
									epoch_ms = long(raw_tstamp.getTime()) if hasattr(raw_tstamp, 'getTime') else long(raw_tstamp)
									clean_tstamp = system.date.fromMillis(epoch_ms)
								except: continue 

								paths.append(tgt_urn); values.append(raw_val); qualities.append(raw_qual); timestamps.append(clean_tstamp)

							if len(paths) > 0:
								max_retries = 5
								# APPLYING self.BATCH_SIZE HERE!
								for i in range(0, len(paths), self.BATCH_SIZE):
									b_paths, b_values = paths[i:i + self.BATCH_SIZE], values[i:i + self.BATCH_SIZE]
									b_quals, b_times = qualities[i:i + self.BATCH_SIZE], timestamps[i:i + self.BATCH_SIZE]
									
									for attempt in range(max_retries):
										try:
											if self.is_v83: system.historian.storeDataPoints(paths=b_paths, values=b_values, qualities=b_quals, timestamps=b_times) 
											else: system.tag.storeTagHistory(self.tgt_prov, self.tgt_tag_prov, b_paths, b_values, b_quals, b_times) 
											
											success_count += len(b_paths)
											break 
											
										except JavaException as je:
											err_str = str(je.getMessage())
											if "DataOverflowException" in err_str or "buffer full" in err_str.lower():
												time.sleep(2)
												if attempt == max_retries - 1: self.logger.error("Max retries reached.")
											else: break 
								
								# --- THROTTLED UDT UPDATE ---
								now = system.date.now()
								if system.date.millisBetween(last_udt_update, now) > udt_update_interval_ms:
									system.tag.writeAsync([bookmark_tag, base_tag + "TotalRows"], [curr_end, success_count])
									last_udt_update = now

					except Exception as e:
						if str(e) in ("PAUSED_BY_USER", "CANCELLED_BY_USER"): raise
						self.logger.error("Error migrating chunk for {}. Error: {}".format(src_urn, str(e)))

					curr_start = curr_end
				
				# ==========================================
				# CLEAR LOCAL VARIABLE
				# Wipe the local resume time so the next tag starts from the beginning!
				# ==========================================
				resume_time = None
				
				# Tag fully processed: Increment index and wipe bookmark for next tag
				system.tag.writeAsync([base_tag + "CurrentTagIndex", bookmark_tag], [tag_index + 1, None])
				last_udt_update = system.date.now() # Reset throttle timer

		except ValueError as ve:
			# --- PERFECT ACCURACY GUARANTEE (On Pause/Cancel) ---
			# Added locals() check to ensure 'curr_start' is defined before saving
			if 'curr_start' in locals():
				system.tag.writeBlocking([bookmark_tag, base_tag + "TotalRows"], [curr_start, success_count])
			raise ve

		if checkBenchMarkStatus():
		# --- AUDIT LOGGING ---
			try:
				config_val = system.tag.readBlocking([base_tag + "Config"])[0].value
				config_json = str(config_val) if config_val is not None else "{}"
				log_migration_metrics(tool_name, self.src_prov, "systemNativeRead", self.tgt_prov, "systemNativeWrite", self.messageStartTime, success_count, config_json)
			except Exception as e:
				self.logger.warn("Audit log skipped: {}".format(str(e)))
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool=tool_name, message="Native Migration Complete", total_rows=success_count, timed=False)
		return success_count


# =============================================================================
# TOOL 6: CORE HISTORIAN VIRTUAL MIGRATOR
# =============================================================================
class CoreHistorianVirtualMigrator(BaseMigrator):
	def __init__(self, session_id=None):
		# Pass session_id up to the BaseMigrator
		super(CoreHistorianVirtualMigrator, self).__init__(None, {}, {}, False, session_id=session_id)
		self.logger = system.util.getLogger("exchange.historyMigration.VirtualMigrator")

	def migrate(self, tag_map_list):
		import java.lang.Exception as JavaException 
		tool_name = "VirtualMigrator"
		base_tag = "[{}]Exchange/HistoryMigration/ToolControls/{}/".format(DEFAULTPROVIDER, tool_name)
		
		# --- METRIC RESTORE ---
		reads = system.tag.readBlocking([base_tag + "TotalRows", base_tag + "CurrentTagIndex"])
		success_count = reads[0].value if reads[0].value else 0
		start_idx = reads[1].value if reads[1].value else 0
		failed_count = 0
		total_tags = len(tag_map_list)

		# ==========================================
		# NEW: THROTTLE TRACKER
		# ==========================================
		last_udt_update = system.date.now()
		udt_update_interval_ms = 3000 # 3 seconds

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Starting Virtual Migration", tool=tool_name, message="Preparing {} tags...".format(total_tags), total_rows=success_count, timed=True)

		try:
			for tag_index in range(start_idx, total_tags):
				self._check_pause_and_cancel(tool_name)
				tagMap = tag_map_list[tag_index]
				
				old_path = tagMap.get('Source')
				new_path = tagMap.get('Target')

				if not old_path or not new_path or old_path == new_path: 
					# If skipping, just update index if the throttle allows
					if system.date.millisBetween(last_udt_update, system.date.now()) > udt_update_interval_ms:
						system.tag.writeAsync([base_tag + "CurrentTagIndex"], [tag_index + 1])
						last_udt_update = system.date.now()
					continue

				try:
					system.historian.updateRegisteredNodePath(old_path, new_path, True)
					success_count += 1
					
					# Frequent UI Updates (controlled by timed=True)
					if success_count % 50 == 0:
						self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Updating Metadata", tool=tool_name, message="Processed {}/{} paths...".format(tag_index+1, total_tags), total_rows=success_count, timed=True)

				except JavaException as je:
					failed_count += 1
					self.logger.error("Java Error updating path [{}] to [{}]. Error: {}".format(old_path, new_path, str(je.getMessage())))
				except Exception as e:
					failed_count += 1
					if str(e) in ("PAUSED_BY_USER", "CANCELLED_BY_USER"): raise
					self.logger.error("Failed to update path [{}] to [{}]. Error: {}".format(old_path, new_path, str(e)))

				# ==========================================
				# NEW: THROTTLED UDT UPDATE
				# ==========================================
				now = system.date.now()
				if system.date.millisBetween(last_udt_update, now) > udt_update_interval_ms:
					system.tag.writeAsync([base_tag + "CurrentTagIndex", base_tag + "TotalRows"], [tag_index + 1, success_count])
					last_udt_update = now

			# Ensure final success index is written when loop completes
			system.tag.writeAsync([base_tag + "CurrentTagIndex", base_tag + "TotalRows"], [total_tags, success_count])

		except ValueError as ve:
			# ==========================================
			# PERFECT ACCURACY GUARANTEE (On Pause/Cancel)
			# ==========================================
			system.tag.writeBlocking([base_tag + "CurrentTagIndex", base_tag + "TotalRows"], [tag_index, success_count])
			raise ve
		if checkBenchMarkStatus():
		# --- AUDIT LOGGING ---
			try:
				config_val = system.tag.readBlocking([base_tag + "Config"])[0].value
				config_json = str(config_val) if config_val is not None else "{}"
				log_migration_metrics(tool_name, "Ignition Metadata Read", "Internal", "Ignition Metadata Write", "Internal", self.messageStartTime, success_count, config_json)
			except Exception as e:
				self.logger.warn("Audit log skipped: {}".format(str(e)))
		
		self.logger.info("Virtual Migration Complete. Successfully updated {} paths. Failed: {}.".format(success_count, failed_count))
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool=tool_name, message="Successfully migrated {} paths. Failed: {}.".format(success_count, failed_count), total_rows=success_count, timed=False)

		return success_count

# =============================================================================
# HELPER FUNCTIONS
# =============================================================================
def parse_historian_paths(path_list):
	"""
	Parses raw historical tag paths to extract unique History Providers, Gateways, and Tag Providers.
	"""
	histprov_set = set()
	drv_set = set()
	prov_set = set()

	for path in path_list:
		if not path: continue
		path_str = str(path)

		if "histprov:" in path_str:
			try:
				hp = path_str.split("histprov:")[1].split(":/")[0]
				if hp: histprov_set.add(hp)
			except Exception: pass

		if "/drv:" in path_str:
			try:
				drv_chunk = path_str.split("/drv:")[1].split(":/")[0]
				parts = drv_chunk.split(":")
				if len(parts) > 0 and parts[0]: drv_set.add(parts[0]) 
				if len(parts) > 1 and parts[1]: prov_set.add(parts[1]) 
			except Exception: pass

		if "/sys:" in path_str:
			try:
				gw = path_str.split("/sys:")[1].split(":/")[0]
				if gw: drv_set.add(gw)
			except Exception: pass

		if "/prov:" in path_str:
			try:
				tp = path_str.split("/prov:")[1].split(":/")[0]
				if tp: prov_set.add(tp)
			except Exception: pass

	return {
		"histprov": [{"label": item, "value": item} for item in sorted(list(histprov_set))],
		"drv": [{"label": item, "value": item} for item in sorted(list(drv_set))],
		"prov": [{"label": item, "value": item} for item in sorted(list(prov_set))]
	}

def browse_historian(history_provider=None, gateway_name=None, tag_provider=None, folder_path=None):
	"""
	Dynamically crawls a Tag Historian database from the absolute root.
	Includes on-the-fly normalization for Ignition 8.3 legacy path handling.
	"""
	logger = system.util.getLogger("HistorianBrowser")
	version_prefix = float(str(system.util.getVersion())[:3])
	is_v83_or_newer = version_prefix>=8.3
	start_path = ""

	if history_provider:
		start_path += "histprov:{}:/".format(history_provider)
		if is_v83_or_newer:
			if gateway_name:
				start_path += "sys:{}:/".format(gateway_name)
				if tag_provider:
					start_path += "prov:{}:/".format(tag_provider)
					if folder_path:
						start_path += "tag:{}".format(folder_path)
		else:
			if gateway_name and tag_provider:
				start_path += "drv:{}:{}:/".format(gateway_name, tag_provider)
				if folder_path:
					start_path += "tag:{}".format(folder_path)

	found_paths = []
	
	def normalize_to_83(p_str):
		if "/drv:" in p_str:
			try:
				prefix, remainder = p_str.split("/drv:", 1)
				drv_part = remainder.split(":/", 1)[0]
				after_drv = remainder[len(drv_part):] 
				gw_prov = drv_part.split(":", 1)
				gw = gw_prov[0]
				tp = gw_prov[1] if len(gw_prov) > 1 else ""
				return "{}/sys:{}:/prov:{}{}".format(prefix, gw, tp, after_drv)
			except Exception: pass
		return p_str

	def is_valid_path(p_str):
		if history_provider and p_str.startswith("histprov:") and ":/" in p_str:
			hp = p_str.split("histprov:")[1].split(":/")[0]
			if hp and hp != history_provider: return False

		if is_v83_or_newer:
			if gateway_name and "/sys:" in p_str:
				gw = p_str.split("/sys:")[1].split(":/")[0]
				if gw and gw != gateway_name: return False
			if tag_provider and "/prov:" in p_str:
				tp = p_str.split("/prov:")[1].split(":/")[0]
				if tp and tp != tag_provider: return False
		else:
			if "/drv:" in p_str:
				drv_part = p_str.split("/drv:")[1].split(":/")[0]
				drv_split = drv_part.split(":")
				gw = drv_split[0] if len(drv_split) > 0 else None
				tp = drv_split[1] if len(drv_split) > 1 else None
				if gateway_name and gw and gw != gateway_name: return False
				if tag_provider and tp and tp != tag_provider: return False
		return True

	def crawl(current_path):
		try:
			if is_v83_or_newer:
				try: 
					if len(current_path.split(":"))<=2: results=[]
					else: results = system.historian.browse(current_path)
				except: results = system.tag.browseHistoricalTags(str(current_path))
			else:
				results = system.tag.browseHistoricalTags(str(current_path))

			items = results.getResults() if hasattr(results, 'getResults') else results

			for item in items:
				if hasattr(item, 'path'): path_val = item.path
				elif hasattr(item, 'getPath'): path_val = item.getPath()
				elif isinstance(item, dict): path_val = item.get('fullPath', item.get('path'))
				else: path_val = str(item)

				path_str = str(path_val)

				if is_v83_or_newer:
					path_str = normalize_to_83(path_str)
					path_val = path_str 

				has_children = False
				if hasattr(item, 'hasChildren'): has_children = item.hasChildren() if callable(item.hasChildren) else item.hasChildren
				elif isinstance(item, dict): has_children = item.get('hasChildren', False)

				if not is_valid_path(path_str): continue 

				if not has_children:
					if "/tag:" in path_str: found_paths.append(path_str)
				else: crawl(path_val) 

		except Exception as e:
			logger.error("Failed to browse path [{}]. Error: {}".format(current_path, str(e)))

	crawl(start_path)
	return found_paths

def delete_single_tag_by_id(tag_id, db_name, chunk_days=1):
	"""
	Safely deletes all historical data, annotations, and system entries 
	for a specific Tag ID by chunking the DELETE statements.
	"""
	project_name = system.util.getProjectName()
	logger = system.util.getLogger("exchange.historyMigration.DataWiper")
	nq_base = "Exchange/HistoryMigration/DataWiper/"
	total_deleted = 0
	chunk_ms = chunk_days * 86400000 

	try:
		logger.info("Starting safe chunked deletion for Tag ID: {} in database '{}'.".format(tag_id, db_name))

		# 1. Get the list of all partition tables
		partitions = system.db.runNamedQuery(project_name, nq_base + "GetPartitions", {"database": db_name})

		# ========================================================
		# 2. EXECUTE DELETION ACROSS PARTITIONS
		# ========================================================
		for row in range(partitions.getRowCount()):
			pname = partitions.getValueAt(row, "pname")

			try:
				# Find the absolute min/max time bounds for this specific Tag ID
				bounds = system.db.runNamedQuery(project_name, nq_base + "GetTagTimeBounds", {
					"database": db_name,
					"tableName": pname, 
					"tagId": tag_id
				})

				if bounds.getRowCount() == 0 or bounds.getValueAt(0, "min_t") is None:
					continue 

				min_t = bounds.getValueAt(0, "min_t")
				max_t = bounds.getValueAt(0, "max_t")
				curr_t = min_t
				spillover_max = max_t + 1 

				# TIME CHUNKING LOOP
				while curr_t < spillover_max:
					next_t = min(curr_t + chunk_ms, spillover_max)

					rows_affected = system.db.runNamedQuery(project_name, nq_base + "DeleteTagDataChunk", {
						"database": db_name,
						"tableName": pname,
						"tagId": tag_id,
						"startTime": curr_t,
						"endTime": next_t
					})
					
					total_deleted += rows_affected
					curr_t = next_t 

				logger.debug("Cleared partition {}. Running total: {} rows.".format(pname, total_deleted))

			except Exception as table_err:
				logger.debug("Skipped partition {}: {}".format(pname, str(table_err)))

		# ========================================================
		# 3. WIPE ANNOTATIONS & TE ENTRY
		# ========================================================
		try:
			system.db.runNamedQuery(project_name, nq_base + "DeleteAnnotations", {
				"database": db_name, "tagId": tag_id
			})
		except Exception as anno_err:
			logger.warn("Failed to clear annotations for Tag ID {}: {}".format(tag_id, str(anno_err)))

		try:
			system.db.runNamedQuery(project_name, nq_base + "DeleteTagEntity", {
				"database": db_name, "tagId": tag_id
			})
		except Exception as te_err:
			logger.warn("Failed to clear sqlth_te for Tag ID {}: {}".format(tag_id, str(te_err)))

		logger.info("Deletion successfully complete for Tag ID: {}! Total rows wiped: {}.".format(tag_id, total_deleted))
		return total_deleted

	except Exception as e:
		logger.error("Failed during deletion sequence for Tag ID: {}. Error: {}".format(tag_id, str(e)))
		return total_deleted