histProvidePath83="./data/config/resources/{}/com.inductiveautomation.historian/historian-provider"
STATELIST=["Not Started","Queued (Waiting to start)","Running","Finished (Success)","Error / Timeout"]
import os  # Import the os module for file system operations
import json
import shutil
from com.inductiveautomation.ignition.gateway import IgnitionGateway
from java.util.concurrent import TimeUnit, TimeoutException


def listAllFolders(folder="./data"):
	projectParentFolder = folder #str(context.systemManager.dataDir.absoluteFile).replace('\\','/')
	# Get all items, then filter for only directories
	try:
		all_items = os.listdir(projectParentFolder)
		folders_only = [d for d in all_items if os.path.isdir(os.path.join(projectParentFolder, d))]
	except:
		folders_only = []
	return folders_only
	
def listAllFileStructure(folder="./data"):
	folder_structure = []
	for root, dirs, files in os.walk(folder):
		# 'root' is the current folder path
		# 'dirs' is a list of subfolders in that root
		# 'files' is a list of files in that root
		folder_structure.append("Folder: %s contains %d files" % (root, len(files)))
	return folder_structure

def listAllFiles(folder="./data", fileFilter=""):
	projectParentFolder = folder
	all_contents = os.listdir(projectParentFolder)
	
	# Filter for files AND check if they end with the specified string
	files_only = [
		f for f in all_contents 
		if os.path.isfile(os.path.join(projectParentFolder, f)) 
		and f.endswith(fileFilter)
	]
	
	return files_only
	
def get83HistoryProviderStatus(provider):
	mode = system.tag.readBlocking(["[System]Gateway/DeploymentMode"])[0].value
	if not mode:
		mode = "core"
	histProvidePath83Temp=histProvidePath83.format(mode)
	path="{}/{}/resource.json".format(histProvidePath83Temp,provider)
	return json.loads(system.file.readFileAsString(path))

def getHistoryProviderType(provider):
	gatewayVersion=str(system.util.getVersion())[:3]
	if gatewayVersion=="8.3":
		mode = system.tag.readBlocking(["[System]Gateway/DeploymentMode"])[0].value
		if not mode:
			mode = "core"
		histProvidePath83Temp=histProvidePath83.format(mode)
		path="{}/{}/config.json".format(histProvidePath83Temp,provider)
		return str(json.loads(system.file.readFileAsString(path))['profile']['type']).replace("Historian","").upper()
	elif gatewayVersion=="8.1":
		return "SQL"
	else:
		return False

def get83HistoryProviders(enabled=True, asDict=True, isCore=True, isSQL=True, addEmpty=True):
	mode = system.tag.readBlocking(["[System]Gateway/DeploymentMode"])[0].value
	if not mode:
		mode = "core"
	histProvidePath83Temp=histProvidePath83.format(mode)
	providersData=listAllFolders(folder=histProvidePath83Temp)
	providers=[]
	if asDict:
		if addEmpty: providers.append({"label": "", "value": "", "isDisabled": False})
		for provider in providersData:
			provEnabled=exchange.historyMigration.FileSystem.get83HistoryProviderStatus(provider)['attributes']['enabled']
			providerType=str(exchange.historyMigration.FileSystem.getHistoryProviderType(provider))
			if (isCore and providerType=="CORE") or (isSQL and providerType=="SQL"):
				label='{} ({})'.format(provider,providerType)
				isDisabled=False
				if not provEnabled:
					label="{} (DISABLED)".format(provider)
					isDisabled=True
				if providerType=="CORE":
					providerName=provider
				else:
					providerName=exchange.historyMigration.FileSystem.getProviderDb(histProvidePath83Temp+"/"+provider)
				providers.append({"label": label, "value": providerName, "isDisabled":isDisabled})
		sortedProviders = sorted(list(providers), key=lambda item: (
			0 if item.get("value") == "" else 1,		 # Priority 1: Blanks go to the top (0)
			1 if item.get("isDisabled", False) else 0,   # Priority 2: Disabled go to the bottom (1)
			str(item.get("label", "")).lower()		   # Priority 3: Alphabetize the rest
		))
		providers=sortedProviders
	else:
		if addEmpty: providers.append("")
		if enabled:
			for provider in providersData:
				if exchange.historyMigration.FileSystem.get83HistoryProviderStatus(provider)['attributes']['enabled']:
					providers.append(provider)
		else: 
			for provider in providersData:
				providers.append(provider)
	return providers
	
