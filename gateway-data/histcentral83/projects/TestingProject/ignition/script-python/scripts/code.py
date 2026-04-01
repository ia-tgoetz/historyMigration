histProvidePath83="./data/config/resources/core/com.inductiveautomation.historian/historian-provider"
STATELIST=["Not Started","Queued (Waiting to start)","Running","Finished (Success)","Error / Timeout"]
import os  # Import the os module for file system operations
import json
import shutil
from com.inductiveautomation.ignition.gateway import IgnitionGateway
from java.util.concurrent import TimeUnit, TimeoutException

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
	path="{}/{}/config.json".format(histProvidePath83,provider)
	return str(json.loads(system.file.readFileAsString(path))['profile']['type']).replace("Historian","").upper()

def get83HistoryProviders(enabled=True, asDict=True, isCore=True, isSQL=True, addEmpty=True):
	providersData=listAllFolders(folder=histProvidePath83)
	providers=[]
	if asDict:
		if addEmpty: providers.append({"label": "", "value": "", "isDisabled": False})
		for provider in providersData:
			provEnabled=get83HistoryProviderStatus(provider)['attributes']['enabled']
			providerType=str(getHistoryProviderType(provider))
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
				if get83HistoryProviderStatus(provider)['attributes']['enabled']:
					providers.append(provider)
		else: 
			for provider in providersData:
				providers.append(provider)
	return providers