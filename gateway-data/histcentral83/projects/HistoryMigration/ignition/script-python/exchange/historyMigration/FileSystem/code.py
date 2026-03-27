histProvidePath83="./data/config/resources/core/com.inductiveautomation.historian/historian-provider"

import os  # Import the os module for file system operations
import json
import shutil

def listAllFolders(folder="./data"):
	projectParentFolder = folder #str(context.systemManager.dataDir.absoluteFile).replace('\\','/')
	# Get all items, then filter for only directories
	all_items = os.listdir(projectParentFolder)
	folders_only = [d for d in all_items if os.path.isdir(os.path.join(projectParentFolder, d))]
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
	path="{}/{}/resource.json".format(histProvidePath83,provider)
	return json.loads(system.file.readFileAsString(path))

def getHistoryProviderType(provider):
	if str(system.util.getVersion())[:3]=="8.3":
		path="{}/{}/config.json".format(histProvidePath83,provider)
		return json.loads(system.file.readFileAsString(path))['profile']['type']
	else:
		return False

def get83HistoryProviders(enabled=True, asDict=True, isCore=True, isSQL=True, addEmpty=True):
	providersData=listAllFolders(folder=histProvidePath83)
	providers=[]
	if asDict:
		if addEmpty: providers.append({"label": "", "value": "", "isDisabled": False})
		for provider in providersData:
			provEnabled=exchange.historyMigration.FileSystem.get83HistoryProviderStatus(provider)['attributes']['enabled']
			providerType=str(exchange.historyMigration.FileSystem.getHistoryProviderType(provider).replace("Historian","")).upper()
			if (isCore and providerType=="CORE") or (isSQL and providerType=="SQL"):
				label='{} ({})'.format(provider,providerType)
				isDisabled=False
				if not provEnabled:
					label="{} (DISABLED)".format(provider)
					isDisabled=True
				providers.append({"label": label, "value":provider, "isDisabled":isDisabled})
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
	
