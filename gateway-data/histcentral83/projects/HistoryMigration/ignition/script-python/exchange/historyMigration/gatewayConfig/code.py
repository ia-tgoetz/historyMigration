"""Gateway configuration helpers for the History Migration suite.

Reads historian providers, database connections and tag providers through the
system.config.* API (Ignition 8.3.8+). system.config resolves the effective resource
across the external / mode / core collections, so these helpers work in every
deployment mode, unlike reading config files from disk.
"""
logger = system.util.getLogger("exchange.historyMigration.script.gatewayConfig.GatewayConfig")

HISTORIAN_MODULE = "com.inductiveautomation.historian"
HISTORIAN_TYPE = "historian-provider"
PLATFORM_MODULE = "ignition"
CONNECTION_TYPE = "database-connection"
DRIVER_TYPE = "database-driver"
MINIMUM_VERSION = "8.3.8"

# Translator name (DatabaseVendor) -> dialect key used to pick dialect-specific named queries
TRANSLATOR_DIALECTS = {
	"MSSQL": "mssql",
	"POSTGRES": "postgresql",
	"MYSQL": "mysql",
	"SQLITE": "sqlite",
	"ORACLE": "oracle",
}
DIALECT_NAMES = {
	"mssql": "SQL Server",
	"postgresql": "PostgreSQL",
	"mysql": "MySQL",
	"mariadb": "MariaDB",
	"sqlite": "SQLite",
	"oracle": "Oracle",
	"generic": "other database",
}
# The SQL tools (Internal, Cross-DB, SQL to Historian) read and write historian tables directly
SQL_TOOL_UNSUPPORTED_DIALECTS = ("oracle",)


def checkVersion():
	"""Report whether this gateway has the APIs the suite needs.

	Uses feature detection rather than parsing the version string, so it keeps working on
	8.4 and 2027.x.

	Returns:
		dict: {"ok": bool, "version": str, "message": str}.
	"""
	version = str(system.util.getVersion())
	missing = []
	if not hasattr(system, "config"):
		missing.append("system.config")
	if not hasattr(system, "historian"):
		missing.append("system.historian")
	if missing:
		message = "Ignition %s or newer is required (missing %s). This gateway is %s. Please upgrade." % (
			MINIMUM_VERSION, ", ".join(missing), version)
		return {"ok": False, "version": version, "message": message}
	return {"ok": True, "version": version, "message": "Gateway %s is supported." % version}


def _getResource(moduleId, typeId, name):
	"""Return one config resource, or None when it does not exist.

	system.config.getResource raises ValueError for a missing resource.
	"""
	if not name:
		return None
	try:
		return system.config.getResource(moduleId=moduleId, typeId=typeId, name=name)
	except ValueError:
		return None


def _describeHistoryProvider(resource):
	"""Flatten a historian-provider PyResource into a plain dict."""
	config = resource.getConfig() or {}
	profileType = (config.get("profile") or {}).get("type") or ""
	settings = config.get("settings") or {}
	partition = settings.get("partition") or {}
	name = resource.getName()
	providerType = "CORE" if profileType == "CoreHistorian" else ("SQL" if profileType == "SqlHistorian" else profileType.upper())
	description = {
		"name": name,
		"type": providerType,
		"profileType": profileType,
		"enabled": bool(resource.isEnabled()),
		"database": None,
		"partitioned": None,
		"partitionSize": None,
		"partitionUnits": None,
		"preprocessed": None,
		"preprocessedWindowSeconds": None,
	}
	if providerType == "SQL":
		# A blank datasource falls back to the provider name (SqlHistorianExtensionPoint)
		description["database"] = settings.get("database") or name
		description["partitioned"] = bool(partition.get("enabled", True))
		description["partitionSize"] = partition.get("size", 1)
		description["partitionUnits"] = partition.get("sizeUnits", "MONTH")
		description["preprocessed"] = bool(partition.get("optimized", False))
		description["preprocessedWindowSeconds"] = partition.get("optimizedWindowSeconds", 60)
	return description


def getHistoryProviders(includeDisabled=True, providerTypes=("SQL", "CORE")):
	"""List the gateway's historian providers.

	Args:
		includeDisabled (bool): Include providers whose resource is disabled.
		providerTypes (tuple): Provider types to include ("SQL", "CORE").

	Returns:
		list: One dict per provider with name, type, enabled, database (SQL only) and
		partition settings. Sorted by name.
	"""
	providers = []
	for resource in system.config.getResources(moduleId=HISTORIAN_MODULE, typeId=HISTORIAN_TYPE):
		description = _describeHistoryProvider(resource)
		if description["type"] not in providerTypes:
			continue
		if not includeDisabled and not description["enabled"]:
			continue
		providers.append(description)
	return sorted(providers, key=lambda item: item["name"].lower())


