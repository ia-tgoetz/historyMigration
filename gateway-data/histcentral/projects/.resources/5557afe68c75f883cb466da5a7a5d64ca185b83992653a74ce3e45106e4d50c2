"""
module: exchange.historyMigration.Migrate
Description: Enterprise Migration Suite (v4.3 - Partition Interrogation & UI Messaging)
	- Integrates session messaging for live UI feedback.
	- Universal Partition Interrogation prevents creating overlapping/duplicate partitions.
	- Includes TimescaleDB Hypertable & Partition preparation.
"""
import os
import csv
import system
import java.lang.Exception as JavaException

# =============================================================================
# BASE CLASS (Shared Logic)
# =============================================================================
class BaseMigrator(object):
	def __init__(self, dbName, sourceMap, targetMap):
		self.db = dbName
		self.srcMap = sourceMap
		self.tgtMap = targetMap
		self.logger = system.util.getLogger("exchange.history.Migration")
		
		# Messaging setup
		self.messageUpdateTimeMs = 5000
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		
		# Capture the current project name
		self.project = system.util.getProjectName()
		
		# Cache context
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
				if "sqlite" in raw: return "sqlite"
				return raw
		except: pass
		return "mssql"

	def _fetch_partition_list(self, db_name):
		ds = self._run_query("Exchange/HistoryMigration/Migration/GetAllPartitions", {"database": db_name})
		return [{"pname": r["pname"], "drvid": r["drvid"], "start": r["start_time"], "end": r["end_time"]} for r in ds]

	def _resolve_existing_partition(self, source_start, source_end, target_phys_id, target_partitions):
		"""
		Interrogates partitions to see if the source time range lives 
		entirely inside an already existing target partition.
		"""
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
		params = {
			"pName": table_name, "drvId": self.tgtMap['physicalid'], 
			"startTime": start, "endTime": end, "database": target_db
		}
		self._run_query("Exchange/HistoryMigration/Migration/RegisterPartition", params)
		if not db_override: self.existing_tables.append(table_name)

	def _update_metadata(self, tag_map_list, db_override=None):
		target_db = db_override if db_override else self.db
		for tagMap in tag_map_list:
			# 1. Existing Scan Class Update
			self._run_query("Exchange/HistoryMigration/Migration/UpdateTagScanClass", 
				{"newLogId": self.tgtMap['logicalid'], "tagId": tagMap['newId'], "database": target_db})
			
			# --- Fix the 'created' boundary trap (Oldest Wins) ---
			try:
				orig_ds = self._run_query("Exchange/HistoryMigration/Migration/GetCreatedDate", 
										  {"tagId": tagMap['oldId'], "database": self.db})
				new_ds = self._run_query("Exchange/HistoryMigration/Migration/GetCreatedDate", 
										 {"tagId": tagMap['newId'], "database": target_db})
				
				if orig_ds.getRowCount() > 0 and new_ds.getRowCount() > 0:
					orig_created = orig_ds.getValueAt(0, "created")
					new_created = new_ds.getValueAt(0, "created")
					
					if orig_created is not None:
						if new_created is None or orig_created < new_created:
							self._run_query("Exchange/HistoryMigration/Migration/UpdateCreatedDate", 
											{"createdDate": orig_created, "tagId": tagMap['newId'], "database": target_db})
							self.logger.info("Backdated Target Tag ID %s from %s to older Source time %s." % (tagMap['newId'], new_created, orig_created))
						else:
							self.logger.trace("Target Tag ID %s is already older or equal to Source Tag ID %s." % (tagMap['newId'], tagMap['oldId']))
			
			except Exception as e:
				self.logger.warn("Could not evaluate/backdate 'created' timestamp for tag %s: %s" % (tagMap['newId'], str(e)))
			
			# 2. Existing Retire Logic
			if tagMap['oldId'] != tagMap['newId']:
				 timestamp = system.date.toMillis(system.date.now())
				 self._run_query("Exchange/HistoryMigration/Migration/RetireSourceTag", 
					{"oldTagId": tagMap['oldId'], "timestamp": timestamp, "database": target_db})
					
	def _sendSessionMessage(self, messageType, step="N/A", status="N/A", message="Running Update", total_rows="N/A", tool="Migrate", timed=True):
		nowTime = system.date.now()
		if system.date.isAfter(nowTime, system.date.addMillis(self.messageUpdateSent, self.messageUpdateTimeMs)) or timed == False:
			system.perspective.sendMessage(
				messageType=messageType, 
				payload={
					"tool": tool,
					"message": message, 
					"status": status, 
					"step": step, 
					"totalRows": total_rows, 
					"elapseTime": system.date.millisBetween(self.messageStartTime, nowTime)
				}, 
				scope="session"
			)
			self.messageUpdateSent = nowTime

	# =============================================================================
	# NEW: TIMESCALEDB PREPARATION TOOL
	# =============================================================================
	def prepare_timescale_target(self, target_db):
		"""
		Prepares the destination database for TimescaleDB ingestion by mapping 
		all partitions to Epoch 0 -> Year 2100 and converting to a Hypertable.
		Safely aborts if the database is standard PostgreSQL.
		"""
		try:
			# --- Guard Clause ---
			# CheckTimescaleExtension is a Scalar Query, so it returns a number (long) directly.
			ext_check = self._run_query("Exchange/HistoryMigration/TimescalePrep/CheckTimescaleExtension", {"database": target_db})
			
			# If the count is 0, it's standard Postgres. Back out safely.
			if ext_check == 0:
				self.logger.info("Standard PostgreSQL detected on %s. Skipping TimescaleDB optimizations." % target_db)
				return
			# -------------------------

			self.logger.info("Preparing TimescaleDB optimizations on connection: " + target_db)
			self._sendSessionMessage("MigrationUpdate", status="Running", step="Prep", tool="Base Migrator", message="Configuring TimescaleDB Hypertables...", timed=True)
			
			# 1. Get active partition table
			# GetActivePartition is a Scalar Query, so it returns the string name directly (or None)
			active_table = self._run_query("Exchange/HistoryMigration/TimescalePrep/GetActivePartition", {"database": target_db})
			
			if not active_table:
				self.logger.warn("No partitions found in %s. Ensure the history provider is initialized with at least one tag." % target_db)
				return

			self.logger.info("Found active target partition: " + str(active_table))

			# 2. Update boundaries
			self._run_query("Exchange/HistoryMigration/TimescalePrep/UpdatePartitionBounds", 
							{"tableName": active_table, "database": target_db})
			self.logger.info("Updated partition boundaries for " + str(active_table))

			# 3. Create Hypertable (using QueryString parameter 'tableName')
			self._run_query("Exchange/HistoryMigration/TimescalePrep/CreateHypertable", 
							{"tableName": active_table, "database": target_db})
			self.logger.info("Successfully ensured %s is a TimescaleDB Hypertable." % active_table)
			
			# Refresh local cache of partitions so the migrator knows about the boundary changes
			if hasattr(self, 'tgt_partitions') and target_db == getattr(self, 'tgt_db', None):
				self.tgt_partitions = self._fetch_partition_list(target_db)

		except Exception as e:
			self.logger.error("Error checking/preparing TimescaleDB: " + str(e))
			self._sendSessionMessage("MigrationUpdate", status="Error", step="Prep Failed", tool="Base Migrator", message="Timescale configuration failed: " + str(e), timed=False)
