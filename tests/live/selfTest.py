"""Live-test helpers for the History Migration suite (not part of the shipped project).

To run: copy this file to
gateway-data/histcentral83/projects/HistoryMigration/ignition/script-python/exchange/historyMigration/selfTest/code.py
(with the same resource.json as the other library folders), make sure .env has a working
API_KEY (shared/gateway-api/mint-api-key.sh), then from PowerShell:

	. tests/live/gw.ps1
	Invoke-Gw selfTest seed "{'provider':'pgHist','systemName':'hmsrc','tagPaths':['hmtest/a']}"
	Invoke-Gw selfTest testSqlTool "{'tool':'InternalMigrator','sourceDb':'pgHist','targetDb':'pgHist','tagPairs':[['hmtest/a','int/a']]}"

Every function writes its full result to /tmp/hmtest/<name>.json in the gateway container
(Get-GwResult <name>) and returns a short summary, because run-script.sh truncates results
to 500 characters. Remove the selfTest folder from the project when done.
"""
import time

import re
import java.lang

logger = system.util.getLogger("exchange.historyMigration.script.selfTest.SelfTest")
OUT = "/tmp/hmtest"
DAY_MS = 86400000L


def _gc():
	return exchange.historyMigration.gatewayConfig


def _write(name, data):
	java.io.File(OUT).mkdirs()
	system.file.writeFile("%s/%s.json" % (OUT, name), system.util.jsonEncode(data, 2))


def _nowMs():
	return system.date.toMillis(system.date.now())


def _path(provider, systemName, tagPath, tagProvider="default"):
	return _gc().buildHistoryPath(provider, systemName, tagProvider, tagPath)


def seed(provider, systemName, tagPaths, count=720, stepMs=10800000, endMs=None, name="seed"):
	"""Store count points per tag, ending at endMs (default: one day ago), stepMs apart."""
	endMs = long(endMs or (_nowMs() - DAY_MS))
	startMs = endMs - (count - 1) * long(stepMs)
	results = {}
	for tagPath in tagPaths:
		path = _path(provider, systemName, tagPath)
		timestamps = [system.date.fromMillis(startMs + index * long(stepMs)) for index in range(count)]
		values = [float(index) + 0.5 for index in range(count)]
		stored = exchange.historyMigration.migrate.storeDataPoints([path] * count, values, timestamps, [192] * count, logger)
		results[path] = stored
	data = {"provider": provider, "system": systemName, "startMs": startMs, "endMs": endMs, "stored": results}
	_write(name, data)
	return "stored %s" % sum(results.values())


def countRaw(path, startMs=None, endMs=None):
	"""Number of raw points the historian returns for a path (what a trend would see)."""
	start = system.date.fromMillis(long(startMs or (_nowMs() - 400 * DAY_MS)))
	end = system.date.fromMillis(long(endMs or (_nowMs() + DAY_MS)))
	dataset = system.historian.queryRawPoints(paths=[path], startTime=start, endTime=end, returnFormat="TALL")
	return dataset.getRowCount()


# Ignition's Oracle historian creates upper-case tables but lower-case quoted columns
ORACLE_COLUMNS = ("logicalid", "physicalid", "provider", "tagpath", "scid", "drvid", "retired", "pname", "tagid",
	"created", "start_time", "end_time", "blocksize", "name", "id")


def _sql(database, sql):
	"""Return sql with the historian column names quoted when the database is Oracle."""
	if _gc().getDialect(database) != "oracle":
		return sql
	pattern = r'(?<![\w"])(%s)(?![\w"(])' % "|".join(ORACLE_COLUMNS)
	return re.sub(pattern, r'"\1"', sql)


def systemMap(database, systemName, tagProvider="default"):
	"""{"physicalid", "logicalid"} of a system/tag provider in a SQL Historian database."""
	rows = system.db.runPrepQuery(_sql(database, "SELECT l.id AS logicalid, p.id AS physicalid, l.provider FROM sqlth_drv l "
		"JOIN sqlth_drv p ON l.name = p.name WHERE l.name = ? AND l.provider IS NOT NULL AND p.provider IS NULL"), [systemName], database)
	for row in rows:
		if str(row["provider"]).lower() == tagProvider.lower():
			return {"physicalid": row["physicalid"], "logicalid": row["logicalid"], "provider": row["provider"]}
	return None


def tagId(database, logicalId, tagPath):
	rows = system.db.runPrepQuery(_sql(database, "SELECT te.id FROM sqlth_te te JOIN sqlth_scinfo s ON te.scid = s.id "
		"WHERE s.drvid = ? AND LOWER(te.tagpath) = LOWER(?) AND te.retired IS NULL ORDER BY te.id DESC"), [logicalId, tagPath], database)
	return rows[0][0] if rows.getRowCount() else None


def sqlCount(database, physicalId, tagIdValue):
	"""Rows for a tag id across every partition table of a system (direct SQL)."""
	tables = system.db.runPrepQuery(_sql(database, "SELECT DISTINCT pname FROM sqlth_partitions WHERE drvid = ?"), [physicalId], database)
	total = 0
	for row in tables:
		total += system.db.runScalarPrepQuery(_sql(database, "SELECT COUNT(*) FROM %s WHERE tagid = ?" % row[0]), [tagIdValue], database) or 0
	return total


def inventory(database, name="inventory"):
	"""Systems, tags and partitions in a SQL Historian database."""
	data = {}
	for table, sql in (("drv", "SELECT id, name, provider FROM sqlth_drv"),
			("te", "SELECT te.id, te.tagpath, te.scid, te.created, te.retired, s.drvid FROM sqlth_te te JOIN sqlth_scinfo s ON te.scid = s.id"),
			("partitions", "SELECT pname, drvid, start_time, end_time, blocksize FROM sqlth_partitions")):
		dataset = system.db.runPrepQuery(sql, [], database)
		columns = list(dataset.getColumnNames())
		data[table] = [dict(zip(columns, [row[index] for index in range(len(columns))])) for row in dataset]
	_write(name, data)
	return "drv %d te %d partitions %d" % (len(data["drv"]), len(data["te"]), len(data["partitions"]))


