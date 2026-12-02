"""Gateway file-system browsing for the CSV import file picker.

Historian providers, connections and tag providers moved to
exchange.historyMigration.gatewayConfig (system.config based).
"""
import os


def listAllFolders(folder="./data"):
	"""Return the names of the sub-folders of a gateway folder, or [] if it cannot be read."""
	try:
		return [name for name in os.listdir(folder) if os.path.isdir(os.path.join(folder, name))]
	except (OSError, IOError):
		return []


def listAllFiles(folder="./data", fileFilter=""):
	"""Return the names of the files in a gateway folder whose names end with fileFilter."""
	try:
		return [name for name in os.listdir(folder) if os.path.isfile(os.path.join(folder, name)) and name.endswith(fileFilter)]
	except (OSError, IOError):
		return []
