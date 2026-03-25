histProvidePath83=".data\configs\resources\core\com.inductiveautomation.historian\historian-provider"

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


def get83HistoryProviders():
	return listAllFolders(folder=histProvidePath83)
	
def get81HistoryProviders():
	from com.inductiveautomation.ignition.gateway import IgnitionGateway
	
	# Get the context
	context = IgnitionGateway.get()
	
	# If context.getHistoryManager() fails, use the 'getModuleContext()' 
	# or check the attribute directly. In 8.1+, it is typically:
	history_manager = context.getHistoryManager()
	
	# Based on the Javadoc link you sent:
	# Pass 'None' to get ALL stores/providers
	all_providers = history_manager.getStores(None)
	
	return all_providers

def getHistoryProviders():
	version=str(system.util.getVersion())[:3]
	if version=='8.1':
		return get81HistoryProviders()
	elif verions=='8.3':
		return get83HistoryProviders()
	else:
		return []
		
def getTagProviders():
	browse=system.tag.browse()
	providers = sorted([str(prov['fullPath']) for prov in browse])
	return providers