def runTool(tool, config, timeoutSec=110, resetFirst=True):
	"""Start a tool, wait for it to finish, return its final state."""
	jobs = exchange.historyMigration.jobs
	if resetFirst:
		try:
			jobs.resetJob(tool)
		except ValueError:
			pass
	started = time.time()
	exchange.historyMigration.migrate.startMigration(tool, config)
	state = None
	while time.time() - started < timeoutSec:
		time.sleep(0.5)
		state = jobs.getState(tool, "scalars")
		if not state["isRunning"]:
			break
	state = dict(state)
	state["seconds"] = round(time.time() - started, 1)
	return state


def _short(state):
	return "%s rows=%s failed=%s %ss: %s" % (state.get("status"), state.get("totalRows"), state.get("failedRows"),
		state.get("seconds"), str(state.get("message"))[:200])


def testSqlTool(tool, sourceDb, targetDb, tagPairs, sourceSystem="hmsrc", targetSystem="hmtgt", extra=None, name=None):
	"""Run Internal (sourceDb == targetDb) or CrossDB for [(sourceTag, targetTag)] and verify.

	Each target tag must already exist in the target database (seed one point first).
	"""
	name = name or "%s_%s_%s" % (tool, sourceDb, targetDb)
	sourceMap = systemMap(sourceDb, sourceSystem)
	targetMap = systemMap(targetDb, targetSystem)
	tagMapList = []
	for sourceTag, targetTag in tagPairs:
		tagMapList.append({"oldId": tagId(sourceDb, sourceMap["logicalid"], sourceTag),
			"newId": tagId(targetDb, targetMap["logicalid"], targetTag)})
	config = {"sourceMap": sourceMap, "targetMap": targetMap, "tagMapList": tagMapList}
	if tool == "InternalMigrator":
		config["database"] = sourceDb
	else:
		config.update({"sourceDatabase": sourceDb, "targetDatabase": targetDb})
	config.update(extra or {})
	state = runTool(tool, config)
	checks = []
	for (sourceTag, targetTag), ids in zip(tagPairs, tagMapList):
		targetPath = _gc().historyPathForDatabase(targetDb, targetSystem, "default", targetTag)
		sourcePath = _gc().historyPathForDatabase(sourceDb, sourceSystem, "default", sourceTag)
		checks.append({"sourceTag": sourceTag, "targetTag": targetTag, "ids": ids,
			"sourceSql": sqlCount(sourceDb, sourceMap["physicalid"], ids["oldId"]),
			"targetSql": sqlCount(targetDb, targetMap["physicalid"], ids["newId"]),
			"sourceTrend": countRaw(sourcePath), "targetTrend": countRaw(targetPath)})
	_write(name, {"config": config, "state": state, "checks": checks})
	return _short(state) + " | " + "; ".join(["%s->%s sql %s->%s trend %s->%s" % (c["sourceTag"], c["targetTag"],
		c["sourceSql"], c["targetSql"], c["sourceTrend"], c["targetTrend"]) for c in checks])


def testSqlToNative(sourceDb, historyProvider, tagPairs, sourceSystem="hmsrc", name=None, extra=None):
	"""SqlToNative: [(sourceTag, targetTag)] into historyProvider under this gateway."""
	name = name or "SqlToNative_%s_%s" % (sourceDb, historyProvider)
	sourceMap = systemMap(sourceDb, sourceSystem)
	systemName = _gc().getSystemName()
	tagMapList = [{"oldId": tagId(sourceDb, sourceMap["logicalid"], sourceTag), "targetPath": targetTag} for sourceTag, targetTag in tagPairs]
	config = {"sourceDatabase": sourceDb, "sourceMap": sourceMap, "historyProvider": historyProvider, "tagProvider": "default",
		"gatewayName": systemName, "tagMapList": tagMapList}
	config.update(extra or {})
	state = runTool("SqlToNative", config)
	time.sleep(3)
	checks = [{"targetTag": targetTag, "targetTrend": countRaw(_path(historyProvider, systemName, targetTag))} for _, targetTag in tagPairs]
	_write(name, {"config": config, "state": state, "checks": checks})
	return _short(state) + " | " + "; ".join(["%s trend %s" % (c["targetTag"], c["targetTrend"]) for c in checks])


def testNative(pathPairs, targetProvider, name="NativeMigrator", extra=None):
	"""NativeMigrator: [(qualified source path, target tag path)] into targetProvider."""
	systemName = _gc().getSystemName()
	config = {"targetHistoryProvider": targetProvider, "targetTagProvider": "default", "gatewayName": systemName,
		"tagMapList": [{"sourcePath": source, "targetPath": target} for source, target in pathPairs],
		"startTime": _nowMs() - 400 * DAY_MS, "endTime": _nowMs(), "chunkHours": 24 * 30}
	config.update(extra or {})
	state = runTool("NativeMigrator", config)
	time.sleep(3)
	checks = [{"source": source, "sourceTrend": countRaw(source), "target": target,
		"targetTrend": countRaw(_path(targetProvider, systemName, target))} for source, target in pathPairs]
	_write(name, {"config": config, "state": state, "checks": checks})
	return _short(state) + " | " + "; ".join(["%s %s->%s" % (c["target"], c["sourceTrend"], c["targetTrend"]) for c in checks])


def testCsv(historyProvider, tagPath, rows=2500, rowsPerFile=1000, name="CsvMigrator"):
	"""Write a CSV (DATE, TIME, Value; 1 min apart) and load it."""
	folder = OUT + "/csv"
	java.io.File(folder).mkdirs()
	filePath = folder + "/hmtest.csv"
	startMs = _nowMs() - 10 * DAY_MS
	lines = ["DATE,TIME,Value"]
	for index in range(rows):
		stamp = system.date.fromMillis(startMs + index * 60000L)
		lines.append("%s,%s,%s" % (system.date.format(stamp, "M/d/yyyy"), system.date.format(stamp, "H:mm:ss.SSS"), index * 1.5))
	lines.append("1/1/2024,not-a-time,1")
	system.file.writeFile(filePath, "\n".join(lines) + "\n")
	systemName = _gc().getSystemName()
	config = {"sourceFilePath": filePath, "historyProvider": historyProvider, "tagProvider": "default", "tagPath": tagPath,
		"gatewayName": systemName, "timezoneOffset": "+0000", "rowsPerFile": rowsPerFile, "batchSize": 500}
	state = runTool("CsvMigrator", config)
	time.sleep(3)
	trend = countRaw(_path(historyProvider, systemName, tagPath), startMs - DAY_MS, _nowMs())
	leftovers = [str(item) for item in java.io.File(folder).list()]
	_write(name, {"config": config, "state": state, "trend": trend, "folder": leftovers})
	return _short(state) + " | trend %s folder %s" % (trend, leftovers)