def get81HistoryProviders(enabled=True, asDict=False, addEmpty=True):
	def getHistoryProvidersAsJson():
		from com.inductiveautomation.ignition.gateway import IgnitionGateway
		from java.lang import Exception as JavaException
		
		context = IgnitionGateway.get()
		local_db = context.getLocalDBInterface()
		conn = local_db.getConnection()
		
		history_provider_list = []
		
		try:
			stmt = conn.createStatement()
			
			# Querying the exact table from your screenshot
			rs = stmt.executeQuery("SELECT * FROM TAGHISTORYPROVIDEREP")
			meta = rs.getMetaData()
			col_count = meta.getColumnCount()
			
			while rs.next():
				provider_dict = {}
				
				# Dynamically grab all columns
				for i in range(1, col_count + 1):
					col_name = meta.getColumnName(i).upper()
					val = rs.getObject(i)
					provider_dict[col_name] = val
				
				# Ignition SQLite usually stores booleans as 1 or 0
				is_enabled = bool(provider_dict.get('ENABLED', 0))
				providerName=provider_dict.get('NAME', '')
				if providerName!="Wamp237":
					history_provider_list.append({
						"providerId": provider_dict.get('TAGHISTORYPROVIDEREP_ID'),
						"providerName": provider_dict.get('NAME', ''),
						"enabled": is_enabled,
						"providerType": provider_dict.get('TYPE', ''),
						"description": provider_dict.get('DESCRIPTION', ''),
						"rawProps": provider_dict # Keeps all original DB columns just in case
					})
				
			rs.close()
			return history_provider_list
			
		except JavaException as je:
			return "Java Export failed: " + str(je)
		except Exception as e:
			return "Python Export failed: " + str(e)
			
		finally:
			if conn is not None:
				conn.close()
	providersData=getHistoryProvidersAsJson()

	providers=[]
	if asDict:
		if addEmpty: providers.append({"label": "", "value": "", "isDisabled": False})
		for provider in providersData:
			provEnabled=provider['enabled']
			providerName=provider=provider['providerName']
			label=providerName
			isDisabled=False
			if not provEnabled:
				label+=" (Disabled)"
				isDisabled=True
			providers.append({"label": label, "value":providerName, "isDisabled":isDisabled})
		
		sortedProviders = sorted(list(providers), key=lambda item: (
					0 if item.get("value") == "" else 1,		 # Priority 1: Blanks go to the top (0)
					1 if item.get("isDisabled", False) else 0,   # Priority 2: Disabled go to the bottom (1)
					str(item.get("label", "")).lower()		   # Priority 3: Alphabetize the rest
				))
		providers=sortedProviders
	else:
		if addEmpty: providers.append("")
		if enabled:
			for provider in providersData:
				provEnabled=provider['enabled']
				providerName=provider=provider['providerName']
				if provEnabled:
					providers.append(providerName)
		else: 
			for provider in providersData:
				providerName=provider=provider['providerName']
				providers.append(providerName)
	return providers
	
def getHistoryProviders(enabled=True, asDict=False, isCore=True, isSQL=True, addEmpty=True):
	version=str(system.util.getVersion())[:3]
	if version=='8.1':
		providers=get81HistoryProviders(enabled, asDict, addEmpty)
	elif version=='8.3':
		providers=get83HistoryProviders(enabled, asDict, isCore, isSQL, addEmpty)
	else:
		providers=[]
	return providers



def getTagProviders():
	browse=system.tag.browse()
	providers = sorted([str(prov['fullPath']) for prov in browse])
	return providers
	
from com.inductiveautomation.ignition.gateway import IgnitionGateway
from java.util.concurrent import TimeUnit, TimeoutException

STATELIST=["Not Started","Queued (Waiting to start)","Running","Finished (Success)","Error / Timeout"]

