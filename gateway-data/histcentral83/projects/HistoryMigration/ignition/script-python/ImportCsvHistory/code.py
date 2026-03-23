# --- Imports ---
import os
import csv
import system

# --- Logger ---
logger = system.util.getLogger("csvToHistory")

# --- Constants ---
# This format MUST match your CSV.
TIMESTAMP_FORMAT = "M/d/yyyy H:mm:ss.SSS z"


def process_large_csv_import(source_filepath, history_provider, tag_provider, tag_path, gateway_name, selected_tz_value="+0000", delete_source_file=False, rows_per_file=100000, batch_size=1000):
	"""
	Main orchestrator function.
	Splits a large CSV, processes each chunk, writes to historian (8.1 or 8.3), and cleans up.
	
	Args:
		source_filepath (str): The full, absolute path to the large CSV file.
		history_provider (str): Name of the historian provider (e.g., "MSSQL").
		tag_provider (str): Name of the tag provider (e.g., "default").
		tag_path (str): The base tag path to write history to (e.g., "Motor/Amps").
		rows_per_file (int): Number of data rows to put in each chunk file.
		batch_size (int): Number of records to write to the historian at a time.
	"""
	logger.trace("Starting processing for: " + source_filepath)
	
	chunk_files = []
	chunk_folder_path = ""
	process_success = False 
	
	try:
		# --- Step 1: Split the file ---
		file_prefix = os.path.basename(source_filepath).split('.')[0] + "_chunk"
		logger.info("Splitting file into chunks with prefix '{}'".format(file_prefix))
		
		chunk_files, chunk_folder_path = _split_csv(source_filepath, file_prefix, rows_per_file)
		
		if not chunk_files:
			logger.warn("No chunk files were created. Source file might be empty or header-only.")
			process_success = True 
			return 

		# --- Step 2: Process each chunk ---
		total_chunks = len(chunk_files)
		for i, chunk_path in enumerate(chunk_files):
			logger.info("--- Processing chunk {} of {} ---".format(i + 1, total_chunks))
			
			# --- Step 2a: Convert ---
			logger.info("Converting: " + chunk_path)
			data_to_write = _convert_chunk_file(chunk_path, selected_tz_value)

			# --- Step 2b: Write ---
			if data_to_write:
				logger.trace("Writing {} records to historian...".format(len(data_to_write)))
				_batchWrites(data_to_write, history_provider, tag_provider, tag_path, gateway_name, batch_size)
			else:
				logger.warn("No data to write for chunk: " + chunk_path)
			
			# --- Step 2c: Delete individual chunk file ---
			try:
				os.remove(chunk_path)
				logger.info("Removed processed chunk: " + chunk_path)
			except Exception as e:
				logger.warn("Could not remove chunk file {}: {}".format(chunk_path, str(e)))
		
		process_success = True
		logger.info("--- All chunks processed successfully. ---")

	except Exception as e:
		logger.error("!!! CRITICAL ERROR during processing: {} !!!".format(str(e)))
		logger.error("Process will be aborted. Original file will NOT be deleted.")
		process_success = False

	finally:
		# --- Step 3: Cleanup ---
		logger.info("--- Starting cleanup phase. ---")
		
		if chunk_folder_path and os.path.exists(chunk_folder_path):
			try:
				for f in os.listdir(chunk_folder_path):
					leftover_file = os.path.join(chunk_folder_path, f)
					try:
						os.remove(leftover_file)
					except Exception as e_inner:
						pass
				os.rmdir(chunk_folder_path)
				logger.info("Removed chunk directory: " + chunk_folder_path)
			except Exception as e:
				logger.error("Could not fully clean up chunk directory {}: {}".format(chunk_folder_path, str(e)))

		# --- Step 4: Delete original file (ONLY if successful) ---
		if process_success:
			if delete_source_file:
				try:
					os.remove(source_filepath)
					logger.info("SUCCESS: Process complete. Original file deleted: " + source_filepath)
				except Exception as e:
					logger.error("Process was successful, but FAILED to delete original file {}: {}".format(source_filepath, str(e)))
			else:
					logger.info("SUCCESS: Process complete. Original file retained: " + source_filepath)
		else:
			logger.warn("FAILURE: Process failed. Original file was NOT deleted: " + source_filepath)
			
	return process_success


# =============================================================================
# INTERNAL HELPER FUNCTIONS
# =============================================================================