def testPauseResume(tool, config, pauseAfterSec=1.0, name="pauseResume"):
	"""Start, pause, check Paused + checkpoint, resume to completion."""
	jobs = exchange.historyMigration.jobs
	try:
		jobs.resetJob(tool)
	except ValueError:
		pass
	exchange.historyMigration.migrate.startMigration(tool, config)
	time.sleep(pauseAfterSec)
	jobs.requestPause(tool)
	paused = None
	for _ in range(60):
		time.sleep(0.5)
		paused = jobs.getState(tool, "scalars")
		if not paused["isRunning"]:
			break
	paused = dict(paused)
	resumed = None
	if paused["canResume"]:
		exchange.historyMigration.migrate.startMigration(tool, None, None, True)
		for _ in range(200):
			time.sleep(0.5)
			resumed = jobs.getState(tool, "scalars")
			if not resumed["isRunning"]:
				break
		resumed = dict(resumed)
	_write(name, {"paused": paused, "resumed": resumed})
	return "paused: %s | resumed: %s" % (_short(paused), _short(resumed or {}))


def sqlQuery(database, sql, args=None, name="query"):
	dataset = system.db.runPrepQuery(sql, args or [], database)
	columns = list(dataset.getColumnNames())
	rows = [dict(zip(columns, [row[index] for index in range(len(columns))])) for row in dataset]
	_write(name, rows)
	return str(rows)[:450]


def sqlUpdate(database, sql, args=None):
	return "updated %s" % system.db.runPrepUpdate(sql, args or [], database)


def resumeTool(tool, checkPath=None, timeoutSec=110, name="resume"):
	"""Resume a paused/interrupted/failed job, wait for it, optionally count a target path."""
	jobs = exchange.historyMigration.jobs
	before = dict(jobs.getState(tool, "scalars"))
	started = time.time()
	exchange.historyMigration.migrate.startMigration(tool, None, None, True)
	state = None
	while time.time() - started < timeoutSec:
		time.sleep(0.5)
		state = jobs.getState(tool, "scalars")
		if not state["isRunning"]:
			break
	state = dict(state)
	state["seconds"] = round(time.time() - started, 1)
	time.sleep(3)
	trend = countRaw(checkPath) if checkPath else None
	_write(name, {"before": before, "after": state, "trend": trend})
	return "before %s/%s rows=%s | after %s | trend %s" % (before["status"], before["lastTimestamp"], before["totalRows"], _short(state), trend)


def _wait(tool, timeoutSec=60):
	started = time.time()
	state = None
	while time.time() - started < timeoutSec:
		time.sleep(0.5)
		state = exchange.historyMigration.jobs.getState(tool, "scalars")
		if not state["isRunning"]:
			break
	return dict(state)


def testControls(name="controls"):
	"""Cancel, reset-while-running, updateConfig guards and startFromUi validation."""
	jobs = exchange.historyMigration.jobs
	migrate = exchange.historyMigration.migrate
	tool = "NativeMigrator"
	results = {}
	config = {"targetHistoryProvider": "Core", "targetTagProvider": "default", "gatewayName": _gc().getSystemName(),
		"tagMapList": [{"sourcePath": "histprov:pgHist:/sys:hmsrc:/prov:default:/tag:hmtest/a", "targetPath": "cancel/a"}],
		"chunkHours": 1, "batchSize": 40}
	try:
		jobs.resetJob(tool)
	except ValueError:
		pass
	# 1. startFromUi with missing input -> not started
	results["missingInput"] = migrate.startFromUi(tool, {"targetHistoryProvider": "Core"}, None)
	# 2. start, then reset while running must refuse; updateConfig while running must refuse
	migrate.startFromUi(tool, config, None)
	time.sleep(2)
	results["runningState"] = jobs.getState(tool, "none")["status"]
	results["resetWhileRunning"] = callSafely("jobs", "resetJob", {"tool": tool})
	results["updateWhileRunning"] = callSafely("jobs", "updateConfig", {"tool": tool, "changes": {"batchSize": 100}})
	results["startWhileRunning"] = migrate.startFromUi(tool, config, None)
	# 3. cancel a running job
	jobs.requestCancel(tool)
	results["afterCancel"] = _wait(tool)
	# 4. pause, then updateConfig (scalar ok, list refused), then startFromUi resumes
	migrate.startFromUi(tool, config, None)
	time.sleep(2)
	jobs.requestPause(tool)
	results["afterPause"] = _wait(tool)
	results["updateScalar"] = callSafely("jobs", "updateConfig", {"tool": tool, "changes": {"batchSize": 500}})
	results["updateList"] = callSafely("jobs", "updateConfig", {"tool": tool, "changes": {"tagMapList": []}})
	results["configAfterUpdate"] = jobs.getState(tool, "full")["config"].get("batchSize")
	results["uiResume"] = migrate.startFromUi(tool, {"ignored": True}, None)
	results["afterResume"] = _wait(tool)
	# 5. cancel on a resumable (paused) job resets it
	results["cancelIdle"] = callSafely("jobs", "requestCancel", {"tool": tool})
	results["finalState"] = jobs.getState(tool, "none")
	_write(name, results)
	summary = []
	for key in ("missingInput", "runningState", "resetWhileRunning", "updateWhileRunning", "startWhileRunning", "updateScalar",
			"updateList", "configAfterUpdate", "uiResume", "cancelIdle"):
		summary.append("%s=%s" % (key, str(results[key])[:70]))
	summary.append("cancel=%s pause=%s resume=%s/%s final=%s" % (results["afterCancel"]["status"], results["afterPause"]["status"],
		results["afterResume"]["status"], results["afterResume"]["totalRows"], results["finalState"]["status"]))
	return " | ".join(summary)


