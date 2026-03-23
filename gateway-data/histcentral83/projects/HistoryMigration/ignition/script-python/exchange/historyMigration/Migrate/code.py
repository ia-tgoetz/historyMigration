"""
module: exchange.historyMigration.Migrate
Description: Enterprise Historian Migration Suite (v5.0 - Final)
		- Full Support: Internal SQL, Cross-DB SQL, CSV, SQL-to-Historian, and Native-to-Anywhere.
		- Integrated Annotation migration for both SQL and Core Historian sources.
		- UI-adjustable chunking for Native migrations to protect Gateway RAM.
		- Oracle guardrails, TimescaleDB auto-optimizations, OS file-lock safety, and Time-based routing.
		- Fully consolidated BaseMigrator architecture.
"""
import os
import csv
import system
import java.lang.Exception as JavaException

# =============================================================================
# BASE CLASS (Shared Utilities & Guardrails)
# =============================================================================
class BaseMigrator(object):
	def __init__(self, dbName, sourceMap, targetMap, retire_source_tags=False):
		self.db = dbName
		self.srcMap = sourceMap
		self.tgtMap = targetMap
		self.retire_source_tags = retire_source_tags
		self.logger = system.util.getLogger("exchange.history.Migration")

		self.messageUpdateTimeMs = 1000
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self.project = system.util.getProjectName()

		# Cache context (Safely check if db is provided)
		if self.db:
			self.dialect = self._get_db_dialect(self.db)
			self.partitions = self._fetch_partition_list(self.db)
			self.existing_tables = [p['pname'] for p in self.partitions]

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
		"""
		Safely swaps the physical ID in the table name while perfectly preserving 
		the source's Daily, Weekly, or Monthly suffix configuration.
		"""
		src_marker = "_{}_".format(self.srcMap['physicalid'])
		tgt_marker = "_{}_".format(self.tgtMap['physicalid'])
		
		# Example: "sqlt_data_1_2025_10_27" (Daily) becomes "sqlt_data_2_2025_10_27"
		if src_marker in source_name:
			# Safely swap ONLY the first instance of the ID marker
			return source_name.replace(src_marker, tgt_marker, 1)
			
		# BULLETPROOF FALLBACK: 
		# If the old table has a completely custom, non-standard name that lacks the ID,
		# we safely prepend the target ID to guarantee a unique, valid table name.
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

			# Boundary trap fix: Oldest created date wins
			try:
				orig_ds = self._run_query("Exchange/HistoryMigration/Migration/GetCreatedDate", {"tagId": tagMap['oldId'], "database": self.db})
				new_ds = self._run_query("Exchange/HistoryMigration/Migration/GetCreatedDate", {"tagId": tagMap['newId'], "database": target_db})
				if orig_ds.getRowCount() > 0 and new_ds.getRowCount() > 0:
					orig_created = orig_ds.getValueAt(0, "created")
					new_created = new_ds.getValueAt(0, "created")
					if orig_created is not None and (new_created is None or orig_created < new_created):
						self._run_query("Exchange/HistoryMigration/Migration/UpdateCreatedDate", {"createdDate": orig_created, "tagId": tagMap['newId'], "database": target_db})
			except: pass

			# --- CRITICAL FIX: RETIREMENT LOGIC ---
			# Conditionally retire tags in the SOURCE database
			if self.retire_source_tags:
				try:
					timestamp = system.date.toMillis(system.date.now())
					self._run_query("Exchange/HistoryMigration/Migration/RetireSourceTag", {
						"oldTagId": tagMap['oldId'], 
						"timestamp": timestamp, 
						"database": self.db  # Must be self.db, NOT target_db!
					})
				except Exception as e:
					self.logger.error("Failed to retire source tag ID {}. Error: {}".format(tagMap['oldId'], str(e)))

	def _sendSessionMessage(self, messageType, step="N/A", status="N/A", message="Running Update", total_rows="N/A", tool="Migrate", timed=True):
		nowTime = system.date.now()
		if system.date.isAfter(nowTime, system.date.addMillis(self.messageUpdateSent, self.messageUpdateTimeMs)) or timed == False:
			system.perspective.sendMessage(messageType=messageType, payload={"tool": tool, "message": message, "status": status, "step": step, "totalRows": total_rows, "elapseTime": system.date.millisBetween(self.messageStartTime, nowTime)}, scope="session")
			self.messageUpdateSent = nowTime

	def prepare_timescale_target(self, target_db):
		try:
			self.logger.info("TIMESCALEDB CHECK: Probing database for TimescaleDB extensions...")
			ext_check = self._run_query("Exchange/HistoryMigration/TimescalePrep/CheckTimescaleExtension", {"database": target_db})

			if hasattr(ext_check, 'getRowCount'): 
				if ext_check.getRowCount() == 0 or int(ext_check.getValueAt(0, 0)) == 0:
					self.logger.info("TIMESCALEDB CHECK: Standard PostgreSQL detected. Skipping Hypertable optimizations.")
					return
			else:
				try:
					if int(ext_check) == 0:
						self.logger.info("TIMESCALEDB CHECK: Standard PostgreSQL detected. Skipping Hypertable optimizations.")
						return
				except (ValueError, TypeError):
					self.logger.warn("TIMESCALEDB CHECK: Probe returned garbage data. Assuming standard Postgres.")
					return

			self.logger.info("TIMESCALEDB CHECK: Extension found! Fetching active partition...")
			active_table = self._run_query("Exchange/HistoryMigration/TimescalePrep/GetActivePartition", {"database": target_db})

			if not active_table: 
				self.logger.warn("TIMESCALEDB CHECK: No active partition found to convert.")
				return

			self.logger.info("TIMESCALEDB CHECK: Active partition is {}. Updating bounds and creating Hypertable...".format(active_table))
			self._run_query("Exchange/HistoryMigration/TimescalePrep/UpdatePartitionBounds", {"tableName": active_table, "database": target_db})
			self._run_query("Exchange/HistoryMigration/TimescalePrep/CreateHypertable", {"tableName": active_table, "database": target_db})

			if hasattr(self, 'tgt_partitions') and target_db == getattr(self, 'tgt_db', None):
				self.tgt_partitions = self._fetch_partition_list(target_db)

			self.logger.info("TIMESCALEDB CHECK: Preparation complete.")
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

	# --- CONSOLIDATED UTILITY FUNCTIONS ---

	def _build_83_path(self, history_provider, gateway_name, tag_provider, raw_tag_path):
		"""Constructs a fully qualified Ignition 8.3 target URN."""
		hp = str(history_provider).strip('/')
		gw = str(gateway_name).strip('/')
		tp = str(tag_provider).strip('/')
		tag = str(raw_tag_path).strip('/')

		if "/tag:" in tag:
			tag = tag.split("/tag:")[1]

		return "histprov:{}:/sys:{}:/prov:{}:/tag:{}".format(hp, gw, tp, tag)

	def _detect_single_table(self, partition_list, target_drvid):
		"""Checks if a database is using a single-table (no partitioning) strategy."""
		INFINITE_THRESHOLD = 4102444800000 
		for p in partition_list:
			if p.get('drvid') == target_drvid:
				# Detect Timescale if end_time is massive OR if start_time was stretched to Epoch (0)
				if p.get('end', 0) >= INFINITE_THRESHOLD or p.get('start', -1) == 0:
					return True, p['pname']
		return False, None

	def _get_target_table_by_time(self, timestamp_ms, target_drvid, target_partitions):
		"""Returns the specific partition table that covers the given timestamp."""
		for p in target_partitions:
			if p.get('drvid') == target_drvid:
				if p.get('start', 0) <= timestamp_ms < p.get('end', 0):
					return p['pname']
		return None

	def _batch_insert(self, target_db, target_dialect, table, dataset, new_id, batch_size):
		"""Universal JDBC transaction chunker for moving raw SQL datasets."""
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
		
		# Scope the transaction strictly to this batch!
		txId = system.db.beginTransaction(target_db)
		try: 
			system.db.runPrepUpdate(query, flat_args, target_db, tx=txId)
			system.db.commitTransaction(txId)
		except JavaException as e: 
			system.db.rollbackTransaction(txId)
			self.logger.warn("Batch rejected on table {} (Likely duplicate PK). Falling back to row-by-row...".format(table))
			self._fallback_single_insert(target_db, target_dialect, table, data)
		except Exception as e:
			system.db.rollbackTransaction(txId)
			self.logger.error("DATABASE INSERT FAILED on table %s. Error: %s" % (table, str(e)))
		finally:
			system.db.closeTransaction(txId)

	def _fallback_single_insert(self, target_db, target_dialect, table, data):
		"""
		Slower, but guarantees good data is saved when a batch hits a duplicate constraint.
		Runs on autocommit (no txId) so PostgreSQL doesn't lock up on failures.
		"""
		base_query = "INSERT INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES (?, ?, ?, ?, ?, ?, ?)" % table
		
		if target_dialect == "mysql": 
			base_query = "INSERT IGNORE INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES (?, ?, ?, ?, ?, ?, ?)" % table
		elif target_dialect == "postgresql": 
			base_query = base_query + " ON CONFLICT (tagid, t_stamp) DO NOTHING"
			
		success_count = 0
		for row in data:
			try:
				# Running without a txId automatically commits per row
				system.db.runPrepUpdate(base_query, row, target_db)
				success_count += 1
			except JavaException: 
				# CRITICAL FIX: Explicitly catch the Java-based SQL crash and ignore it
				pass 
			except Exception:
				# Catch any normal Python errors just in case
				pass 
				
		self.logger.info("Row-by-row fallback complete. Salvaged {} out of {} rows.".format(success_count, len(data)))


