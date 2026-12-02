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


def systemMap(database, systemName, tagProvider="default"):
	"""{"physicalid", "logicalid"} of a system/tag provider in a SQL Historian database."""
	rows = system.db.runPrepQuery("SELECT l.id AS logicalid, p.id AS physicalid, l.provider FROM sqlth_drv l "
		"JOIN sqlth_drv p ON l.name = p.name WHERE l.name = ? AND l.provider IS NOT NULL AND p.provider IS NULL", [systemName], database)
	for row in rows:
		if str(row["provider"]).lower() == tagProvider.lower():
			return {"physicalid": row["physicalid"], "logicalid": row["logicalid"], "provider": row["provider"]}
	return None


def tagId(database, logicalId, tagPath):
	rows = system.db.runPrepQuery("SELECT te.id FROM sqlth_te te JOIN sqlth_scinfo s ON te.scid = s.id "
		"WHERE s.drvid = ? AND LOWER(te.tagpath) = LOWER(?) AND te.retired IS NULL ORDER BY te.id DESC", [logicalId, tagPath], database)
	return rows[0][0] if rows.getRowCount() else None


def sqlCount(database, physicalId, tagIdValue):
	"""Rows for a tag id across every partition table of a system (direct SQL)."""
	tables = system.db.runPrepQuery("SELECT DISTINCT pname FROM sqlth_partitions WHERE drvid = ?", [physicalId], database)
	total = 0
	for row in tables:
		total += system.db.runScalarPrepQuery("SELECT COUNT(*) FROM %s WHERE tagid = ?" % row[0], [tagIdValue], database) or 0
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