def testOptions(name="options"):
	"""Copy-and-delete, retire, deleteTagHistory, Virtual rename, browsing, benchmark rows."""
	results = {}
	gc = _gc()
	# 1. Internal with deleteSourceData + retireSourceTags (mariaHist): source must end empty and retired
	results["internalDelete"] = testSqlTool("InternalMigrator", "mariaHist", "mariaHist", [["hmtest/b", "int/a"]],
		extra={"deleteSourceData": True, "retireSourceTags": True}, name="internal_delete_maria")
	source = systemMap("mariaHist", "hmsrc")
	results["retired"] = str(system.db.runPrepQuery("SELECT te.id, te.retired FROM sqlth_te te JOIN sqlth_scinfo s ON te.scid = s.id "
		"WHERE s.drvid = ? AND te.tagpath = 'hmtest/b'", [source["logicalid"]], "mariaHist").getRowCount())
	# 2. SqlToNative with deleteSourceData (mySQLHist hmtest/b -> Core)
	results["s2nDelete"] = testSqlToNative("mySQLHist", "Core", [["hmtest/b", "s2ndel/b"]], name="s2n_delete",
		extra={"deleteSourceData": True})
	mysqlSource = systemMap("mySQLHist", "hmsrc")
	results["s2nSourceLeft"] = sqlCount("mySQLHist", mysqlSource["physicalid"], tagId("mySQLHist", mysqlSource["logicalid"], "hmtest/b"))
	# 3. deleteTagHistory on SQLite hmsrc hmtest/b (provider/connection name mismatch)
	sqlite = systemMap("SQLiteHist", "hmsrc")
	identifier = tagId("SQLiteHist", sqlite["logicalid"], "hmtest/b")
	results["wipeDeleted"] = exchange.historyMigration.migrate.deleteTagHistory(identifier, "SQLiteHist", 7)
	results["wipeLeft"] = sqlCount("SQLiteHist", sqlite["physicalid"], identifier)
	results["wipeTe"] = system.db.runScalarPrepQuery("SELECT COUNT(*) FROM sqlth_te WHERE id = ?", [identifier], "SQLiteHist")
	# 4. Virtual rename on Core
	systemName = gc.getSystemName()
	oldPath = _path("Core", systemName, "pr/a")
	newPath = _path("Core", systemName, "pr/renamed")
	before = countRaw(oldPath)
	state = runTool("VirtualMigrator", {"tagMapList": [{"Source": oldPath, "Target": newPath}]})
	time.sleep(2)
	results["virtual"] = "%s | old %s -> %s, new %s" % (_short(state), before, countRaw(oldPath), countRaw(newPath))
	# 5. Browsing (views use these)
	paths = exchange.historyMigration.migrate.browseHistorian("sqliteHist")
	results["browseSqlite"] = "%d paths, sample %s" % (len(paths), [str(p) for p in paths[:2]])
	results["parsed"] = str(exchange.historyMigration.migrate.parseHistorianPaths(paths))[:300]
	results["sqliteOption"] = [o["label"] for o in gc.getHistoryProviderOptions() if o["value"] == "sqliteHist"]
	results["pathForDb"] = gc.historyPathForDatabase("SQLiteHist", "hmsrc", "default", "hmtest/a")
	# 6. Benchmark rows written by completed jobs
	results["benchmarkRows"] = system.db.runScalarPrepQuery("SELECT COUNT(*) FROM migration_audit_log", [], "sqliteBenchMark")
	_write(name, results)
	return "written %s" % name


def testDeleteGuard(name="deleteGuard"):
	results = {}
	source = systemMap("pgHist", "hmsrc")
	retiredSql = "SELECT COUNT(*) FROM sqlth_te WHERE id = ? AND retired IS NOT NULL"
	# Collision: hmtest/b has the same timestamps as int/a (which already holds hmtest/a)
	collideId = tagId("pgHist", source["logicalid"], "hmtest/b")
	results["collide"] = testSqlTool("InternalMigrator", "pgHist", "pgHist", [["hmtest/b", "int/a"]],
		extra={"deleteSourceData": True, "retireSourceTags": True}, name="guard_collide")
	results["collideSourceLeft"] = sqlCount("pgHist", source["physicalid"], collideId)
	results["collideRetired"] = system.db.runScalarPrepQuery(retiredSql, [collideId], "pgHist")
	# Clean merge: new tag with shifted timestamps
	seed("pgHist", "hmsrc", ["hmtest/c"], endMs=_nowMs() - 2 * DAY_MS + 777, name="seed_c")
	seed("pgHist", "hmtgt", ["del/c"], count=1, name="seed_delc")
	time.sleep(8)
	cleanId = tagId("pgHist", source["logicalid"], "hmtest/c")
	results["clean"] = testSqlTool("InternalMigrator", "pgHist", "pgHist", [["hmtest/c", "del/c"]],
		extra={"deleteSourceData": True, "retireSourceTags": True}, name="guard_clean")
	results["cleanSourceLeft"] = sqlCount("pgHist", source["physicalid"], cleanId)
	results["cleanRetired"] = system.db.runScalarPrepQuery(retiredSql, [cleanId], "pgHist")
	# Browse after the /drv: fix
	for provider in ("sqliteHist", "pgHist"):
		paths = exchange.historyMigration.migrate.browseHistorian(provider)
		results["browse_" + provider] = [str(p) for p in paths]
		results["parsed_" + provider] = exchange.historyMigration.migrate.parseHistorianPaths(paths)
	_write(name, results)
	return "written %s" % name