# =============================================================================
# TOOL 1: INTERNAL MIGRATOR (Same Database Transfer)
# =============================================================================
class InternalMigrator(BaseMigrator):
	def migrate(self, tag_map_list):
		if self.dialect == "oracle":
			msg = "Oracle databases are strictly unsupported for this tool. Aborting migration."
			self.logger.error(msg)
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Aborted", tool="Internal Migrator", message=msg, total_rows=0, timed=False)
			return 0

		total_rows = 0
		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="Internal Migrator", message="InternalMigrator" , total_rows=total_rows, timed=True)

		for part in source_parts:
			target_table = self._resolve_existing_partition(part["start"], part["end"], self.tgtMap['physicalid'], self.partitions)

			if not target_table:
				target_table = self._calculate_target_name(part["pname"])
				if not target_table: continue

				if target_table not in self.existing_tables:
					mirror_path = "Exchange/HistoryMigration/Migration/Mirror/Mirror_%s" % self.dialect
					self._run_query(mirror_path, {"targetTable": target_table, "sourceTable": part["pname"], "database": self.db})
					self._register_partition(target_table, part["start"], part["end"])
					self.partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})

			txId = system.db.beginTransaction(self.db)
			try:
				for tagMap in tag_map_list:
					rows = self._run_query("Exchange/HistoryMigration/Migration/ConsolidateTagData", 
						{"targetTable": target_table, "sourceTable": part["pname"], "newTagId": tagMap['newId'], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)
					self._run_query("Exchange/HistoryMigration/Migration/MoveAnnotations", 
						{"newTagId": tagMap['newId'], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)

					if rows > 0:
						total_rows += rows
						self._run_query("Exchange/HistoryMigration/Migration/DeleteSourceData", 
							 {"sourceTable": part["pname"], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)

				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data",  tool="Internal Migrator", message="InternalMigrator", total_rows=total_rows, timed=True)
				system.db.commitTransaction(txId)
			except Exception as e:
				system.db.rollbackTransaction(txId)
				self.logger.error("Error migrating partition %s" % part["pname"], e)
			finally:
				system.db.closeTransaction(txId)

		self._update_metadata(tag_map_list)
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete",  tool="Internal Migrator", message="InternalMigrator", total_rows=total_rows, timed=False)
		return total_rows


# =============================================================================
# TOOL 2: CROSS-DB MIGRATOR (SQL to SQL Transfer)
# =============================================================================
class CrossDBMigrator(BaseMigrator):
	def __init__(self, source_db, target_db, sourceMap, targetMap, retire_source_tags=False):
		super(CrossDBMigrator, self).__init__(source_db, sourceMap, targetMap, retire_source_tags)
		self.logger = system.util.getLogger("exchange.historyMigration.SqlToSql")
		self.tgt_db = target_db
		self.tgt_dialect = self._get_db_dialect(self.tgt_db)
		self.tgt_partitions = self._fetch_partition_list(self.tgt_db)
		self.tgt_existing_tables = [p['pname'] for p in self.tgt_partitions]

		# --- SOURCE & TARGET SIZE DETECTION ---
		self.src_single_table, self.src_master_table = self._detect_single_table(self.partitions, self.srcMap['physicalid'])
		self.single_table_mode, self.master_target_table = self._detect_single_table(self.tgt_partitions, self.tgtMap['physicalid'])

	def migrate(self, tag_map_list):
		if self.dialect == "oracle" or self.tgt_dialect == "oracle":
			msg = "Oracle databases are strictly unsupported for this tool. Aborting migration."
			self.logger.error(msg)
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Aborted", tool="Cross DB Migrator", message=msg, total_rows=0, timed=False)
			return 0

		# --- PARTITION SIZE MISMATCH GUARDRAIL ---
		if self.src_single_table and not self.single_table_mode:
			msg = "Migration Aborted: The Source is a single-table database (infinite partition), but the Target requires standard partitions. Reverse-partitioning is unsupported."
			self.logger.error(msg)
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Aborted", tool="Cross DB Migrator", message=msg, total_rows=0, timed=False)
			return 0

		# --- AUTO-STRETCH BOUNDS (Run Once if Single Table Mode) ---
		if self.single_table_mode:
			try:
				query = "UPDATE sqlth_partitions SET start_time = 0 WHERE pname = ?"
				system.db.runPrepUpdate(query, [self.master_target_table], self.tgt_db)
				self.logger.info("Successfully stretched start_time to Epoch for {}.".format(self.master_target_table))
			except Exception as e:
				self.logger.error("Failed to stretch start bounds for {}. Error: {}".format(self.master_target_table, str(e)))

		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		total_rows = 0
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated",  tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=True)

		BATCH_SIZE = 250 if self.tgt_dialect == 'mssql' else 1000
		CHUNK_SIZE = 86400000 
		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]

		for part in source_parts:
			self.logger.info("Extracting source data from {}...".format(part["pname"]))

			for tagMap in tag_map_list:
				curr, end = part["start"], part["end"]
				
				while curr < end:
					next_chunk = min(curr + CHUNK_SIZE, end)
					target_table = None 

					# =========================================================
					# THE TIME-BASED DYNAMIC ROUTER
					# =========================================================
					if self.single_table_mode:
						target_table = self.master_target_table
					else:
						target_table = self._get_target_table_by_time(curr, self.tgtMap['physicalid'], self.tgt_partitions)
						
						if not target_table:
							# Safely generates the target name based on the old naming convention
							target_table = self._calculate_target_name(part["pname"])
							
							if target_table and target_table not in self.tgt_existing_tables:
								self.logger.info("No table found for time {}. Creating new schema: {}".format(curr, target_table))
								create_path = "Exchange/HistoryMigration/CrossDB/CreateSchema_%s" % self.tgt_dialect
								self._run_query(create_path, {"tableName": target_table, "database": self.tgt_db})
								self._register_partition(target_table, part["start"], part["end"], db_override=self.tgt_db)
								self.tgt_existing_tables.append(target_table)
								self.tgt_partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})

								# --- THE MID-FLIGHT SWITCH ---
								if self.tgt_dialect == 'postgresql':
									self.prepare_timescale_target(self.tgt_db)
									
									# Instantly re-evaluate the target database registry!
									self.single_table_mode, self.master_target_table = self._detect_single_table(self.tgt_partitions, self.tgtMap['physicalid'])
									
									if self.single_table_mode:
										self.logger.info("TimescaleDB dynamic transition successful! Routing remaining data to master table: {}".format(self.master_target_table))
										target_table = self.master_target_table
								# -----------------------------

					if not target_table: 
						self.logger.warn("Could not resolve or create a target table for time {}. Skipping chunk.".format(curr))
						curr = next_chunk
						continue
					# =========================================================

					# Data Extraction
					data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", 
						{"tableName": part["pname"], "tagId": tagMap['oldId'], "startTime": curr, "endTime": next_chunk, "database": self.db})

					# Data Insertion (Now using Consolidated Method in BaseMigrator)
					if data.getRowCount() > 0:
						self._batch_insert(self.tgt_db, self.tgt_dialect, target_table, data, tagMap['newId'], BATCH_SIZE)
						total_rows += data.getRowCount()

					curr = next_chunk

				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=True)		

		self._migrate_annotations(tag_map_list)
		self._update_metadata(tag_map_list, db_override=self.tgt_db)
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete",  tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=False)		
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
	def __init__(self, source_filepath, history_provider, tag_provider, tag_path, gateway_name, selected_tz_value="+0000", delete_source_file=False, batchSize=1000, rows_per_file=50000):
		super(CsvMigrator, self).__init__(None, {}, {}, False)

		self.logger = system.util.getLogger("exchange.historyMigration.CSV")
		self.messageUpdateTimeMs = 1000
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self.project = system.util.getProjectName()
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
		self.rows_per_file=rows_per_file
	def migrate(self):
		try:
			self.logger.info("Starting CSV Migration for file: {}".format(self.source_filepath))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="CSV Migrator", message="Starting CSV parsing...", total_rows=0, timed=True)
			self.rows_per_file=50000
			chunk_files, temp_dir = self._split_csv(self.source_filepath, "csv_chunk", self.rows_per_file)

			if not chunk_files:
				self.logger.warn("No data found to migrate in CSV.")
				self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="CSV Migrator", message="File empty or invalid.", total_rows=0, timed=False)
				return 0

			total_written = 0

			for i, chunk_path in enumerate(chunk_files):
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="CSV Migrator", message="Processing chunk {}/{} at 50000 lines per chunk".format(i+1, len(chunk_files)), total_rows=total_written, timed=True)
				data = self._convert_chunk_file(chunk_path)

				if data and len(data) > 0:
					written = self._batchWrites(data, batchSize=self.batchSize)
					total_written += written

			if self.delete_source_file:
				import shutil
				try:
					shutil.rmtree(temp_dir) 
					import os
					os.remove(self.source_filepath) 
					self.logger.info("Cleaned up source CSV files.")
				except Exception as e:
					self.logger.warn("Failed to delete source files during cleanup: {}".format(str(e)))

			self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="CSV Migrator", message="Successfully migrated CSV!", total_rows=total_written, timed=False)		
			self._sendSessionMessage(
				messageType="CSVMigrationComplete", 
				status="DONE", 
				step="DONE", 
				tool="DONE", 
				message="DONE", 
				total_rows=chunk_files,
				timed=False
			)
			return total_written

		except Exception as e:
			self.logger.error("CSV Migration crashed. Error: {}".format(str(e)))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Error", tool="CSV Migrator", message="Crashed: " + str(e), total_rows=0, timed=False)
			return 0

	def _batchWrites(self, data, batchSize=1000):
		if self.is_v83_or_newer: formatted_path = self._build_83_path(self.history_provider, self.gateway_name, self.tag_provider, self.tag_path)
		else: formatted_path = self.tag_path

		count = len(data)
		total_written = 0

		for i in range(0, count, batchSize):
			start = i
			end = min(i + batchSize, count)
			values, paths, timestamps, qualities = [], [], [], []
			for j in range(start, end):
				values.append(data[j]["value"] * 1.0)
				timestamps.append(data[j]["timestamp"])
				qualities.append(192) 
				paths.append(formatted_path)

			if self.is_v83_or_newer: system.historian.storeDataPoints(paths, values, timestamps, qualities)
			else: system.tag.storeTagHistory(self.history_provider, self.tag_provider, paths, values, qualities, timestamps)
			total_written += (end - start)
		return total_written

	def _split_csv(self, source_filepath, result_file_prefix, rows_per_file):
		import os
		import csv
		source_dir = os.path.dirname(source_filepath)
		dest_folder = os.path.join(source_dir, "temp_csv_chunks")
		created_chunk_files = [] 

		if not os.path.exists(dest_folder): os.makedirs(dest_folder)

		with open(source_filepath, 'rb') as source_file:
			reader = csv.reader(source_file)
			try: header = next(reader) 
			except StopIteration: return [], dest_folder 

			file_number = 1
			row_counter = 0
			current_output_file = None
			current_writer = None

			try:
				for row in reader:
					if row_counter == 0 or row_counter >= rows_per_file:
						if current_output_file: current_output_file.close()
						filenameCSV="{}_{}.csv".format(result_file_prefix, file_number)
						output_filepath = os.path.join(dest_folder, filenameCSV)
						created_chunk_files.append(output_filepath)

						current_output_file = open(output_filepath, 'wb')
						current_writer = csv.writer(current_output_file)
						current_writer.writerow(header)
						
						self._sendSessionMessage(
							messageType="MigrationUpdate", 
							status="Running", 
							step="Splitting CSV", 
							tool="CSV Migrator", 
							message="Created chunk: " + filenameCSV, 
							total_rows=0,
							timed=True
						)
						row_counter = 0
						file_number += 1
					current_writer.writerow(row)
					row_counter += 1
			finally:
				if current_output_file and not current_output_file.closed:
					current_output_file.close()

		return created_chunk_files, dest_folder

	def _convert_chunk_file(self, chunk_filepath):
		import csv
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
	def __init__(self, source_db, history_provider, tag_provider, gateway_name, sourceMap, targetMap, delete_source_data=False, retire_source_tags=False, BATCH_SIZE=10000, CHUNK_SIZE=604800000):
		super(SqlToHistorianMigrator, self).__init__(source_db, sourceMap, targetMap, retire_source_tags)
		self.history_provider = history_provider
		self.tag_provider = tag_provider
		self.gateway_name = gateway_name
		self.delete_source_data = delete_source_data
		self.is_v83_or_newer = str(system.util.getVersion())[:3] in ("8.3", "8.4")
		
		# Safely cast UI inputs to integers to prevent range() crashes
		try:
			self.BATCH_SIZE = int(BATCH_SIZE)
		except (ValueError, TypeError):
			self.BATCH_SIZE = 10000
			
		try:
			self.CHUNK_SIZE = int(CHUNK_SIZE)
		except (ValueError, TypeError):
			self.CHUNK_SIZE = 604800000 

	def migrate(self, tag_map_list):
		self.messageStartTime = system.date.now()
		total_rows = 0
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="SQL to Native", message="Starting SQL Extraction...", timed=True)

		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]

		for part in source_parts:
			for tagMap in tag_map_list:
				tag_path = tagMap.get('targetPath') or self._fetch_tag_path(tagMap.get('oldId'))
				if not tag_path: continue

				curr, end = part["start"], part["end"]
				while curr < end:
					next_chunk = min(curr + self.CHUNK_SIZE, end)
					data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", 
						{"tableName": part["pname"], "tagId": tagMap['oldId'], "startTime": curr, "endTime": next_chunk, "database": self.db})

					if data.getRowCount() > 0:
						total_rows += self._batch_write_to_historian(data, tag_path, self.BATCH_SIZE)
						if self.delete_source_data:
							try: self._run_query("Exchange/HistoryMigration/Migration/DeleteSourceData", {"sourceTable": part["pname"], "oldTagId": tagMap['oldId'], "database": self.db})
							except: pass
					curr = next_chunk

			self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Extracting Data", tool="SQL to Native", message="Routing through Gateway Engine", total_rows=total_rows, timed=True)		

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Migrating Annotations", tool="SQL to Native", message="Transferring Chart Notes...")
		self._migrate_annotations_to_historian(tag_map_list, self.history_provider, self.tag_provider, self.gateway_name, self.is_v83_or_newer)

		if self.retire_source_tags:
			for tagMap in tag_map_list:
				try:
					self._run_query("Exchange/HistoryMigration/Migration/RetireSourceTag", {"oldTagId": tagMap['oldId'], "timestamp": system.date.toMillis(system.date.now()), "database": self.db})
				except: pass

		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="SQL to Native", message="Migration Complete", total_rows=total_rows, timed=False)		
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
				
				# 1. Skip corrupted rows
				if raw_tstamp is None: 
					continue 
				
				# 2. Bulletproof Date Normalizer
				try:
					if hasattr(raw_tstamp, 'getTime'):
						epoch_ms = long(raw_tstamp.getTime())
					else:
						epoch_ms = long(raw_tstamp)
						
					clean_tstamp = system.date.fromMillis(epoch_ms)
				except Exception:
					continue 

				float_val = dataset.getValueAt(j, "floatvalue")
				int_val = dataset.getValueAt(j, "intvalue")
				str_val = dataset.getValueAt(j, "stringvalue")
				
				actual_value = float_val if float_val is not None else int_val if int_val is not None else str_val
				quality = dataset.getValueAt(j, "dataintegrity") or 192

				values.append(actual_value)
				timestamps.append(clean_tstamp) 
				qualities.append(quality)
				paths.append(formatted_path)

			if len(paths) == 0:
				continue

			# S&F Buffer Retry Loop
			for attempt in range(max_retries):
				try:
					if self.is_v83_or_newer: 
						# THE BULLETPROOF KWARGS FIX!
						system.historian.storeDataPoints(paths=paths, values=values, qualities=qualities, timestamps=timestamps)
					else: 
						# Legacy API must remain positional
						system.tag.storeTagHistory(self.history_provider, self.tag_provider, paths, values, qualities, timestamps)
					
					total_written += len(paths)
					break 

				except JavaException as je:
					err_str = str(je.getMessage())
					if "DataOverflowException" in err_str or "buffer full" in err_str.lower():
						self.logger.warn("S&F Buffer full. Pausing 2 seconds to let engine flush...")
						self._sendSessionMessage(
							messageType="MigrationUpdate", 
							status="Pause", 
							step="Buffer Pause", 
							tool="SQL to Native", 
							message="S&F Buffer full. Pausing 2 seconds to let engine flush...", 
							total_rows=total_written, # Fixed the variable reference here!
							timed=False 
						)
						time.sleep(2)
						if attempt == max_retries - 1:
							self.logger.error("Max retries reached. Dropping batch.")
					else:
						self.logger.error("Java Error storing history: {}".format(err_str))
						break 
				except Exception as e:
					self.logger.error("Error storing batch to Historian: {}".format(str(e)))
					break 

		return total_written