def getHistoryProvider(name):
	"""Return one historian provider description, or None if it does not exist."""
	resource = _getResource(HISTORIAN_MODULE, HISTORIAN_TYPE, name)
	if resource is None:
		return None
	return _describeHistoryProvider(resource)


def getHistoryProviderOptions(includeDisabled=True, providerTypes=("SQL", "CORE"), addEmpty=False):
	"""Return historian providers shaped as Perspective dropdown options.

	The option value is always the provider name. The backing database connection is a
	separate key, so a provider and its connection may have different names.

	Args:
		includeDisabled (bool): Include disabled providers (shown greyed out).
		providerTypes (tuple): Provider types to include ("SQL", "CORE").
		addEmpty (bool): Prepend an empty option.

	Returns:
		list: Dicts with value, label, isDisabled, type and database.
	"""
	options = []
	if addEmpty:
		options.append({"value": "", "label": "", "isDisabled": False, "type": None, "database": None})
	for provider in getHistoryProviders(includeDisabled, providerTypes):
		label = "%s (%s)" % (provider["name"], provider["type"])
		if provider["type"] == "SQL" and provider["database"] != provider["name"]:
			label = "%s (SQL -> %s)" % (provider["name"], provider["database"])
		if not provider["enabled"]:
			label += " (DISABLED)"
		options.append({
			"value": provider["name"],
			"label": label,
			"isDisabled": not provider["enabled"],
			"type": provider["type"],
			"database": provider["database"],
		})
	return options


def getHistoryProviderType(name):
	"""Return "SQL", "CORE" or None for a historian provider name."""
	provider = getHistoryProvider(name)
	return provider["type"] if provider else None


def getDatabaseForProvider(name):
	"""Return the database connection behind a SQL historian provider, or None.

	Public API for scripts and the live test harness (the views do not call it).
	"""
	provider = getHistoryProvider(name)
	if provider is None or provider["type"] != "SQL":
		return None
	return provider["database"]


def getProvidersForDatabase(connectionName):
	"""Return the names of SQL historian providers that store into a connection."""
	return [p["name"] for p in getHistoryProviders(True, ("SQL",)) if p["database"] == connectionName]


def setHistoryProviderEnabled(name, enabled):
	"""Enable or disable a historian provider through system.config.

	Public API for scripts (for example to switch test providers on and off); the views do not call it.

	Args:
		name (str): Historian provider name.
		enabled (bool): Desired state.

	Returns:
		bool: True when the resource was changed, False when it was already in that state.

	Raises:
		ValueError: If the provider does not exist.
	"""
	resource = _getResource(HISTORIAN_MODULE, HISTORIAN_TYPE, name)
	if resource is None:
		raise ValueError("Historian provider '%s' does not exist." % name)
	if bool(resource.isEnabled()) == bool(enabled):
		return False
	system.config.replace(
		moduleId=HISTORIAN_MODULE,
		typeId=HISTORIAN_TYPE,
		name=name,
		config=resource.getConfig(),
		enabled=bool(enabled),
		signature=resource.getSignature(),
	)
	logger.info("Historian provider '%s' set to %s." % (name, "enabled" if enabled else "disabled"))
	return True


def _waitForScan(future, timeoutSec):
	"""Wait for one gateway scan future and describe how it ended.

	Args:
		future (CompletableFuture): The future returned by a manager's requestScan().
		timeoutSec (int): Seconds to wait before reporting the scan as still running.

	Returns:
		dict: ok (bool), status ("Finished", "Still running" or "Failed") and seconds (float).
	"""
	from java.util.concurrent import TimeUnit, TimeoutException
	import sys
	import time
	started = time.time()
	try:
		future.get(timeoutSec, TimeUnit.SECONDS)
		return {"ok": True, "status": "Finished", "seconds": round(time.time() - started, 1)}
	except TimeoutException:
		return {"ok": False, "status": "Still running", "seconds": round(time.time() - started, 1),
			"detail": "The scan is still running after %d seconds; it will finish on its own." % timeoutSec}
	except:
		error = sys.exc_info()[1]
		cause = error.getCause() if hasattr(error, "getCause") and error.getCause() is not None else error
		return {"ok": False, "status": "Failed", "seconds": round(time.time() - started, 1), "detail": str(cause)}