def testParse():
	gc = _gc()
	cases = [
		"histprov:pgHist:/sys:hmtgt:/prov:default:/tag:x/b",
		"histprov:sqliteHist:/drv:hmtgt:default:/tag:int/a",
		"histprov:Core:/sys:GW-1:/prov:My Provider:/tag:Folder/Tag Name",
		"/tag:only/tag",
		"[default]Folder/Tag",
	]
	out = []
	for case in cases:
		parts = gc.parseHistoryPath(case)
		out.append("%s|%s|%s|%s" % (parts["histprov"], parts["sys"], parts["prov"], parts["tag"]))
	out.append(gc.buildHistoryPath("Core", "GW-1", "My Provider", "[default]Folder/Tag Name"))
	out.append(str(exchange.historyMigration.migrate.parseHistorianPaths(exchange.historyMigration.migrate.browseHistorian("pgHist"))["prov"]))
	return " ;; ".join(out)


def testViewCalls(name="viewCalls"):
	hm = exchange.historyMigration
	results = {}
	calls = [
		("listAllFolders", lambda: hm.fileSystem.listAllFolders(folder="/usr/local/bin/ignition/data")[:5]),
		("listAllFiles", lambda: hm.fileSystem.listAllFiles(folder=OUT + "/csv", fileFilter="csv")),
		("getTagProviders", lambda: hm.gatewayConfig.getTagProviders()),
		("typeCore", lambda: hm.gatewayConfig.getHistoryProviderType("Core")),
		("typeSqlite", lambda: hm.gatewayConfig.getHistoryProviderType("sqliteHist")),
		("typeMissing", lambda: hm.gatewayConfig.getHistoryProviderType(None)),
		("optionsAddEmpty", lambda: [o["value"] for o in hm.gatewayConfig.getHistoryProviderOptions(True, ("SQL", "CORE"), True)]),
		("optionsCoreOnly", lambda: [o["label"] for o in hm.gatewayConfig.getHistoryProviderOptions(True, ("CORE",), False)]),
		("connections", lambda: [(c["name"], c["dialect"], c["historyProviders"]) for c in hm.gatewayConfig.getDatabaseConnections()]),
		("benchmarkOff", lambda: (hm.jobs.setBenchmarkingEnabled(False), hm.jobs.isBenchmarkingEnabled())),
		("benchmarkOn", lambda: (hm.jobs.setBenchmarkingEnabled(True), hm.jobs.isBenchmarkingEnabled())),
		("stateScalars", lambda: sorted(hm.jobs.getState("CsvMigrator", "scalars").keys())),
		("stateNoneConfig", lambda: hm.jobs.getState("CsvMigrator", "none")["config"]),
		("allStates", lambda: [(s["tool"], s["status"]) for s in hm.jobs.getAllStates()]),
		("browseEmpty", lambda: hm.migrate.browseHistorian(None)[:3]),
	]
	for key, call in calls:
		try:
			results[key] = str(call())
		except (Exception, java.lang.Throwable), error:
			results[key] = "RAISED %s: %s" % (type(error).__name__, error)
	_write(name, results)
	return "written %s" % name


def countPath(path):
	return countRaw(path)


def inspectTag(database, systemName, tagPath, path, name="inspect"):
	"""SQL row count vs trend rows for one tag; lists trend timestamps that repeat."""
	mapping = systemMap(database, systemName)
	identifier = tagId(database, mapping["logicalid"], tagPath)
	sql = sqlCount(database, mapping["physicalid"], identifier)
	dataset = system.historian.queryRawPoints(paths=[path], startTime=system.date.fromMillis(_nowMs() - 400 * DAY_MS),
		endTime=system.date.fromMillis(_nowMs() + DAY_MS), returnFormat="TALL")
	columns = [str(column).lower() for column in dataset.getColumnNames()]
	timeIndex = columns.index("timestamp") if "timestamp" in columns else 3
	stamps = [_toMs(dataset.getValueAt(row, timeIndex)) for row in range(dataset.getRowCount())]
	seen, repeats = set(), []
	for stamp in stamps:
		if stamp in seen:
			repeats.append(stamp)
		seen.add(stamp)
	data = {"tagId": identifier, "sql": sql, "trend": len(stamps), "columns": columns, "repeats": repeats,
		"first": stamps[:3], "last": stamps[-3:]}
	_write(name, data)
	return "id %s sql %s trend %s repeats %s first %s last %s" % (identifier, sql, len(stamps), repeats[:3], stamps[:2], stamps[-2:])


def _toMs(value):
	if value is None:
		return None
	if hasattr(value, "getTime"):
		return long(value.getTime())
	return long(value)


def callSafely(module, function, kwargs=None):
	"""Call exchange.historyMigration.<module>.<function>(**kwargs) and report the outcome."""
	try:
		result = getattr(getattr(exchange.historyMigration, module), function)(**(kwargs or {}))
		return "OK %s" % (result,)
	except (Exception, java.lang.Throwable), error:
		return "RAISED %s: %s" % (type(error).__name__, error)


# =============================================================================
# FULL MATRIX: every tool against every relevant historian / database
# =============================================================================
SQL_PROVIDERS = ["pgHist", "mssqlHist", "mySQLHist", "mariaHist", "sqliteHist", "tsHist", "oracleHist"]
ALL_PROVIDERS = SQL_PROVIDERS + ["Core"]
SQL_TOOL_UNSUPPORTED = ("oracle",)
SEED_COUNT = 720


def _waitFor(check, expected, timeoutSec=60):
	"""Poll check() until it returns expected (or more); return the last value."""
	started = time.time()
	value = None
	while time.time() - started < timeoutSec:
		try:
			value = check()
		except (Exception, java.lang.Throwable):
			value = None
		if value is not None and value >= expected:
			return value
		time.sleep(1)
	return value


def _sqlTagCount(provider, systemName, tagPath):
	database = _gc().getDatabaseForProvider(provider)
	systemInfo = systemMap(database, systemName)
	if systemInfo is None:
		return None
	tagIdValue = tagId(database, systemInfo["logicalid"], tagPath)
	if tagIdValue is None:
		return None
	return sqlCount(database, systemInfo["physicalid"], tagIdValue)


def _seedAndWait(provider, systemName, tagPath, count=SEED_COUNT, endMs=None):
	"""Seed a tag and wait until the historian has stored every point."""
	seed(provider, systemName, [tagPath], count=count, endMs=endMs, name="mxSeed")
	if provider == "Core":
		return _waitFor(lambda: countRaw(_path(provider, systemName, tagPath)), count, 90)
	return _waitFor(lambda: _sqlTagCount(provider, systemName, tagPath), count, 90)