# =============================================================================
# TOOL 5: NATIVE-TO-ANYWHERE MIGRATOR (Core Historian to Anything)
# =============================================================================
class NativeToAnywhereMigrator(BaseMigrator):
	def __init__(self, source_history_provider, target_history_provider, target_tag_provider, gateway_name, delete_source_data=False, chunk_ms=14400000):
		super(NativeToAnywhereMigrator, self).__init__(None, {}, {}, False)

		self.logger = system.util.getLogger("exchange.historyMigration.NativeMigrator")

		self.src_prov = source_history_provider
		self.tgt_prov = target_history_provider
		self.tgt_tag_prov = target_tag_provider
		self.tgt_gw = gateway_name
		self.delete_source = delete_source_data
		self.chunk_ms = chunk_ms

		version_prefix = str(system.util.getVersion())[:3]
		self.is_v83 = version_prefix in ("8.3", "8.4")

	def migrate(self, tag_map_list, start_time=None, end_time=None):
		import time 
		import java.lang.Exception as JavaException 
		from java.util import Date # Added for strict type checking
		
		success_count = 0
		total_tags = len(tag_map_list)

		if not end_time:
			end_time = system.date.now()
		if not start_time:
			start_time = system.date.parse("2000-01-01 00:00:00")
			self.logger.info("No start date provided. Defaulting to ALL history since Jan 1, 2000.")

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="Native Migrator", message="Preparing {} tags".format(total_tags), total_rows=success_count, timed=True)

		for tag_index, tagMap in enumerate(tag_map_list):
			src_urn = tagMap.get('sourcePath')
			tgt_urn = tagMap.get('targetPath')

			if not src_urn or not tgt_urn:
				self.logger.warn("Skipping invalid map entry: {}".format(tagMap))
				continue

			if self.is_v83:
				tgt_urn = self._build_83_path(self.tgt_prov, self.tgt_gw, self.tgt_tag_prov, tgt_urn)

			curr_start = start_time
			while system.date.isBefore(curr_start, end_time):
				
				# =========================================================
				# THE FREQUENT UI UPDATE
				# =========================================================
				current_date_str = system.date.format(curr_start, "yyyy-MM-dd")
				self._sendSessionMessage(
					messageType="MigrationUpdate", 
					status="Running", 
					step="Moving Data", 
					tool="Native Migrator", 
					message="Tag {}/{} - Extracting {}...".format(tag_index + 1, total_tags, current_date_str), 
					total_rows=success_count, 
					timed=True 
				)
				
				curr_end = system.date.addMillis(curr_start, self.chunk_ms)
				if system.date.isAfter(curr_end, end_time):
					curr_end = end_time

				try:
					# 1. Extract the chunk
					if self.is_v83:
						ds = system.historian.queryRawPoints(
							paths=[src_urn], startTime=curr_start, endTime=curr_end, 
							returnFormat="TALL", includeBounds=False
						)
					else:
						ds = system.tag.queryTagHistory(
							paths=[src_urn], startDate=curr_start, endDate=curr_end, 
							returnSize=-1, noInterpolation=True, ignoreBadQuality=False
						)

					# 2. Format the data with STRICT Date checking
					if ds.getRowCount() > 0:
						paths, values, qualities, timestamps = [], [], [], []

						for row in range(ds.getRowCount()):
							if self.is_v83:
								raw_val = ds.getValueAt(row, 1)
								raw_qual = ds.getValueAt(row, 2)
								raw_tstamp = ds.getValueAt(row, 3)
							else:
								raw_val = ds.getValueAt(row, 1)
								if raw_val is None:
									continue
								raw_qual = 192
								raw_tstamp = ds.getValueAt(row, 0)
								
							if raw_tstamp is None:
								continue
								
							# --- BULLETPROOF DATE NORMALIZER ---
							try:
								if hasattr(raw_tstamp, 'getTime'):
									epoch_ms = long(raw_tstamp.getTime())
								else:
									epoch_ms = long(raw_tstamp)
									
								clean_tstamp = system.date.fromMillis(epoch_ms)
							except Exception:
								continue # Skip unparseable dates
							# -----------------------------------

							paths.append(tgt_urn)
							values.append(raw_val)
							qualities.append(raw_qual)
							timestamps.append(clean_tstamp)

						# 3. PUSH DATA WITH S&F BATCHING AND RETRY
						if len(paths) > 0:
							BATCH_SIZE = 2500 
							max_retries = 5
							
							for i in range(0, len(paths), BATCH_SIZE):
								b_paths = paths[i:i + BATCH_SIZE]
								b_values = values[i:i + BATCH_SIZE]
								b_quals = qualities[i:i + BATCH_SIZE]
								b_times = timestamps[i:i + BATCH_SIZE]
								
								# Retry loop
								for attempt in range(max_retries):
									try:
										if self.is_v83:
											# THE KWARGS FIX! Prevents positional argument crashes
											system.historian.storeDataPoints(paths=b_paths, values=b_values, qualities=b_quals, timestamps=b_times) 
										else:
											system.tag.storeTagHistory(self.tgt_prov, self.tgt_tag_prov, b_paths, b_values, b_quals, b_times) 
										
										success_count += len(b_paths)
										break 
										
									except JavaException as je:
										err_str = str(je.getMessage())
										if "DataOverflowException" in err_str or "buffer full" in err_str.lower():
											self._sendSessionMessage(messageType="MigrationUpdate", status="Pause", step="Buffer Pause", tool="Native Migrator", message="S&F Buffer full. Pausing 2 seconds to let engine flush (Attempt {}/{})...".format(attempt + 1, max_retries), total_rows=success_count, timed=False)
											self.logger.warn("S&F Buffer full. Pausing 2 seconds to let engine flush (Attempt {}/{})...".format(attempt + 1, max_retries))
											self._sendSessionMessage(
												messageType="MigrationUpdate", 
												status="Running", 
												step="Moving Data", 
												tool="Native Migrator", 
												message="S&F Buffer full. Pausing 2 seconds to let engine flush (Attempt {}/{})...".format(attempt + 1, max_retries), 
												total_rows=success_count, 
												timed=False 
											)
											time.sleep(2)
											if attempt == max_retries - 1:
												self.logger.error("Max retries reached. Dropping batch due to S&F bottleneck.")
										else:
											self.logger.error("Java Error storing history: {}".format(err_str))
											break 
											
				except Exception as e:
					self.logger.error("Error migrating chunk for {}. Error: {}".format(src_urn, str(e)))

				curr_start = curr_end

		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="Native Migrator", message="Native Migration Complete", total_rows=success_count, timed=False)

		return success_count