def _batchWrites(data, history_provider, tag_provider, tag_path, gateway_name, batchSize=10):
	"""
	Writes a list of data to the historian in batches.
	Dynamically supports both Ignition 8.1 and 8.3+
	"""
	# 1. Determine Ignition Version
	version_prefix = str(system.util.getVersion())[:3]
	
	# Now version_prefix is exactly "8.1" or "8.3"
	is_v83_or_newer = version_prefix in ("8.3", "8.4")

	# 2. Construct the proper path format based on version
	if is_v83_or_newer:
		formatted_path = "histprov:{}:/drv:{}:{}:/tag:{}".format(history_provider, gateway_name, tag_provider, tag_path)
	else:
		formatted_path = tag_path

	logger.debug("Writing to formatted path: {}".format(formatted_path))
	
	count = len(data)
	batchNum = 0
	total_written = 0
	
	for i in range(0, count, batchSize):
		batchNum += 1
		start = i
		end = min(i + batchSize, count)
		
		values = []
		paths = []
		timestamps = []
		qualities = []
		
		for j in range(start, end):
			values.append(data[j]["value"] * 1.0)
			timestamps.append(data[j]["timestamp"])
			qualities.append(192) # 192 = Good_NonCascade
			paths.append(formatted_path)
		
		try:
			# 3. Route to the correct system function
			if is_v83_or_newer:
				# 8.3 Syntax
				system.historian.storeDataPoints(paths, values, timestamps, qualities)
			else:
				# 8.1 Syntax (Note the different argument order: values, qualities, timestamps)
				system.tag.storeTagHistory(history_provider, tag_provider, paths, values, qualities, timestamps)
				
			records_in_batch = end - start
			total_written += records_in_batch
			logger.trace("Wrote {} records in batch {}".format(records_in_batch, batchNum))
			
		except Exception as e:
			logger.error("Error writing batch {} to historian: {}".format(batchNum, str(e)))
			raise e
			
	return {"batches": batchNum, "records": total_written}

		
def _split_csv(source_filepath, result_file_prefix, rows_per_file):
	"""
	Splits a large CSV file into smaller files in a temp sub-folder.
	"""
	source_dir = os.path.dirname(source_filepath)
	dest_folder = os.path.join(source_dir, "temp_csv_chunks")
	created_chunk_files = [] 

	if not os.path.exists(dest_folder):
		os.makedirs(dest_folder)
		logger.info("Created destination folder: " + dest_folder)

	# Use 'rb' for Python 2.7
	with open(source_filepath, 'rb') as source_file:
		reader = csv.reader(source_file)

		try:
			header = reader.next()
		except StopIteration:
			logger.warn("File is empty: " + source_filepath)
			return [], dest_folder 

		file_number = 1
		row_counter = 0
		current_output_file = None
		current_writer = None
		output_filepath = "" 

		for row in reader:
			if row_counter == 0 or row_counter >= rows_per_file:
				if current_output_file:
					current_output_file.close()
				
				output_filename = "{}_{}.csv".format(result_file_prefix, file_number)
				output_filepath = os.path.join(dest_folder, output_filename)
				created_chunk_files.append(output_filepath)
				
				# Use 'wb' for Python 2.7
				current_output_file = open(output_filepath, 'wb')
				current_writer = csv.writer(current_output_file)
				current_writer.writerow(header)
				
				row_counter = 0
				file_number += 1

			current_writer.writerow(row)
			row_counter += 1

		if current_output_file:
			current_output_file.close()

	logger.info("Successfully split the file into {} chunks.".format(file_number - 1))
	return created_chunk_files, dest_folder


def _convert_chunk_file(chunk_filepath, selected_tz_value="+0000"):
	"""
	Reads a single CSV chunk file and converts it into a list of data dictionaries.
	"""
	data_list = []
	
	with open(chunk_filepath, 'rb') as csv_file:
		try:
			reader = csv.DictReader(csv_file, delimiter=',')
			headers = reader.fieldnames
			
			if not headers or len(headers) < 3:
				 logger.error("Error: Chunk file {} must have at least 3 columns.".format(chunk_filepath))
				 return []
				 
			value_column_name = headers[2]
			row_num = 1 
			
			for row in reader:
				row_num += 1
				try:
					# Assuming 'selected_tz_value' comes from your dropdown component (e.g., "-0500")
					selected_tz_value = event.source.parent.getComponent('Dropdown').selectedValue 
					
					date_str = row['DATE']
					time_str = row['TIME']
					
					# Result looks like: "2/20/2026 06:48:05.000 -0500"
					datetime_str = date_str + " " + time_str + " " + selected_tz_value
										
					# Ignition will parse this safely without any abbreviation guessing games
					parsed_timestamp = system.date.parse(datetime_str, TIMESTAMP_FORMAT)
					
					value = float(row[value_column_name])
					
					data_list.append({
						"timestamp": parsed_timestamp,
						"value": value
					})
					
				except Exception as e:
					logger.warn("Error processing row %d in %s. Error: %s" % (row_num, chunk_filepath, str(e)))
		
		except Exception as e:
			logger.error("An unexpected error occurred reading {}: {}".format(chunk_filepath, str(e)))
			raise e

	logger.info("Successfully parsed %d data rows from %s." % (len(data_list), chunk_filepath))
	return data_list