def _isUnsupportedSql(provider):
	return _gc().getDialect(_gc().getDatabaseForProvider(provider)) in SQL_TOOL_UNSUPPORTED


def _runExpectingRefusal(tool, config):
	"""Start a tool that must refuse its input; return (refused, message)."""
	try:
		state = runTool(tool, config)
	except (Exception, java.lang.Throwable), error:
		return True, str(error)
	return state.get("status") == "Error", str(state.get("message"))


def _cellSql(tool, sourceProvider, targetProvider, runId):
	tagPath = "mx/%s/%s_%s_%s" % (runId, tool[:5], sourceProvider, targetProvider)
	sourceDb = _gc().getDatabaseForProvider(sourceProvider)
	targetDb = _gc().getDatabaseForProvider(targetProvider)
	seeded = _seedAndWait(sourceProvider, "hmsrc", tagPath)
	targetSeed = _seedAndWait(targetProvider, "hmtgt", tagPath, count=1, endMs=_nowMs() - DAY_MS / 2)
	sourceMap = systemMap(sourceDb, "hmsrc")
	targetMap = systemMap(targetDb, "hmtgt")
	config = {"sourceMap": sourceMap, "targetMap": targetMap,
		"tagMapList": [{"oldId": tagId(sourceDb, sourceMap["logicalid"], tagPath), "newId": tagId(targetDb, targetMap["logicalid"], tagPath)}]}
	if tool == "InternalMigrator":
		config["database"] = sourceDb
	else:
		config.update({"sourceDatabase": sourceDb, "targetDatabase": targetDb})
	if _isUnsupportedSql(sourceProvider) or _isUnsupportedSql(targetProvider):
		refused, message = _runExpectingRefusal(tool, config)
		return {"ok": refused, "expect": "refused (Oracle)", "message": message[:160]}
	state = runTool(tool, config)
	expected = SEED_COUNT + 1
	target = _sqlTagCount(targetProvider, "hmtgt", tagPath)
	source = _sqlTagCount(sourceProvider, "hmsrc", tagPath)
	trend = countRaw(_gc().historyPathForDatabase(targetDb, "hmtgt", "default", tagPath))
	return {"ok": state["status"] == "Complete" and target == expected and source == SEED_COUNT and trend == expected,
		"status": state["status"], "rows": state.get("totalRows"), "seconds": state.get("seconds"), "seeded": [seeded, targetSeed],
		"sourceSql": source, "targetSql": target, "targetTrend": trend, "expected": expected, "message": str(state.get("message"))[:160]}


def _targetCount(targetProvider, systemName, tagPath, expected, startMs=None, endMs=None):
	"""Stored points for a target tag: direct SQL for SQL Historians (raw queries on this
	gateway's own system add a synthetic boundary point), raw query for the Core Historian."""
	if targetProvider == "Core":
		return _waitFor(lambda: countRaw(_path(targetProvider, systemName, tagPath), startMs, endMs), expected, 30)
	return _waitFor(lambda: _sqlTagCount(targetProvider, systemName, tagPath), expected, 30)


def _cellSqlToNative(sourceProvider, targetProvider, runId):
	tagPath = "mx/%s/s2n_%s_%s" % (runId, sourceProvider, targetProvider)
	sourceDb = _gc().getDatabaseForProvider(sourceProvider)
	seeded = _seedAndWait(sourceProvider, "hmsrc", tagPath)
	sourceMap = systemMap(sourceDb, "hmsrc")
	systemName = _gc().getSystemName()
	config = {"sourceDatabase": sourceDb, "sourceMap": sourceMap, "historyProvider": targetProvider, "tagProvider": "default",
		"gatewayName": systemName, "tagMapList": [{"oldId": tagId(sourceDb, sourceMap["logicalid"], tagPath), "targetPath": tagPath}]}
	if _isUnsupportedSql(sourceProvider):
		refused, message = _runExpectingRefusal("SqlToNative", config)
		return {"ok": refused, "expect": "refused (Oracle source)", "message": message[:160]}
	state = runTool("SqlToNative", config)
	trend = _targetCount(targetProvider, systemName, tagPath, SEED_COUNT)
	return {"ok": state["status"] == "Complete" and trend == SEED_COUNT, "status": state["status"], "rows": state.get("totalRows"),
		"seconds": state.get("seconds"), "seeded": seeded, "targetTrend": trend, "expected": SEED_COUNT, "message": str(state.get("message"))[:160]}


def _cellNative(sourceProvider, targetProvider, runId):
	tagPath = "mx/%s/nat_%s_%s" % (runId, sourceProvider, targetProvider)
	seeded = _seedAndWait(sourceProvider, "hmsrc", tagPath)
	sourcePath = _path(sourceProvider, "hmsrc", tagPath)
	systemName = _gc().getSystemName()
	config = {"targetHistoryProvider": targetProvider, "targetTagProvider": "default", "gatewayName": systemName,
		"tagMapList": [{"sourcePath": sourcePath, "targetPath": tagPath}],
		"startTime": _nowMs() - 400 * DAY_MS, "endTime": _nowMs(), "chunkHours": 24 * 30}
	state = runTool("NativeMigrator", config)
	trend = _targetCount(targetProvider, systemName, tagPath, SEED_COUNT)
	return {"ok": state["status"] == "Complete" and trend == SEED_COUNT, "status": state["status"], "rows": state.get("totalRows"),
		"seconds": state.get("seconds"), "seeded": seeded, "targetTrend": trend, "expected": SEED_COUNT, "message": str(state.get("message"))[:160]}


def _cellCsv(targetProvider, runId):
	tagPath = "mx/%s/csv_%s" % (runId, targetProvider)
	summary = testCsv(targetProvider, tagPath, rows=2500, rowsPerFile=1000, name="mxCsv")
	systemName = _gc().getSystemName()
	trend = _targetCount(targetProvider, systemName, tagPath, 2500, _nowMs() - 11 * DAY_MS, _nowMs() - DAY_MS)
	return {"ok": summary.startswith("Complete") and trend == 2500, "targetTrend": trend, "expected": 2500, "message": summary[:200]}