# =============================================================================
# TOOL 1: INTERNAL MIGRATOR
# =============================================================================
# ... (InternalMigrator remains identical) ...

# =============================================================================
# TOOL 2: CROSS-DB MIGRATOR
# =============================================================================
# ... (CrossDBMigrator remains identical) ...

# =============================================================================
# TOOL 3: CSV TO HISTORIAN MIGRATOR
# =============================================================================
# ... (CsvMigrator remains identical) ...

# =============================================================================
# TOOL 1: INTERNAL MIGRATOR
# =============================================================================
class InternalMigrator(BaseMigrator):
	def migrate(self, tag_map_list):
		total_rows = 0
		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated", tool="Internal Migrator", message="InternalMigrator" , total_rows=total_rows, timed=True)
		for part in source_parts:
			# 1. Interrogate existing partitions FIRST
			target_table = self._resolve_existing_partition(part["start"], part["end"], self.tgtMap['physicalid'], self.partitions)
			
			# 2. Only calculate a new name and create it if no encompassing partition exists
			if not target_table:
				target_table = self._calculate_target_name(part["pname"])
				if not target_table: continue
				
				if target_table not in self.existing_tables:
					self.logger.info("Mirroring table %s" % target_table)
					mirror_path = "Exchange/HistoryMigration/Migration/Mirror/Mirror_%s" % self.dialect
					self._run_query(mirror_path, {"targetTable": target_table, "sourceTable": part["pname"], "database": self.db})
					self._register_partition(target_table, part["start"], part["end"])
					# Append to local cache to prevent duplicates in same run
					self.partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})
			
			# 3. Move Data (Transactional)
			txId = system.db.beginTransaction(self.db)
			try:
				for tagMap in tag_map_list:
					# Move History
					rows = self._run_query("Exchange/HistoryMigration/Migration/ConsolidateTagData", 
						{"targetTable": target_table, "sourceTable": part["pname"], 
						 "newTagId": tagMap['newId'], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)
					
					# Move Annotations
					self._run_query("Exchange/HistoryMigration/Migration/MoveAnnotations", 
						{"newTagId": tagMap['newId'], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)

					if rows > 0:
						total_rows += rows
						self._run_query("Exchange/HistoryMigration/Migration/DeleteSourceData", 
							 {"sourceTable": part["pname"], "oldTagId": tagMap['oldId'], "database": self.db}, tx=txId)
					
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data (Transactional)",  tool="Internal Migrator", message="InternalMigrator", total_rows=total_rows, timed=True)
				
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
# TOOL 2: CROSS-DB MIGRATOR
# =============================================================================
class CrossDBMigrator(BaseMigrator):
	def __init__(self, source_db, target_db, sourceMap, targetMap):
		super(CrossDBMigrator, self).__init__(source_db, sourceMap, targetMap)
		self.tgt_db = target_db
		self.tgt_dialect = self._get_db_dialect(self.tgt_db)
		self.tgt_partitions = self._fetch_partition_list(self.tgt_db)
		self.tgt_existing_tables = [p['pname'] for p in self.tgt_partitions]

	def migrate(self, tag_map_list):
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		total_rows = 0
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated",  tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=True)
		BATCH_SIZE = 250 if self.tgt_dialect == 'mssql' else 1000
		CHUNK_SIZE = 86400000 

		source_parts = [p for p in self.partitions if p["drvid"] == self.srcMap['physicalid']]

		for part in source_parts:
			# 1. Interrogate existing target partitions FIRST
			target_table = self._resolve_existing_partition(part["start"], part["end"], self.tgtMap['physicalid'], self.tgt_partitions)
			# 2. Create if missing
			if not target_table:
				target_table = self._calculate_target_name(part["pname"])
				if target_table and target_table not in self.tgt_existing_tables:
					create_path = "Exchange/HistoryMigration/CrossDB/CreateSchema_%s" % self.tgt_dialect
					self._run_query(create_path, {"tableName": target_table, "database": self.tgt_db})
					self._register_partition(target_table, part["start"], part["end"], db_override=self.tgt_db)
					self.tgt_existing_tables.append(target_table)
					self.tgt_partitions.append({"pname": target_table, "drvid": self.tgtMap['physicalid'], "start": part["start"], "end": part["end"]})

			if not target_table: continue

			# 3. Chunked Data Move
			for tagMap in tag_map_list:
				curr, end = part["start"], part["end"]
				while curr < end:
					next_chunk = min(curr + CHUNK_SIZE, end)
					
					data = self._run_query("Exchange/HistoryMigration/CrossDB/GetPartitionData", 
						{"tableName": part["pname"], "tagId": tagMap['oldId'], 
						 "startTime": curr, "endTime": next_chunk, "database": self.db})
					
					if data.getRowCount() > 0:
						self._batch_insert(target_table, data, tagMap['newId'], BATCH_SIZE)
						total_rows += data.getRowCount()
					
					curr = next_chunk
				
			
			self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data (Transactional)", tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=True)	
		self._migrate_annotations(tag_map_list)
		self._update_metadata(tag_map_list, db_override=self.tgt_db)
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Complete",  tool="Cross DB Migrator", message="CrossDBMigrator", total_rows=total_rows, timed=False)	
		return total_rows

	def _migrate_annotations(self, tag_map_list):
		for tagMap in tag_map_list:
			notes = self._run_query("Exchange/HistoryMigration/CrossDB/GetAnnotations", 
				{"oldTagId": tagMap['oldId'], "database": self.db})
			
			if notes.getRowCount() > 0:
				for i in range(notes.getRowCount()):
					params = {
						"newTagId": tagMap['newId'],
						"start":	notes.getValueAt(i, "start_time"),
						"end":	  notes.getValueAt(i, "end_time"),
						"type":	 notes.getValueAt(i, "type"),
						"dataVal":  notes.getValueAt(i, "datavalue"),
						"annoId":   notes.getValueAt(i, "annotationid"),
						"database": self.tgt_db
					}
					self._run_query("Exchange/HistoryMigration/CrossDB/InsertAnnotation", params)

	def _batch_insert(self, table, dataset, new_id, batch_size):
		batch_data = []
		txId = system.db.beginTransaction(self.tgt_db)
		try:
			for i in range(dataset.getRowCount()):
				batch_data.append([
					new_id,
					dataset.getValueAt(i, "intvalue"),
					dataset.getValueAt(i, "floatvalue"),
					dataset.getValueAt(i, "stringvalue"),
					dataset.getValueAt(i, "datevalue"),
					dataset.getValueAt(i, "dataintegrity"),
					dataset.getValueAt(i, "t_stamp")
				])
				if len(batch_data) >= batch_size:
					self._flush_batch(table, batch_data, txId)
					batch_data = []
			
			if len(batch_data) > 0:
				self._flush_batch(table, batch_data, txId)
			system.db.commitTransaction(txId)
			
		except JavaException as e: # <-- Catch the Java Database Error!
			system.db.rollbackTransaction(txId)
			self.logger.error("DATABASE INSERT FAILED on table %s. Error: %s" % (table, str(e.getMessage())))
			
		except Exception as e: # <-- Catch the Python Error!
			system.db.rollbackTransaction(txId)
			self.logger.error("PYTHON SCRIPT ERROR in _batch_insert: %s" % str(e))
			
		finally:
			system.db.closeTransaction(txId)
	def _flush_batch(self, table, data, txId):
		placeholders = ", ".join(["(?, ?, ?, ?, ?, ?, ?)"] * len(data))
		
		# 1. Base standard SQL Insert
		query = "INSERT INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES %s" % (table, placeholders)
		
		# 2. Append dialect-specific "Skip Duplicate" logic
		if self.tgt_dialect == "mysql":
			# MySQL uses 'INSERT IGNORE' at the beginning
			query = "INSERT IGNORE INTO %s (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp) VALUES %s" % (table, placeholders)
		
		elif self.tgt_dialect == "postgresql":
			# Postgres uses 'ON CONFLICT' at the end
			query = query + " ON CONFLICT (tagid, t_stamp) DO NOTHING"

		flat_args = [item for sublist in data for item in sublist]
		
		# 3. Execute the batch
		try:
			system.db.runPrepUpdate(query, flat_args, self.tgt_db, tx=txId)
		except JavaException as e:
			# If MSSQL or Oracle hits a duplicate, it throws an error and rejects the batch.
			# We catch it here so the thread doesn't die, allowing the loop to continue to the next chunk!
			self.logger.warn("Batch insert skipped or partially failed on %s (Possible Duplicates). Error: %s" % (table, str(e.getMessage())))

import os
import csv
import system

# =============================================================================
# TOOL 3: CSV TO HISTORIAN MIGRATOR
# =============================================================================
class CsvMigrator(BaseMigrator):
	def __init__(self, source_filepath, history_provider, tag_provider, tag_path, gateway_name, selected_tz_value="+0000", delete_source_file=False):
		# Bypass the BaseMigrator's DB initialization, but set up messaging vars
		self.logger = system.util.getLogger("exchange.history.Migration.CSV")
		self.messageUpdateTimeMs = 1000
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		self.project = system.util.getProjectName()
		
		# CSV Specifics
		self.source_filepath = source_filepath
		self.history_provider = history_provider
		self.tag_provider = tag_provider
		self.tag_path = tag_path
		self.gateway_name = gateway_name
		self.tz_value = selected_tz_value
		self.delete_source_file = delete_source_file # <--- Added here
		self.TIMESTAMP_FORMAT = "M/d/yyyy H:mm:ss.SSS Z" 
		
		# Determine Ignition Version for Historian Writes
		version_prefix = str(system.util.getVersion())[:3]
		self.is_v83_or_newer = version_prefix in ("8.3", "8.4")

	def migrate(self, rows_per_file=100000, batch_size=1000): # <--- Removed from here
		"""
		Main orchestrator function.
		Splits a large CSV, processes each chunk, writes to historian, and cleans up.
		"""
		self.logger.trace("Starting processing for: " + self.source_filepath)
		self.messageStartTime = system.date.now()
		self.messageUpdateSent = self.messageStartTime
		
		total_rows_written = 0
		chunk_files = []
		chunk_folder_path = ""
		process_success = False 
		
		self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Process Initiated",  tool="CSV Migrator", message="Splitting CSV file...", total_rows=total_rows_written, timed=True)
		
		try:
			# --- Step 1: Split the file ---
			file_prefix = os.path.basename(self.source_filepath).split('.')[0] + "_chunk"
			chunk_files, chunk_folder_path = self._split_csv(self.source_filepath, file_prefix, rows_per_file)
			
			if not chunk_files:
				self.logger.warn("No chunk files were created. Source file might be empty or header-only.")
				self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete",tool="CSV Migrator", message="File empty or invalid.", total_rows=total_rows_written, timed=False)
				return 0

			# --- Step 2: Process each chunk ---
			total_chunks = len(chunk_files)
			for i, chunk_path in enumerate(chunk_files):
				self.logger.info("--- Processing chunk {} of {} ---".format(i + 1, total_chunks))
				
				msg = "Processing chunk {} of {}".format(i + 1, total_chunks)
				self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Moving Data", tool="CSV Migrator", message=msg, total_rows=total_rows_written, timed=True)
				
				# Convert and Write
				data_to_write = self._convert_chunk_file(chunk_path)
				if data_to_write:
					total_rows_written += self._batchWrites(data_to_write, batch_size)
				else:
					self.logger.warn("No data to write for chunk: " + chunk_path)
				
				# Delete individual chunk file
				try:
					os.remove(chunk_path)
				except Exception as e:
					self.logger.warn("Could not remove chunk file {}: {}".format(chunk_path, str(e)))
			
			process_success = True

		except Exception as e:
			self.logger.error("!!! CRITICAL ERROR during processing: {} !!!".format(str(e)))
			self._sendSessionMessage(messageType="MigrationUpdate", status="Error", step="Failed", tool="CSV Migrator", message=str(e), total_rows=total_rows_written, timed=False)
			process_success = False

		finally:
			# --- Step 3: Cleanup ---
			if chunk_folder_path and os.path.exists(chunk_folder_path):
				try:
					for f in os.listdir(chunk_folder_path):
						try:
							os.remove(os.path.join(chunk_folder_path, f))
						except Exception:
							pass
					os.rmdir(chunk_folder_path)
				except Exception as e:
					self.logger.error("Could not fully clean up chunk directory {}: {}".format(chunk_folder_path, str(e)))

			# --- Step 4: Delete original file ---
			if process_success:
				if self.delete_source_file: # <--- Updated to use self.delete_source_file
					try:
						os.remove(self.source_filepath)
					except Exception as e:
						self.logger.error("FAILED to delete original file {}: {}".format(self.source_filepath, str(e)))
				
				self._sendSessionMessage(messageType="MigrationUpdate", status="Complete", step="Complete", tool="CSV Migrator" , message="CSV Migration Finished", total_rows=total_rows_written, timed=False)
				self._sendSessionMessage(messageType="CSVMigrationComplete", status="Complete", step="Complete", tool="CSV Migrator" , message="CSV Migration Finished", total_rows=total_rows_written, timed=False)
			else:
				self.logger.warn("FAILURE: Process failed. Original file was NOT deleted.")
				
		return total_rows_written
	
	# =============================================================================
	# INTERNAL HELPER FUNCTIONS
	# =============================================================================

	def _batchWrites(self, data, batchSize=1000):
		"""
		Writes a list of data to the historian in batches.
		Dynamically supports both Ignition 8.1 and 8.3+
		"""
		if self.is_v83_or_newer:
			formatted_path = "histprov:{}:/drv:{}:{}:/tag:{}".format(self.history_provider, self.gateway_name, self.tag_provider, self.tag_path)
		else:
			formatted_path = self.tag_path
		
		count = len(data)
		total_written = 0
		
		for i in range(0, count, batchSize):
			start = i
			end = min(i + batchSize, count)
			
			values, paths, timestamps, qualities = [], [], [], []
			
			for j in range(start, end):
				values.append(data[j]["value"] * 1.0)
				timestamps.append(data[j]["timestamp"])
				qualities.append(192) # Good_NonCascade
				paths.append(formatted_path)
			
			try:
				if self.is_v83_or_newer:
					system.historian.storeDataPoints(paths, values, timestamps, qualities)
				else:
					system.tag.storeTagHistory(self.history_provider, self.tag_provider, paths, values, qualities, timestamps)
					
				total_written += (end - start)
				
			except Exception as e:
				self.logger.error("Error writing batch to historian: {}".format(str(e)))
				raise e
				
		return total_written

			
	def _split_csv(self, source_filepath, result_file_prefix, rows_per_file):
		"""
		Splits a large CSV file into smaller files in a temp sub-folder.
		"""
		source_dir = os.path.dirname(source_filepath)
		dest_folder = os.path.join(source_dir, "temp_csv_chunks")
		created_chunk_files = [] 

		if not os.path.exists(dest_folder):
			os.makedirs(dest_folder)

		with open(source_filepath, 'rb') as source_file:
			reader = csv.reader(source_file)

			try:
				header = reader.next()
			except StopIteration:
				return [], dest_folder 

			file_number = 1
			row_counter = 0
			current_output_file = None
			current_writer = None

			for row in reader:
				if row_counter == 0 or row_counter >= rows_per_file:
					if current_output_file:
						current_output_file.close()
					filenameCSV="{}_{}.csv".format(result_file_prefix, file_number)
					output_filepath = os.path.join(dest_folder, filenameCSV)
					created_chunk_files.append(output_filepath)
					
					current_output_file = open(output_filepath, 'wb')
					current_writer = csv.writer(current_output_file)
					current_writer.writerow(header)
					
					row_counter = 0
					file_number += 1
					msg = "Chunk CSV Created: {}".format(filenameCSV)
					self._sendSessionMessage(messageType="MigrationUpdate", status="Running", step="Splitting Large CSV Into Chunks", tool="CSV Migrator" , message=msg, timed=True)
				current_writer.writerow(row)
				row_counter += 1

			if current_output_file:
				current_output_file.close()

		return created_chunk_files, dest_folder


	def _convert_chunk_file(self, chunk_filepath):
		"""
		Reads a single CSV chunk file and converts it into a list of data dictionaries.
		"""
		data_list = []
		
		with open(chunk_filepath, 'rb') as csv_file:
			try:
				reader = csv.DictReader(csv_file, delimiter=',')
				headers = reader.fieldnames
				
				if not headers or len(headers) < 3:
					 self.logger.error("Error: Chunk file {} must have at least 3 columns.".format(chunk_filepath))
					 return []
					 
				value_column_name = headers[2]
				
				for row in reader:
					try:
						date_str = row['DATE']
						time_str = row['TIME']
						
						# Apply the timezone offset passed into the class (e.g. "-0500")
						datetime_str = date_str + " " + time_str + " " + self.tz_value
						parsed_timestamp = system.date.parse(datetime_str, self.TIMESTAMP_FORMAT)
						value = float(row[value_column_name])
						
						data_list.append({
							"timestamp": parsed_timestamp,
							"value": value
						})
						
					except Exception as e:
						pass # Suppress individual row errors to match your existing logic flow
			
			except Exception as e:
				self.logger.error("An unexpected error occurred reading {}: {}".format(chunk_filepath, str(e)))
				raise e

		return data_list



#add system.tag.storeTagHistory for 8.1 and corresponding function for 8.3 system.historian.storeDataPoints
#also investigate system.tag.queryTagHistory
#test at scale
#ability to pause in the middle.
#additional information that gets sent to the session. progress, status, remaining est time. totol inserts, etc.