def scanFileSystem(scanConfigs=True, scanProjects=True, statusText=False):
	"""
	Forces the Ignition Gateway to scan the file system.
	State Mapping:
	0 = Not Started
	1 = Queued (Waiting to start)
	2 = Running
	3 = Finished (Success)
	4 = Error / Timeout
	"""
	context = IgnitionGateway.get()
	global_dict = system.util.getGlobals()

	status_codes = {"ConfigScan": {"code":0}, "ProjectScan": {"code":0}}
	
	# --- PRE-SCAN SETUP ---
	if scanConfigs:
		existing_config = global_dict.get("ConfigScanTask")
		if not (hasattr(existing_config, 'isDone') and not existing_config.isDone()):
			global_dict["ConfigScanTask"] = "QUEUED"
			
	if scanProjects:
		existing_project = global_dict.get("ProjectScanTask")
		if not (hasattr(existing_project, 'isDone') and not existing_project.isDone()):
			global_dict["ProjectScanTask"] = "QUEUED"

	# --- 1. Handle the Gateway Configuration scan (data/config) ---
	if scanConfigs:
		try:
			if global_dict.get("ConfigScanTask") == "QUEUED":
				config_future = context.getConfigurationManager().requestScan()
				global_dict["ConfigScanTask"] = config_future
			else:
				config_future = global_dict.get("ConfigScanTask")
			# Block the script until the scan finishes
			config_future.get(15, TimeUnit.SECONDS)
			status_codes["ConfigScan"]["code"] = 3  # 3 = Finished
			status_codes["ConfigScan"]["status"] = STATELIST[3]
		except TimeoutException:
			status_codes["ConfigScan"]["code"] = 4  # 4 = Error/Timeout
			status_codes["ConfigScan"]["status"] = STATELIST[4]
		except Exception as e:
			status_codes["ConfigScan"]["code"] = 4  # 4 = Error/Timeout
			status_codes["ConfigScan"]["status"] = STATELIST[4]
			
	# --- 2. Handle the Project Files scan (data/projects) ---
	if scanProjects:
		try:
			if global_dict.get("ProjectScanTask") == "QUEUED":
				project_future = context.getProjectManager().requestScan()
				global_dict["ProjectScanTask"] = project_future
			else:
				project_future = global_dict.get("ProjectScanTask")
			# Block the script until the scan finishes
			project_future.get(15, TimeUnit.SECONDS)
			status_codes["ProjectScan"]["code"] = 3  # 3 = Finished
			status_codes["ProjectScan"]["status"] = STATELIST[3]
		except TimeoutException:
			status_codes["ProjectScan"]["code"] = 4  # 4 = Error/Timeout
			status_codes["ProjectScan"]["status"] = STATELIST[4]
		except Exception as e:
			status_codes["ProjectScan"]["code"] = 4  # 4 = Error/Timeout
			status_codes["ProjectScan"]["status"] = STATELIST[4]

	# --- RETURN LOGIC ---
	return status_codes

def checkScanStatus(scanConfigs=True, scanProjects=True, statusText=False):
	"""
	Retrieves the stored objects from globals for the specified scans.
	State Mapping:
	0 = Not Started
	1 = Queued (Waiting to start)
	2 = Running
	3 = Finished (Success)
	4 = Error / Timeout
	"""
	global_dict = system.util.getGlobals()
	def get_status(task_name, display_name):
		task = global_dict.get(task_name)
		
		# Returns a tuple: (Text String, Integer Code)
		if task is None:
			return display_name + ": Not started yet.", 0
		elif task == "QUEUED":
			return display_name + ": QUEUED (Waiting to start...)", 1
		elif hasattr(task, 'isDone'):
			if not task.isDone():
				return display_name + ": RUNNING...", 2
			elif task.isCompletedExceptionally():
				return display_name + ": ERROR (Finished with exceptions).", 4
			else:
				return display_name + ": FINISHED.", 3
		else:
			return display_name + ": UNKNOWN STATE.", 4
			
	# Lists/Dicts to hold only the requested returns
	texts = []
	ints = {"ConfigScan": {"code":0}, "ProjectScan": {"code":0}}

	# Check Config Scan Status if requested
	if scanConfigs:
		config_text, config_int = get_status("ConfigScanTask", "Config Scan")
		texts.append(config_text)
		ints["ConfigScan"]["code"] = config_int
		ints["ConfigScan"]["status"] = STATELIST[config_int]
		
	# Check Project Scan Status if requested
	if scanProjects:
		project_text, project_int = get_status("ProjectScanTask", "Project Scan")
		texts.append(project_text)
		ints["ProjectScan"]["code"] = project_int
		ints["ProjectScan"]["status"] = STATELIST[project_int]
	# --- RETURN LOGIC ---
	return ints
	
def getProviderDb(path):
	'''
	Takes in the path to the historical provider folder, and reads the config.json file to find what db that provider is using
	params:
	string path - relative path to historical provider folder in install directory
	'''
	
	contentString = system.file.readFileAsString(path + "/config.json")
	contentJson = system.util.jsonDecode(contentString) 

	db = contentJson["settings"].get("database",None)

	return db