def _cellVirtual(runId):
	oldTag = "mx/%s/virt_old" % runId
	newTag = "mx/%s/virt_new" % runId
	seeded = _seedAndWait("Core", "hmsrc", oldTag)
	oldPath = _path("Core", "hmsrc", oldTag)
	newPath = _path("Core", "hmsrc", newTag)
	state = runTool("VirtualMigrator", {"tagMapList": [{"sourcePath": oldPath, "targetPath": newPath}]})
	trend = _waitFor(lambda: countRaw(newPath), SEED_COUNT, 30)
	return {"ok": state["status"] == "Complete" and trend == SEED_COUNT, "status": state["status"], "seeded": seeded,
		"targetTrend": trend, "expected": SEED_COUNT, "message": str(state.get("message"))[:160]}


def matrixCells(tools=None, providers=None):
	"""Every (tool, source, target) cell of the full matrix, optionally limited to some tools / providers."""
	cells = []
	for provider in SQL_PROVIDERS:
		cells.append(("InternalMigrator", provider, provider))
	for source in SQL_PROVIDERS:
		for target in SQL_PROVIDERS:
			if source != target:
				cells.append(("CrossDBMigrator", source, target))
	for source in SQL_PROVIDERS:
		cells.append(("SqlToNative", source, "Core"))
	for target in SQL_PROVIDERS:
		if target != "pgHist":
			cells.append(("SqlToNative", "pgHist", target))
	for source in ALL_PROVIDERS:
		cells.append(("NativeMigrator", source, "Core"))
	for target in SQL_PROVIDERS:
		cells.append(("NativeMigrator", "Core", target))
	for target in ALL_PROVIDERS:
		cells.append(("CsvMigrator", "csv", target))
	cells.append(("VirtualMigrator", "Core", "Core"))
	if tools:
		cells = [cell for cell in cells if cell[0] in tools]
	if providers:
		allowed = set(providers) | set(["csv"])
		cells = [cell for cell in cells if cell[1] in allowed and cell[2] in allowed]
	return cells


def _runCell(cell, runId):
	tool, source, target = cell
	if tool in ("InternalMigrator", "CrossDBMigrator"):
		return _cellSql(tool, source, target, runId)
	if tool == "SqlToNative":
		return _cellSqlToNative(source, target, runId)
	if tool == "NativeMigrator":
		return _cellNative(source, target, runId)
	if tool == "CsvMigrator":
		return _cellCsv(target, runId)
	return _cellVirtual(runId)


def startMatrix(tools=None, providers=None, name="matrix"):
	"""Run the matrix on a background thread; results go to /tmp/hmtest/<name>.json after every cell."""
	runId = "r%d" % (_nowMs() / 1000 % 1000000)
	cells = matrixCells(tools, providers)

	def work():
		results = []
		for cell in cells:
			started = time.time()
			try:
				result = _runCell(cell, runId)
			except (Exception, java.lang.Throwable), error:
				result = {"ok": False, "exception": str(error)[:300]}
			result.update({"tool": cell[0], "source": cell[1], "target": cell[2], "cellSeconds": round(time.time() - started, 1)})
			results.append(result)
			_write(name, {"runId": runId, "done": len(results), "total": len(cells),
				"failed": len([item for item in results if not item["ok"]]), "results": results})
		logger.info("Matrix %s finished: %d cells" % (runId, len(results)))

	_write(name, {"runId": runId, "done": 0, "total": len(cells), "failed": 0, "results": []})
	system.util.invokeAsynchronous(work)
	return "started %s: %d cells" % (runId, len(cells))


def recheckOwnSystem(name="matrix"):
	"""Re-count failed matrix cells whose target is a SQL provider in this gateway's system, with direct SQL."""
	data = system.util.jsonDecode(system.file.readFileAsString("%s/%s.json" % (OUT, name)))
	systemName = _gc().getSystemName()
	lines = []
	for result in data["results"]:
		if result["ok"] or result["target"] == "Core":
			continue
		prefix = {"SqlToNative": "s2n", "NativeMigrator": "nat", "CsvMigrator": "csv"}[result["tool"]]
		if prefix == "csv":
			tagPath = "mx/%s/csv_%s" % (data["runId"], result["target"])
		else:
			tagPath = "mx/%s/%s_%s_%s" % (data["runId"], prefix, result["source"], result["target"])
		lines.append("%s %s->%s sql=%s trend=%s" % (result["tool"], result["source"], result["target"],
			_sqlTagCount(result["target"], systemName, tagPath), result.get("targetTrend")))
	_write("recheck", {"lines": lines})
	return " | ".join(lines)


# UI test data: one fresh source tag per tool, so a Playwright run never touches earlier data
UI_SQL_CASES = (("sameDb", "pgHist", "pgHist"), ("crossDb", "pgHist", "mySQLHist"), ("sqlToHist", "pgHist", None))
UI_CORE_CASES = ("native", "rename")


def prepareUiData(runId):
	"""Seed the source (and existing target) tags the UI test drives, and write the UI test CSV."""
	results = {}
	for name, sourceProvider, targetProvider in UI_SQL_CASES:
		tagPath = "ui/%s/%s" % (runId, name)
		results[name] = _seedAndWait(sourceProvider, "hmsrc", tagPath)
		if targetProvider:
			results[name + "Target"] = _seedAndWait(targetProvider, "hmtgt", tagPath, count=1, endMs=_nowMs() - DAY_MS / 2)
	for name in UI_CORE_CASES:
		results[name] = _seedAndWait("Core", "hmsrc", "ui/%s/%s" % (runId, name))
	folder = OUT + "/csv"
	java.io.File(folder).mkdirs()
	startMs = _nowMs() - 10 * DAY_MS
	lines = ["DATE,TIME,Value"]
	for index in range(300):
		stamp = system.date.fromMillis(startMs + index * 60000L)
		lines.append("%s,%s,%s" % (system.date.format(stamp, "M/d/yyyy"), system.date.format(stamp, "H:mm:ss.SSS"), index * 1.5))
	system.file.writeFile(folder + "/ui_%s.csv" % runId, "\n".join(lines) + "\n")
	results["csv"] = folder + "/ui_%s.csv" % runId
	_write("ui_" + runId, results)
	return results


