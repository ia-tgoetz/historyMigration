import os
import csv
import io
import json
import math
#from com.inductiveautomation.ignition.common.model import DataPoint
logger=system.util.getLogger("csvToHistory")

def batchWrites(data,historian, tagProvider,gateway,tagPath,batchSize=10):
	
	historyPath="histprov:{}:/drv:{}:/prov:{}:/tag:{}".format(historian, gateway, tagProvider, tagPath)
	logger.info("HistoryPath: {}".format(historyPath))
	batches=[]
	count = len(data)
	batchNum=0
	# Loop from 0 to count, in steps of batchSize
	for i in range(0, count, batchSize):
		batchNum+=1
		start = i
		# Find the end of this batch, ensuring it doesn't go over the total count
		end = min(i + batchSize, count)
		values=[]
		paths = []
		timestamps = []
		qualities=[]
		datapoints=[]
		# Loop through the numbers in this specific batch
		for j in range(start, end):
			values.append(data[j]["value"]*1.0)
			timestamps.append(data[j]["timestamp"])
			qualities.append(192)
			paths.append(historyPath)
		system.historian.storeDataPoints(paths, values, timestamps, qualities)
		logger.info("{} records in batch {}".format(end-start, batchNum))
	return {"batches":batchNum, "records":end-start}

def formatConvertCSV():
	# --- Configuration ---
	# This format MUST match your CSV. Based on your image, it looks like:
	# 05/18/2011 11:50:00 AM  (Month/Day/Year Hour:Minute:Second AM/PM)
	# If your time is 24-hour, use "MM/dd/yyyy HH:mm:ss"
	TIMESTAMP_FORMAT = "M/d/yyyy H:mm:ss.SSS z"
	# --- Get File Content ---
	try:
		# Read the content of the uploaded file
		csv_string = event.file.getString("UTF-8")
	except Exception as e:
		logger.error("Error reading file: " + str(e))
		return
	
	# Use io.StringIO to treat the string as a file object
	csv_file = io.StringIO(csv_string)
	
	# Use csv.DictReader to read the CSV. This automatically uses the first row as keys.
	try:
		reader = csv.DictReader(csv_file, delimiter=',')
		
		# Get the header names from the file
		headers = reader.fieldnames
		
		# Check if we have at least 3 columns
		if not headers or len(headers) < 3:
			 logger.error("Error: CSV file must have at least 3 columns (DATE, TIME, VALUE).")
			 return
			 
		# Get the name of the third column (the value column)
		value_column_name = headers[2]
	
		# --- Process CSV ---
		data_list = []
		row_num = 1 # Start at 1 (for the header row)
		
		for row in reader:
			row_num += 1
			try:
				# 1. Get the date and time strings
				date_str = row['DATE']
				time_str = row['TIME']
				
				# 2. Combine them into one string
				datetime_str = date_str + " " + time_str + " UTC"
				
				# 3. Parse the combined string into a Java Date object
				parsed_timestamp = system.date.parse(datetime_str, TIMESTAMP_FORMAT)
				
				# 4. Convert the Date object to milliseconds since epoch (Unix time)
				#	This is the standard format for timestamps in JSON and JavaScript.
				timestamp_millis = system.date.toMillis(parsed_timestamp)
				
				# 5. Get the value and convert it to a float
				value = float(row[value_column_name])
				
				# 6. Add the data as a dictionary to our list
				data_list.append({
					"timestamp": timestamp_millis,
					"value": value
				})
				
			except Exception as e:
				# Log any errors encountered while processing a row
				logger.error("Error processing row %d: %s. Error: %s" % (row_num, str(row), str(e)))
	
		# --- Convert to JSON and Store ---
		if data_list:
			# Convert the Python list of dictionaries into a JSON string
			# The '2' argument adds indentation to make it human-readable (pretty-print)
			json_string = system.util.jsonEncode(data_list, 2)
			
			# Store the JSON string in the custom property
			self.view.custom.jsonDataString = data_list
			
			logger.info("Successfully parsed %d data rows into JSON." % len(data_list))
			
			# Uncomment this line if you want the file to be removed from the component after upload
			# self.props.clearFiles = True
			
		else:
			logger.warn("No valid data rows were found in the file.")
	
	except Exception as e:
		logger.error("An unexpected error occurred: " + str(e))
		


def split_csv(source_filepath, result_file_prefix, rows_per_file):
	
	"""
	Splits a large CSV file into smaller files in a destination folder.

	Args:
		source_filepath (str): Path to the large source CSV file.
		dest_folder (str): Path to the folder to store the split files.
		result_file_prefix (str): Prefix for the new file names (e.g., 'chunk_').
		rows_per_file (int): The maximum number of rows in each smaller file.
	"""
	dest_folder="{}/SplitFiles".format(source_filepath)
	# Create destination folder if it doesn't exist
	if not os.path.exists(dest_folder):
		os.makedirs(dest_folder)
		logger.info("Created destination folder: " + dest_folder)

	# Open the source file for reading
	# NOTE: Use 'rb' (read binary) mode in Python 2.7 for csv
	with open(source_filepath, 'rb') as source_file:
		reader = csv.reader(source_file)

		try:
			# Read the header row
			header = reader.next() # .next() is the Python 2 way
		except StopIteration:
			logger.info("File is empty.")
			return # Nothing to split

		file_number = 1
		row_counter = 0
		current_output_file = None
		current_writer = None

		for row in reader:
			# If we've hit the row limit or this is the first row,
			# we need to start a new file.
			if row_counter == 0 or row_counter >= rows_per_file:
				
				# Close the previous file if it's open
				if current_output_file:
					current_output_file.close()
					logger.info("Finished writing file: " + output_filename)
				
				# Create a new file name
				output_filename = "{}_{}.csv".format(result_file_prefix, file_number)
				output_filepath = os.path.join(dest_folder, output_filename)
				
				logger.info("Creating new file: " + output_filepath)

				# Open the new file for writing
				# NOTE: Use 'wb' (write binary) mode in Python 2.7 for csv
				current_output_file = open(output_filepath, 'wb')
				current_writer = csv.writer(current_output_file)
				
				# Write the header to the new file
				current_writer.writerow(header)
				
				# Reset counters
				row_counter = 0
				file_number += 1

			# Write the current row to the new file
			current_writer.writerow(row)
			row_counter += 1

		# Close the last file after the loop finishes
		if current_output_file:
			current_output_file.close()
			logger.info("Finished writing file: " + output_filename)

	logger.info("All done. Successfully split the file into {} chunks.".format(file_number - 1))