def scanGatewayFiles(scanConfig=True, scanProjects=True, timeoutSec=30):
	"""Make the gateway re-read its configuration and project files from disk.

	Use it after editing files under data/config or data/projects directly (for example a
	bind-mounted Docker volume or a git pull), so the gateway picks up the change without a
	restart. Changes made through the Designer, the gateway web pages or system.config do not
	need a scan. Uses the gateway's internal ConfigurationManager and ProjectManager scans
	(the same scans as the gateway's /data/api/v1/scan routes).

	Args:
		scanConfig (bool): Scan the gateway configuration (data/config).
		scanProjects (bool): Scan the projects (data/projects).
		timeoutSec (int): Seconds to wait for each scan.

	Returns:
		dict: ok (bool), message (str, one line per scan) and one entry per scan run
		("config", "projects"), each with ok, status, seconds and an optional detail.
	"""
	from com.inductiveautomation.ignition.gateway import IgnitionGateway
	import sys
	context = IgnitionGateway.get()
	scans = []
	if scanConfig:
		scans.append(("config", "Gateway configuration", lambda: context.getConfigurationManager().requestScan()))
	if scanProjects:
		scans.append(("projects", "Projects", lambda: context.getProjectManager().requestScan()))
	result = {"ok": True}
	lines = []
	for key, label, request in scans:
		try:
			outcome = _waitForScan(request(), timeoutSec)
		except:
			outcome = {"ok": False, "status": "Failed", "seconds": 0, "detail": str(sys.exc_info()[1])}
		result[key] = outcome
		result["ok"] = result["ok"] and outcome["ok"]
		line = "%s: %s (%s s)." % (label, outcome["status"], outcome["seconds"])
		if outcome.get("detail"):
			line += " " + outcome["detail"]
		lines.append(line)
		if outcome["status"] == "Failed":
			logger.warn("%s scan failed: %s" % (label, outcome.get("detail")))
	if not lines:
		result["ok"] = False
		lines.append("Nothing to scan: choose the gateway configuration, the projects, or both.")
	result["message"] = "\n".join(lines)
	# Kept on the gateway: a project scan can reload the session that asked for it
	finishedAt = system.date.format(system.date.now(), "yyyy-MM-dd HH:mm:ss")
	_suiteGlobals()["lastScan"] = {"ok": result["ok"], "message": result["message"], "finishedAt": finishedAt}
	return result


def getLastScan():
	"""Return the result of the last scanGatewayFiles call since the gateway started.

	Returns:
		dict: ok (bool), message (str) and finishedAt (str), or None if no scan has run.
	"""
	return _suiteGlobals().get("lastScan")


def _suiteGlobals():
	"""Return this suite's dictionary in the gateway globals."""
	return system.util.getGlobals().setdefault("exchange", {}).setdefault("historyMigration", {})


def getDialect(connectionName):
	"""Return the SQL dialect key for a database connection.

	Uses the connection's translator, then the driver class to split MariaDB from MySQL.

	Args:
		connectionName (str): Database connection name.

	Returns:
		str: One of "mssql", "postgresql", "mysql", "mariadb", "sqlite", "oracle", "generic".

	Raises:
		ValueError: If the connection does not exist.
	"""
	resource = _getResource(PLATFORM_MODULE, CONNECTION_TYPE, connectionName)
	if resource is None:
		raise ValueError("Database connection '%s' does not exist." % connectionName)
	config = resource.getConfig() or {}
	translator = str(config.get("translator") or "").upper()
	dialect = TRANSLATOR_DIALECTS.get(translator, "generic")
	if dialect == "mysql":
		driver = _getResource(PLATFORM_MODULE, DRIVER_TYPE, config.get("driver"))
		className = str(((driver.getConfig() or {}).get("classname") if driver else "") or "")
		if "mariadb" in className.lower():
			dialect = "mariadb"
	return dialect


def getDatabaseConnections(includeDisabled=True):
	"""List database connections with their dialect.

	Returns:
		list: Dicts with name, dialect, enabled and historyProviders (SQL providers using it).
	"""
	usage = {}
	for provider in getHistoryProviders(True, ("SQL",)):
		usage.setdefault(provider["database"], []).append(provider["name"])
	connections = []
	for resource in system.config.getResources(moduleId=PLATFORM_MODULE, typeId=CONNECTION_TYPE):
		enabled = bool(resource.isEnabled())
		if not includeDisabled and not enabled:
			continue
		name = resource.getName()
		try:
			dialect = getDialect(name)
		except ValueError:
			dialect = "generic"
		connections.append({
			"name": name,
			"dialect": dialect,
			"enabled": enabled,
			"historyProviders": usage.get(name, []),
		})
	return sorted(connections, key=lambda item: item["name"].lower())