def uiCounts(runId):
	"""Count what the UI test wrote to each target."""
	ownSystem = _gc().getSystemName()
	counts = {
		"sameDb": _sqlTagCount("pgHist", "hmtgt", "ui/%s/sameDb" % runId),
		"crossDb": _sqlTagCount("mySQLHist", "hmtgt", "ui/%s/crossDb" % runId),
		"sqlToHist": countRaw(_path("Core", ownSystem, "ui/%s/sqlToHistOut" % runId)),
		"native": _sqlTagCount("pgHist", ownSystem, "ui/%s/nativeOut" % runId),
		"rename": countRaw(_path("Core", "hmsrc", "ui/%s/renamed" % runId)),
		"csv": _sqlTagCount("pgHist", ownSystem, "ui/%s/csvOut" % runId),
	}
	_write("uiCounts_" + runId, counts)
	return counts


def diffPaths(sourcePath, targetPath, startMs=None, endMs=None):
	"""Timestamps (ms) present in sourcePath but missing from targetPath, from raw historian reads."""
	start = system.date.fromMillis(long(startMs or (_nowMs() - 400 * DAY_MS)))
	end = system.date.fromMillis(long(endMs or (_nowMs() + DAY_MS)))
	def stamps(path):
		dataset = system.historian.queryRawPoints(paths=[path], startTime=start, endTime=end, returnFormat="TALL")
		column = list(dataset.getColumnNames()).index("timestamp")
		return set([system.date.toMillis(dataset.getValueAt(row, column)) for row in range(dataset.getRowCount())])
	source = stamps(sourcePath)
	target = stamps(targetPath)
	missing = sorted(source - target)
	result = {"source": len(source), "target": len(target), "missing": [str(system.date.fromMillis(ms)) for ms in missing][:20],
		"extra": len(target - source)}
	_write("diff", result)
	return result


def testNativeBoundaries(runId, sourceProvider="Core", targetProvider="pgHist"):
	"""Historian to Historian with every read-window boundary on a source point; every point must copy once."""
	tagPath = "boundary/%s/source" % runId
	endMs = _nowMs() - DAY_MS
	_seedAndWait(sourceProvider, "hmsrc", tagPath, count=200, endMs=endMs)
	firstMs = endMs - 199 * 10800000L
	ownSystem = _gc().getSystemName()
	targetTag = "boundary/%s/target" % runId
	config = {"targetHistoryProvider": targetProvider, "targetTagProvider": "default", "gatewayName": ownSystem,
		"chunkHours": 3, "batchSize": 1, "startTime": firstMs, "endTime": endMs + 1,
		"tagMapList": [{"sourcePath": _path(sourceProvider, "hmsrc", tagPath), "targetPath": targetTag}]}
	state = runTool("NativeMigrator", config)
	time.sleep(3)
	result = diffPaths(_path(sourceProvider, "hmsrc", tagPath), _path(targetProvider, ownSystem, targetTag))
	result["state"] = _short(state)
	_write("boundary_" + runId, result)
	return result


def rawWindow(path, startMs, endMs):
	"""Raw points the historian returns for [startMs, endMs]: count plus first and last timestamps."""
	dataset = system.historian.queryRawPoints(paths=[path], startTime=system.date.fromMillis(long(startMs)),
		endTime=system.date.fromMillis(long(endMs)), returnFormat="TALL")
	column = list(dataset.getColumnNames()).index("timestamp")
	stamps = [system.date.toMillis(dataset.getValueAt(row, column)) for row in range(dataset.getRowCount())]
	return {"count": len(stamps), "first": stamps[:3], "last": stamps[-3:]}


def probeNative(runId):
	"""Replay the Historian to Historian window sequence for a UI test tag and report each window's raw read."""
	migrate = exchange.historyMigration.migrate
	path = _path("Core", "hmsrc", "ui/%s/native" % runId)
	everything = rawWindow(path, _nowMs() - 400 * DAY_MS, _nowMs())
	current = long(system.date.toMillis(system.date.getDate(2000, 0, 1)))
	endMs = _nowMs()
	windowMs = 480 * 3600000L
	windows = []
	while current < endMs:
		chunkEnd = min(current + windowMs, endMs)
		result = rawWindow(path, current - 1, chunkEnd + 1)
		inWindow = len([1 for stamp in result["first"] + result["last"] if current <= stamp < chunkEnd])
		if result["count"]:
			windows.append({"start": current, "end": chunkEnd, "count": result["count"], "first": result["first"], "last": result["last"]})
		windowMs = migrate._nextWindow(windowMs, result["count"], 2500)
		current = chunkEnd
	data = {"all": everything, "windows": windows, "sum": sum([w["count"] for w in windows])}
	_write("probe_" + runId, data)
	return {"all": everything["count"], "sum": data["sum"], "windows": len(windows)}


def seedBig(runId, count=60000):
	"""Seed a large Core tag (one point a minute) so a UI test can pause and cancel a running job."""
	tagPath = "ui/%s/big" % runId
	return seed("Core", "hmsrc", [tagPath], count=count, stepMs=60000, name="big_" + runId)


def retireForUi(runId, database="pgHist", systemName="hmsrc", tagPath=None):
	"""Retire a UI test tag (so the Unretire Tags tool has something to restore); return its id and retired value."""
	tagPath = tagPath or "ui/%s/sameDb" % runId
	logicalId = systemMap(database, systemName)["logicalid"]
	identifier = tagId(database, logicalId, tagPath)
	system.db.runPrepUpdate("UPDATE sqlth_te SET retired = ? WHERE id = ?", [_nowMs(), identifier], database)
	return {"id": identifier, "retired": system.db.runScalarPrepQuery("SELECT retired FROM sqlth_te WHERE id = ?", [identifier], database)}


def retiredValue(identifier, database="pgHist"):
	"""The retired column of one sqlth_te row (None when the tag is active)."""
	return system.db.runScalarPrepQuery("SELECT retired FROM sqlth_te WHERE id = ?", [identifier], database)