# =============================================================================
# TOOL 6: CORE HISTORIAN VIRTUAL MIGRATOR
# =============================================================================
class CoreHistorianVirtualMigrator(BaseMigrator):
	def __init__(self):
		# We don't need any database or provider args anymore!
		super(CoreHistorianVirtualMigrator, self).__init__(None, {}, {}, False)
		self.logger = system.util.getLogger("exchange.historyMigration.VirtualMigrator")

	def migrate(self, tag_map_list):
		import java.lang.Exception as JavaException # Catch Java API errors cleanly
		
		success_count = 0
		failed_count = 0
		total_tags = len(tag_map_list)

		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Starting Virtual Migration", tool="Virtual Migrator", message="Preparing {} tags...".format(total_tags), total_rows=0, timed=True)

		for tagMap in tag_map_list:
			# Grab the pre-formatted paths directly from your dictionary
			old_path = tagMap.get('Source')
			new_path = tagMap.get('Target')

			if not old_path or not new_path:
				self.logger.warn("Skipping invalid map entry: {}".format(tagMap))
				continue

			if old_path == new_path:
				continue

			try:
				# Hand the absolute paths directly to the Ignition API
				system.historian.updateRegisteredNodePath(old_path, new_path, True)
				success_count += 1

				# Frequent UI Update
				if success_count % 50 == 0:
					self._sendSessionMessage(
						messageType="MigrationUpdate", 
						status="Running", 
						step="Updating Metadata", 
						tool="Virtual Migrator", 
						message="Processed {}/{} paths...".format(success_count, total_tags), 
						total_rows=success_count, 
						timed=True
					)

			except JavaException as je:
				failed_count += 1
				self.logger.error("Java Error updating path [{}] to [{}]. Error: {}".format(old_path, new_path, str(je.getMessage())))
			except Exception as e:
				failed_count += 1
				self.logger.error("Failed to update path [{}] to [{}]. Error: {}".format(old_path, new_path, str(e)))

		self.logger.info("Virtual Migration Complete. Successfully updated {} paths. Failed: {}.".format(success_count, failed_count))

		self._sendSessionMessage(
			messageType="MigrationUpdate", 
			status="Complete", 
			step="Complete", 
			tool="Virtual Migrator", 
			message="Successfully migrated {} paths. Failed: {}.".format(success_count, failed_count), 
			total_rows=success_count, 
			timed=False
		)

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
	logger.trace("is_v83_or_newer: {}".format(is_v83_or_newer))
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
	logger.trace("found_paths: {}".format(start_path))
	
	# --- NEW TRANSLATOR: Converts legacy 8.2 strings to 8.3 format ---
	def normalize_to_83(p_str):
		if "/drv:" in p_str:
			try:
				# Split prefix ("histprov:sqlite:") and remainder ("histcentral83:default:/tag:...")
				prefix, remainder = p_str.split("/drv:", 1)
				
				# Split the driver portion from any trailing tags
				drv_part = remainder.split(":/", 1)[0]
				after_drv = remainder[len(drv_part):] # Keeps ":/tag:randomdouble0" safely intact
				
				# Split Gateway and Tag Provider
				gw_prov = drv_part.split(":", 1)
				gw = gw_prov[0]
				tp = gw_prov[1] if len(gw_prov) > 1 else ""
				
				# Rebuild using the new 8.3 syntax
				return "{}/sys:{}:/prov:{}{}".format(prefix, gw, tp, after_drv)
			except Exception:
				pass
		return p_str
	# ------------------------------------------------------------------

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
					results = system.historian.browse(current_path)
				except: 
					logger.trace("Crawl Exception: Falling back to Legacy Browse")
					results = system.tag.browseHistoricalTags(str(current_path))
			else:
				results = system.tag.browseHistoricalTags(str(current_path))

			items = results.getResults() if hasattr(results, 'getResults') else results

			for item in items:
				if hasattr(item, 'path'): path_val = item.path
				elif hasattr(item, 'getPath'): path_val = item.getPath()
				elif isinstance(item, dict): path_val = item.get('fullPath', item.get('path'))
				else: path_val = str(item)

				path_str = str(path_val)

				# =======================================================
				# INTERCEPT AND TRANSLATE
				# If we are in 8.3 and the system spit out an old path, rewrite it!
				if is_v83_or_newer:
					path_str = normalize_to_83(path_str)
					path_val = path_str # Update the value so the next recursion works!
				# =======================================================

				has_children = False
				if hasattr(item, 'hasChildren'):
					has_children = item.hasChildren() if callable(item.hasChildren) else item.hasChildren
				elif isinstance(item, dict):
					has_children = item.get('hasChildren', False)

				if not is_valid_path(path_str):
					continue 

				if not has_children:
					if "/tag:" in path_str:
						found_paths.append(path_str)
				else:
					crawl(path_val) # Now safely passing the perfectly formatted 8.3 path

		except Exception as e:
			logger.error("Failed to browse path [{}]. Error: {}".format(current_path, str(e)))

	crawl(start_path)

	return found_paths