def getDatabaseOptions(historianOnly=True, forSqlTools=True):
	"""Return dropdown options for database connections.

	Every option label reads "<connection> - <database type> - historian <providers>". Connections
	that cannot be used stay in the list (so users see why) but are not selectable: disabled
	connections, and Oracle connections when the options are for the SQL tools.

	Args:
		historianOnly (bool): Only connections that back at least one SQL historian provider.
			False also lists other connections, for example a restored historian database that
			no provider on this gateway uses.
		forSqlTools (bool): Mark dialects the SQL tools do not support as unselectable.

	Returns:
		list: Dicts with value, label and isDisabled.
	"""
	options = []
	for connection in getDatabaseConnections(True):
		providers = connection["historyProviders"]
		if historianOnly and not providers:
			continue
		parts = [connection["name"], DIALECT_NAMES.get(connection["dialect"], connection["dialect"])]
		if providers:
			parts.append("historian %s" % ", ".join(providers))
		reason = None
		if not connection["enabled"]:
			reason = "connection disabled"
		elif forSqlTools and connection["dialect"] in SQL_TOOL_UNSUPPORTED_DIALECTS:
			reason = "not supported by the SQL tools"
		label = " - ".join(parts)
		if reason:
			label += " (%s)" % reason
		options.append({"value": connection["name"], "label": label, "isDisabled": reason is not None})
	return options


def getHistorianDatabaseOptions(includeDisabled=False):
	"""Return SQL-tool dropdown options for connections that back a SQL historian provider."""
	return [option for option in getDatabaseOptions(True, True) if includeDisabled or not option["isDisabled"]]


def writeTagProperties(tagPath, values):
	"""Write configuration properties (for example historyEnabled) of one tag.

	Args:
		tagPath (str): Full tag path, for example "[default]Line1/Speed".
		values (dict): Property name to new value.

	Returns:
		list: Names of the properties whose write did not return Good quality (empty when all worked).
	"""
	names = sorted(values.keys())
	paths = ["%s.%s" % (tagPath, name) for name in names]
	results = system.tag.writeBlocking(paths, [values[name] for name in names])
	return [name for name, quality in zip(names, results) if not quality.isGood()]


def getTagProviders():
	"""Return the realtime tag provider names on this gateway (excluding System)."""
	results = system.tag.browse("").getResults()
	return sorted([str(item["name"]) for item in results if str(item["name"]) != "System"])


def historyPathForDatabase(database, gatewayName, tagProvider, tagPath):
	"""Build a historical path for a tag stored in a SQL Historian database.

	Uses the first historian provider on this gateway that stores into the database, so
	the path can be trended. When no provider uses the database, the database name is
	used and the path is for display only.
	"""
	providers = getProvidersForDatabase(database)
	return buildHistoryPath(providers[0] if providers else database, gatewayName, tagProvider, tagPath)


def getSystemName():
	"""Return this gateway's system name."""
	return system.tag.readBlocking(["[System]Gateway/SystemName"])[0].value


def buildHistoryPath(historyProvider, gatewayName, tagProvider, tagPath):
	"""Build a fully qualified 8.3 historical path.

	Case is preserved: Core Historian provider names are case sensitive.

	Args:
		historyProvider (str): Historian provider name.
		gatewayName (str): System (gateway) name the history was recorded under.
		tagProvider (str): Tag provider name.
		tagPath (str): Tag path, with or without a leading "[provider]" or "/tag:" prefix.

	Returns:
		str: "histprov:X:/sys:GW:/prov:TP:/tag:path".
	"""
	tag = str(tagPath).strip().strip("/")
	if "/tag:" in tag:
		tag = tag.split("/tag:", 1)[1]
	elif tag.startswith("["):
		tag = tag.split("]", 1)[1]
	return "histprov:%s:/sys:%s:/prov:%s:/tag:%s" % (
		str(historyProvider).strip("/"), str(gatewayName).strip("/"), str(tagProvider).strip("/"), tag)


def parseHistoryPath(path):
	"""Split a qualified 8.3 historical path into its parts.

	Accepts both "/sys:GW:/prov:TP:" and the "/drv:GW:TP:" form that SQL Historian
	providers return from system.historian.browse.

	Returns:
		dict: Keys histprov, sys, prov and tag (None when a part is absent).
	"""
	parts = {"histprov": None, "sys": None, "prov": None, "tag": None}
	text = str(path or "")
	if text.startswith("histprov:"):
		parts["histprov"] = text[len("histprov:"):].split(":/", 1)[0]
	# Match whole segments: a bare "prov:" search would hit the "prov:" inside "histprov:"
	for key in ("sys", "prov"):
		marker = "/%s:" % key
		index = text.find(marker)
		if index >= 0:
			parts[key] = text[index + len(marker):].split(":/", 1)[0]
	driverIndex = text.find("/drv:")
	if driverIndex >= 0:
		segment = text[driverIndex + len("/drv:"):].split(":/", 1)[0]
		systemName, _, tagProvider = segment.partition(":")
		parts["sys"] = parts["sys"] or systemName or None
		parts["prov"] = parts["prov"] or tagProvider or None
	if "/tag:" in text:
		parts["tag"] = text.split("/tag:", 1)[1]
	return parts
