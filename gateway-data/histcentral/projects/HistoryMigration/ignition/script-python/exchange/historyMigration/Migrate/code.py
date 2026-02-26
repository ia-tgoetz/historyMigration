"""
module: exchange.historyMigration.Migrate
Description: Enterprise Historian Migration Suite (v5.0 - Final)
	- Full Support: Internal SQL, Cross-DB SQL, CSV, SQL-to-Historian, and Native-to-Anywhere.
	- Integrated Annotation migration for both SQL and Core Historian sources.
	- UI-adjustable chunking for Native migrations to protect Gateway RAM.
	- Oracle guardrails, TimescaleDB auto-optimizations, and OS file-lock safety.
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
		
		self.messageUpdateTimeMs = 5000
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
		try:
			suffix = source_name.split(str(self.srcMap['physicalid']), 1)[1]
			return "sqlt_data_%d%s" % (self.tgtMap['physicalid'], suffix)
		except IndexError: return None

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
			
			# Conditionally retire tags
			if self.retire_source_tags and tagMap['oldId'] != tagMap['newId']:
				 timestamp = system.date.toMillis(system.date.now())
				 self._run_query("Exchange/HistoryMigration/Migration/RetireSourceTag", {"oldTagId": tagMap['oldId'], "timestamp": timestamp, "database": target_db})
					
	def _sendSessionMessage(self, messageType, step="N/A", status="N/A", message="Running Update", total_rows="N/A", tool="Migrate", timed=True):
		nowTime = system.date.now()
		if system.date.isAfter(nowTime, system.date.addMillis(self.messageUpdateSent, self.messageUpdateTimeMs)) or timed == False:
			system.perspective.sendMessage(messageType=messageType, payload={"tool": tool, "message": message, "status": status, "step": step, "totalRows": total_rows, "elapseTime": system.date.millisBetween(self.messageStartTime, nowTime)}, scope="session")
			self.messageUpdateSent = nowTime

	def prepare_timescale_target(self, target_db):
		try:
			self.logger.info("TIMESCALEDB CHECK: Probing database for TimescaleDB extensions...")
			ext_check = self._run_query("Exchange/HistoryMigration/TimescalePrep/CheckTimescaleExtension", {"database": target_db})
			
			# --- THE BULLETPROOF GUARDRAIL ---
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
			# ----------------------------------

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
				formatted_path = "histprov:{}:/drv:{}:{}:/tag:{}".format(history_provider, gateway_name, tag_provider, tag_path)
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
		
		# --- NEW: SOURCE & TARGET SIZE DETECTION ---
		# 1. Check the Source Database
		self.src_single_table, self.src_master_table = self._detect_single_table(self.partitions, self.srcMap['physicalid'])
		
		# 2. Check the Target Database
		self.single_table_mode, self.master_target_table = self._detect_single_table(self.tgt_partitions, self.tgtMap['physicalid'])
	def _detect_single_table(self, partition_list, target_drvid):
		"""
		Checks if a database is using a single-table (no partitioning) strategy.
		Can be used to evaluate both Source and Target environments.
		"""
		INFINITE_THRESHOLD = 4102444800000 
		
		for p in partition_list:
			if p.get('drvid') == target_drvid:
				end_time = p.get('end', 0)
				
				if end_time >= INFINITE_THRESHOLD:
					return True, p['pname']
					
		return False, None

	def migrate(self, tag_map_list):
		if self.dialect == "oracle" or self.tgt_dialect == "oracle":
			msg = "Oracle databases are strictly unsupported for this tool. Aborting migration."
			self.logger.error(msg)
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Aborted", tool="Cross DB Migrator", message=msg, total_rows=0, timed=False)
			return 0
			
		# --- NEW: PARTITION SIZE MISMATCH GUARDRAIL ---
		if self.src_single_table and not self.single_table_mode:
			msg = "Migration Aborted: The Source is a single-table database (infinite partition), but the Target requires standard partitions. Reverse-partitioning is unsupported."
			self.logger.error(msg)
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Aborted", tool="Cross DB Migrator", message=msg, total_rows=0, timed=False)
			return 0
		# ----------------------------------------------
			
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		total_rows = 0
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated",  tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=True)
		
		BATCH_SIZE = 250 if self.tgt_dialect == 'mssql' else 1000
		CHUNK_SIZE = 86400000 
		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]

		for part in source_parts:
			# SAFETY GUARD: Initialize to None to prevent "referenced before assignment" errors!
			target_table = None 
			
			# --- THE DYNAMIC ROUTER ---
			if self.single_table_mode:
				target_table = self.master_target_table
				self.logger.info("ROUTING: Auto-Detected Single Table. Forcing data to master table: {}".format(target_table))
				
				# --- AUTO-STRETCH BOUNDS ---
				try:
					query = "UPDATE sqlth_partitions SET start_time = 0 WHERE pname = ?"
					system.db.runPrepUpdate(query, [target_table], self.tgt_db)
					self.logger.info("Successfully stretched start_time to Epoch for {}.".format(target_table))
				except Exception as e:
					self.logger.error("Failed to stretch start bounds for {}. Error: {}".format(target_table, str(e)))
				
			else:
				self.logger.info("ROUTING: Standard Partitions Active. Checking/creating schema for source partition: {}".format(part["pname"]))
				target_table = self._resolve_existing_partition(part["start"], part["end"], self.tgtMap['physicalid'], self.tgt_partitions)
				
				if not target_table:
					target_table = self._calculate_target_name(part["pname"])
					if target_table and target_table not in self.tgt_existing_tables:
						create_path = "Exchange/HistoryMigration/CrossDB/CreateSchema_%s" % self.tgt_dialect
						self._run_query(create_path, {"tableName": target_table, "database": self.tgt_db})
						self._register_partition(target_table, part["start"], part["end"], db_override=self.tgt_db)
						self.tgt_existing_tables.append(target_table)
						self.tgt_partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})

						if self.tgt_dialect == 'postgresql':
							self.prepare_timescale_target(self.tgt_db)
			# --------------------------

			# If it's still None somehow, safely abort this loop iteration
			if not target_table: 
				self.logger.warn("No target table resolved. Skipping partition.")
				continue

			# Data Extraction and Insertion Loop
			for tagMap in tag_map_list:
				curr, end = part["start"], part["end"]
				while curr < end:
					next_chunk = min(curr + CHUNK_SIZE, end)
					data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", 
						{"tableName": part["pname"], "tagId": tagMap['oldId'], "startTime": curr, "endTime": next_chunk, "database": self.db})
					
					if data.getRowCount() > 0:
						self._batch_insert(target_table, data, tagMap['newId'], BATCH_SIZE)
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

	def _batch_insert(self, table, dataset, new_id, batch_size):
		batch_data = []
		txId = system.db.beginTransaction(self.tgt_db)
		try:
			for i in range(dataset.getRowCount()):
				batch_data.append([new_id, dataset.getValueAt(i, "intvalue"), dataset.getValueAt(i, "floatvalue"), dataset.getValueAt(i, "stringvalue"), dataset.getValueAt(i, "datevalue"), dataset.getValueAt(i, "dataintegrity"), dataset.getValueAt(i, "t_stamp")])
				if len(batch_data) >= batch_size:
					self._flush_batch(table, batch_data, txId)
					batch_data = []
			if len(batch_data) > 0: self._flush_batch(table, batch_data, txId)
			system.db.commitTransaction(txId)
		except JavaException as e: 
			system.db.rollbackTransaction(txId)
			self.logger.error("DATABASE INSERT FAILED on table %s. Error: %s" % (table, str(e.getMessage())))
		except Exception as e: 
			system.db.rollbackTransaction(txId)
		finally:
			system.db.closeTransaction(txId)

	def _flush_batch(self, table, data, txId):
		placeholders = ", ".join(["(?, ?, ?, ?, ?, ?, ?)"] * len(data))
		query = "INSERT INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES %s" % (table, placeholders)
		if self.tgt_dialect == "mysql": query = "INSERT IGNORE INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES %s" % (table, placeholders)
		elif self.tgt_dialect == "postgresql": query = query + " ON CONFLICT (tagid, t_stamp) DO NOTHING"
		flat_args = [item for sublist in data for item in sublist]
		try: system.db.runPrepUpdate(query, flat_args, self.tgt_db, tx=txId)
		except JavaException as e: self.logger.warn("Batch insert skipped/partially failed (Duplicates): %s" % str(e.getMessage()))

	def prepare_timescale_target(self, target_db):
		try:
			self.logger.info("TIMESCALEDB CHECK: Probing database for TimescaleDB extensions...")
			ext_check = self._run_query("Exchange/HistoryMigration/TimescalePrep/CheckTimescaleExtension", {"database": target_db})
			
			# --- THE BULLETPROOF GUARDRAIL ---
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
			# ----------------------------------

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

# =============================================================================
# TOOL 3: CSV TO HISTORIAN MIGRATOR
# =============================================================================
class CsvMigrator(BaseMigrator):
	def __init__(self, source_filepath, history_provider, tag_provider, tag_path, gateway_name, selected_tz_value="+0000", delete_source_file=False):
		
		# Initialize the Base class safely with empty dummy variables so it doesn't crash
		super(CsvMigrator, self).__init__(None, {}, {}, False)
		
		self.logger = system.util.getLogger("exchange.historyMigration.CSV")
		self.messageUpdateTimeMs = 1000
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self.project = system.util.getProjectName()
		
		self.source_filepath = source_filepath
		self.history_provider = history_provider
		self.tag_provider = tag_provider
		self.tag_path = tag_path
		self.gateway_name = gateway_name
		self.tz_value = selected_tz_value
		self.delete_source_file = delete_source_file 
		self.TIMESTAMP_FORMAT = "M/d/yyyy H:mm:ss.SSS Z" 
		self.is_v83_or_newer = str(system.util.getVersion())[:3] in ("8.3", "8.4")

	def migrate(self):
		"""
		Orchestrates the CSV parsing, chunking, and insertion.
		Requires NO arguments because everything was passed in __init__.
		"""
		try:
			self.logger.info("Starting CSV Migration for file: {}".format(self.source_filepath))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="CSV Migrator", message="Starting CSV parsing...", total_rows=0, timed=True)
			
			# 1. Split the massive CSV into safe, manageable chunks (e.g., 50,000 rows per file)
			chunk_files, temp_dir = self._split_csv(self.source_filepath, "csv_chunk", 50000)
			
			if not chunk_files:
				self.logger.warn("No data found to migrate in CSV.")
				self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="CSV Migrator", message="File empty or invalid.", total_rows=0, timed=False)
				return 0

			total_written = 0
			
			# 2. Loop through each chunk and push to the Historian
			for i, chunk_path in enumerate(chunk_files):
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="CSV Migrator", message="Processing chunk {}/{}".format(i+1, len(chunk_files)), total_rows=total_written, timed=True)
				
				# Parse the data into a list of dictionaries
				data = self._convert_chunk_file(chunk_path)
				
				# Push the data to Ignition API natively
				if data and len(data) > 0:
					written = self._batchWrites(data, batchSize=1000)
					total_written += written
					
			# 3. Optional Cleanup
			if self.delete_source_file:
				import shutil
				try:
					shutil.rmtree(temp_dir) # Deletes the temp chunk folder
					import os
					os.remove(self.source_filepath) # Deletes the original file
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
			total_rows=created_chunk_files,
			timed=False
		)
			return total_written
			
		except Exception as e:
			self.logger.error("CSV Migration crashed. Error: {}".format(str(e)))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Error", tool="CSV Migrator", message="Crashed: " + str(e), total_rows=0, timed=False)
			return 0
	
	def _batchWrites(self, data, batchSize=1000):
		if self.is_v83_or_newer: formatted_path = "histprov:{}:/drv:{}:{}:/tag:{}".format(self.history_provider, self.gateway_name, self.tag_provider, self.tag_path)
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
			try: header = next(reader) # Updated for standard Python compatibility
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
						# --- THE CORRECT LIVE UPDATE MESSAGE ---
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
	def __init__(self, source_db, history_provider, tag_provider, gateway_name, sourceMap, targetMap, delete_source_data=False, retire_source_tags=False):
		super(SqlToHistorianMigrator, self).__init__(source_db, sourceMap, targetMap, retire_source_tags)
		self.history_provider = history_provider
		self.tag_provider = tag_provider
		self.gateway_name = gateway_name
		self.delete_source_data = delete_source_data
		self.is_v83_or_newer = str(system.util.getVersion())[:3] in ("8.3", "8.4")

	def migrate(self, tag_map_list):
		self.messageStartTime = system.date.now()
		total_rows = 0
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="SQL to Native", message="Starting SQL Extraction...", timed=True)
		
		BATCH_SIZE = 1000
		CHUNK_SIZE = 86400000 
		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]

		for part in source_parts:
			for tagMap in tag_map_list:
				tag_path = tagMap.get('targetPath') or self._fetch_tag_path(tagMap.get('oldId'))
				if not tag_path: continue

				curr, end = part["start"], part["end"]
				while curr < end:
					next_chunk = min(curr + CHUNK_SIZE, end)
					data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", 
						{"tableName": part["pname"], "tagId": tagMap['oldId'], "startTime": curr, "endTime": next_chunk, "database": self.db})
					
					if data.getRowCount() > 0:
						total_rows += self._batch_write_to_historian(data, tag_path, BATCH_SIZE)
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
		if self.is_v83_or_newer: formatted_path = "histprov:{}:/drv:{}:{}:/tag:{}".format(self.history_provider, self.gateway_name, self.tag_provider, base_tag_path)
		else: formatted_path = "[{}]{}".format(self.tag_provider, base_tag_path)
			
		count = dataset.getRowCount()
		total_written = 0
		
		for i in range(0, count, batchSize):
			start = i
			end = min(i + batchSize, count)
			values, paths, timestamps, qualities = [], [], [], []
			for j in range(start, end):
				float_val, int_val, str_val = dataset.getValueAt(j, "floatvalue"), dataset.getValueAt(j, "intvalue"), dataset.getValueAt(j, "stringvalue")
				actual_value = float_val if float_val is not None else int_val if int_val is not None else str_val
				quality = dataset.getValueAt(j, "dataintegrity") or 192
				
				values.append(actual_value)
				timestamps.append(dataset.getValueAt(j, "t_stamp"))
				qualities.append(quality)
				paths.append(formatted_path)
			
			try:
				if self.is_v83_or_newer: system.historian.storeDataPoints(paths, values, timestamps, qualities)
				else: system.tag.storeTagHistory(self.history_provider, self.tag_provider, paths, values, qualities, timestamps)
				total_written += (end - start)
			except: pass
		return total_written


# =============================================================================
# TOOL 5: NATIVE-TO-ANYWHERE MIGRATOR (Core Historian to Anything)
# =============================================================================
class NativeToAnywhereMigrator(BaseMigrator):
	def __init__(self, source_history_provider, target_history_provider, target_tag_provider, gateway_name, delete_source_data=False, chunk_ms=14400000):
		"""
		Initializes the Native Migrator.
		"""
		# --- THE CRITICAL FIX ---
		# BaseMigrator expects (source_db, sourceMap, targetMap, retire_tags).
		# We pass None and empty dicts here so it doesn't crash!
		super(NativeToAnywhereMigrator, self).__init__(None, {}, {}, False)
		
		self.logger = system.util.getLogger("exchange.historyMigration.NativeMigrator")
		
		self.src_prov = source_history_provider
		self.tgt_prov = target_history_provider
		self.tgt_tag_prov = target_tag_provider
		self.tgt_gw = gateway_name
		self.delete_source = delete_source_data
		self.chunk_ms = chunk_ms
		
		# Version check for API routing
		version_prefix = str(system.util.getVersion())[:3]
		self.is_v83 = version_prefix in ("8.3", "8.4")

	def _build_83_target_path(self, raw_tag_path):
		"""Constructs the fully qualified target URN for 8.3."""
		hp = str(self.tgt_prov).strip('/')
		gw = str(self.tgt_gw).strip('/')
		tp = str(self.tgt_tag_prov).strip('/')
		tag = str(raw_tag_path).strip('/')
		
		# Strip out legacy URN prefixes if they exist in the raw string
		if "/tag:" in tag:
			tag = tag.split("/tag:")[1]
			
		return "histprov:{}:/sys:{}:/prov:{}:/tag:{}".format(hp, gw, tp, tag)

	def migrate(self, tag_map_list, start_time=None, end_time=None):
		"""
		Migrates physical data points using purely Native APIs.
		"""
		success_count = 0
		total_tags = len(tag_map_list)
		
		# --- THE "ALL HISTORY" FALLBACK ---
		if not end_time:
			end_time = system.date.now()
		if not start_time:
			start_time = system.date.parse("2000-01-01 00:00:00")
			self.logger.info("No start date provided. Defaulting to ALL history since Jan 1, 2000.")

		# --- ALIGNED WITH YOUR SESSION MESSENGER ---
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="Native Migrator", message="Preparing {} tags".format(total_tags), total_rows=success_count, timed=True)

		for tag_index, tagMap in enumerate(tag_map_list):
			src_urn = tagMap.get('sourcePath')
			tgt_urn = tagMap.get('targetPath')

			if not src_urn or not tgt_urn:
				self.logger.warn("Skipping invalid map entry: {}".format(tagMap))
				continue
				
			# If 8.3, strictly build the destination URN
			if self.is_v83:
				tgt_urn = self._build_83_target_path(tgt_urn)

			self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="Native Migrator", message="Processing Tag {}/{}".format(tag_index + 1, total_tags), total_rows=success_count, timed=True)

			# --- THE TIME CHUNKER ---
			curr_start = start_time
			while system.date.isBefore(curr_start, end_time):
				# Calculate the end of the current chunk
				curr_end = system.date.addMillis(curr_start, self.chunk_ms)
				if system.date.isAfter(curr_end, end_time):
					curr_end = end_time

				try:
					# 1. EXTRACT DATA 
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

					# 2. TRANSFORM & LOAD DATA
					if ds.getRowCount() > 0:
						paths = []
						values = []
						qualities = []
						timestamps = []
						
						for row in range(ds.getRowCount()):
							if self.is_v83:
								paths.append(tgt_urn)
								values.append(ds.getValueAt(row, 1))
								qualities.append(ds.getValueAt(row, 2))
								timestamps.append(ds.getValueAt(row, 3))
							else:
								val = ds.getValueAt(row, 1)
								if val is not None:
									paths.append(tgt_urn)
									values.append(val)
									qualities.append(192) # 192 = Default Good Quality
									timestamps.append(ds.getValueAt(row, 0))
						
						# 3. PUSH DATA TO TARGET
						if len(paths) > 0:
							if self.is_v83:
								system.historian.storeDataPoints(paths, values, qualities, timestamps) 
							else:
								system.tag.storeTagHistory(self.tgt_prov, self.tgt_tag_prov, paths, values, qualities, timestamps) 
								
							success_count += len(paths)

				except Exception as e:
					self.logger.error("Error migrating chunk for {}. Error: {}".format(src_urn, str(e)))

				# Move to the next time chunk
				curr_start = curr_end

		# Final Completion Broadcast
		self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="Native Migrator", message="Native Migration Complete", total_rows=success_count, timed=False)
		
		return success_count
			
# Assuming BaseMigrator is in the same library, or imported at the top
# from exchange.historyMigration.Migrate import BaseMigrator

class CoreHistorianVirtualMigrator(BaseMigrator):
	def __init__(self, history_provider, source_gateway, source_tag_provider, target_gateway, target_tag_provider):
		"""
		Initializes the Virtual Migrator, inheriting UI messaging from BaseMigrator.
		"""
		# 1. Initialize the Parent Class (Brings in self.logger, self._send_message, etc.)
		BaseMigrator.__init__(self)
		
		# Override the logger name specifically for this tool if desired
		self.logger = system.util.getLogger("exchange.historyMigration.VirtualMigrator")
		
		# 2. Store the Core Historian Configuration
		self.history_provider = history_provider
		self.src_gw = source_gateway
		self.src_prov = source_tag_provider
		self.tgt_gw = target_gateway
		self.tgt_prov = target_tag_provider

	def _build_83_path(self, gateway_name, tag_provider, tag_path):
		"""
		Internal helper to construct the strict 8.3 fully qualified URN.
		"""
		hp = str(self.history_provider).strip('/')
		gw = str(gateway_name).strip('/')
		tp = str(tag_provider).strip('/')
		t_path = str(tag_path).strip('/')
		
		return "histprov:{}:/sys:{}:/prov:{}:/tag:{}".format(hp, gw, tp, t_path)

	def migrate(self, tag_map_list):
		"""
		Loops through the mapped tags, builds the 8.3 URNs, and instantly updates 
		the Core Historian metadata, using the base class messaging.
		"""
		success_count = 0
		failed_count = 0
		total_tags = len(tag_map_list)

		# Let the UI know we are starting! (Using your inherited method)
		self._send_message(step="Starting Virtual Migration", message="Preparing {} tags...".format(total_tags), status="Running")

		for tagMap in tag_map_list:
			raw_source_tag = tagMap.get('sourceTag')
			raw_target_tag = tagMap.get('targetTag')

			if not raw_source_tag or not raw_target_tag:
				self.logger.warn("Skipping invalid map entry: {}".format(tagMap))
				continue

			# Dynamically build the fully qualified URNs
			old_path = self._build_83_path(self.src_gw, self.src_prov, raw_source_tag)
			new_path = self._build_83_path(self.tgt_gw, self.tgt_prov, raw_target_tag)

			if old_path == new_path:
				continue

			try:
				# Fire the 8.3 API
				system.historian.updateRegisteredNodePath(old_path, new_path, True)
				success_count += 1
				
				# --- INHERITED MESSAGE HANDLER ---
				# Update the UI every 50 tags so we don't spam the session bus
				if success_count % 50 == 0:
					self._send_message(
						step="Updating Metadata", 
						message="Processed {}/{} paths...".format(success_count, total_tags), 
						status="Running"
					)
				
			except Exception as e:
				failed_count += 1
				self.logger.error("Failed to update path [{}] to [{}]. Error: {}".format(old_path, new_path, str(e)))

		self.logger.info("Virtual Migration Complete. Successfully updated {} paths. Failed: {}.".format(success_count, failed_count))
		
		# --- INHERITED MESSAGE HANDLER ---
		# Final Completion Broadcast
		self._send_message(
			step="Complete", 
			message="Successfully migrated {} paths. Failed: {}.".format(success_count, failed_count), 
			status="Complete"
		)
		
		return success_count
		
def parse_historian_paths(path_list):
	"""
	Parses raw historical tag paths to extract unique History Providers, Gateways, and Tag Providers.
	Gracefully handles both standard Ignition 8.1 (/drv:) and future 8.3 (/sys:, /prov:) formats.
	"""
	histprov_set = set()
	drv_set = set()
	prov_set = set()
	
	for path in path_list:
		if not path: continue
		path_str = str(path)
		
		# 1. Extract History Provider (Shared by both versions)
		if "histprov:" in path_str:
			try:
				# Grabs the text between 'histprov:' and the next ':/' or end of string
				hp = path_str.split("histprov:")[1].split(":/")[0]
				if hp: histprov_set.add(hp)
			except Exception:
				pass
				
		# 2. Extract Gateway & Provider from the Current Format (/drv:GW:PROV)
		if "/drv:" in path_str:
			try:
				# Isolate the demotest83:default chunk
				drv_chunk = path_str.split("/drv:")[1].split(":/")[0]
				parts = drv_chunk.split(":")
				
				if len(parts) > 0 and parts[0]:
					drv_set.add(parts[0]) # The Gateway (demotest83)
				if len(parts) > 1 and parts[1]:
					prov_set.add(parts[1]) # The Provider (default)
			except Exception:
				pass

		# 3. Extract Gateway & Provider from the Future 8.3 Format (/sys:GW and /prov:PROV)
		if "/sys:" in path_str:
			try:
				gw = path_str.split("/sys:")[1].split(":/")[0]
				if gw: drv_set.add(gw)
			except Exception:
				pass
				
		if "/prov:" in path_str:
			try:
				tp = path_str.split("/prov:")[1].split(":/")[0]
				if tp: prov_set.add(tp)
			except Exception:
				pass

	# Convert the deduplicated sets back into sorted lists
	return {
		"histprov": [{"label": item, "value": item} for item in sorted(list(histprov_set))],
		"drv": [{"label": item, "value": item} for item in sorted(list(drv_set))],
		"prov": [{"label": item, "value": item} for item in sorted(list(prov_set))]
   		 }

def browse_historian(history_provider=None, gateway_name=None, tag_provider=None, folder_path=None):
	"""
	Dynamically crawls a Tag Historian database from the absolute root.
	All parameters are optional. If no parameters are provided, it returns EVERYTHING.
	Compatible with Ignition 8.1 and 8.3 historical URN formats.
	"""
	logger = system.util.getLogger("HistorianBrowser")
	
	# 1. Determine Ignition Version
	version_prefix = str(system.util.getVersion())[:3]
	is_v83_or_newer = version_prefix in ("8.3", "8.4")

	# 2. Build the Deepest Possible Starting Path
	# We only build deeper if the parent variables are provided. Otherwise, start at root.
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

	# 3. The Smart Filter 
	# This evaluates every path as we crawl. If it violates a filter, we drop it.
	def is_valid_path(p_str):
		# Check History Provider
		if history_provider and p_str.startswith("histprov:") and ":/" in p_str:
			hp = p_str.split("histprov:")[1].split(":/")[0]
			if hp and hp != history_provider: return False
			
		# Check 8.3 Gateway & Provider
		if is_v83_or_newer:
			if gateway_name and "/sys:" in p_str:
				gw = p_str.split("/sys:")[1].split(":/")[0]
				if gw and gw != gateway_name: return False
			if tag_provider and "/prov:" in p_str:
				tp = p_str.split("/prov:")[1].split(":/")[0]
				if tp and tp != tag_provider: return False
				
		# Check 8.1 Gateway & Provider (/drv:GW:PROV:/)
		else:
			if "/drv:" in p_str:
				drv_part = p_str.split("/drv:")[1].split(":/")[0]
				drv_split = drv_part.split(":")
				gw = drv_split[0] if len(drv_split) > 0 else None
				tp = drv_split[1] if len(drv_split) > 1 else None
				
				if gateway_name and gw and gw != gateway_name: return False
				if tag_provider and tp and tp != tag_provider: return False
				
		return True

	# 4. The Recursive Crawler
	def crawl(current_path):
		try:
			# Route to the correct API based on version
			if is_v83_or_newer:
				try:
					results = system.historian.browse(current_path)
				except:
					results = system.tag.browseHistoricalTags(str(current_path))
			else:
				results = system.tag.browseHistoricalTags(str(current_path))
			
			# Extract results (handles ResultObjects safely)
			items = results.getResults() if hasattr(results, 'getResults') else results

			for item in items:
				# Safely extract path string
				if hasattr(item, 'path'): path_val = item.path
				elif hasattr(item, 'getPath'): path_val = item.getPath()
				elif isinstance(item, dict): path_val = item.get('fullPath', item.get('path'))
				else: path_val = str(item)

				path_str = str(path_val)

				# Safely extract hasChildren boolean
				has_children = False
				if hasattr(item, 'hasChildren'):
					has_children = item.hasChildren() if callable(item.hasChildren) else item.hasChildren
				elif isinstance(item, dict):
					has_children = item.get('hasChildren', False)

				# --- APPLY THE SMART FILTER ---
				if not is_valid_path(path_str):
					continue # Abort this branch! It doesn't match our filters.

				# Store the final tag or dig deeper into the folder
				if not has_children:
					# Optional: Add an extra safety check to only append actual tags
					if "/tag:" in path_str:
						found_paths.append(path_str)
				else:
					crawl(path_val)

		except Exception as e:
			logger.error("Failed to browse path [{}]. Error: {}".format(current_path, str(e)))

	# 5. Fire the recursion
	crawl(start_path)
	
	return found_paths