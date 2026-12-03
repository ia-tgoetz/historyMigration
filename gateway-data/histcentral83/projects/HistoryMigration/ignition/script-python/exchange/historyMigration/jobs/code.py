"""Job state for the History Migration tools (pause, cancel, resume, progress).

Replaces the ToolControl UDT. Live control flags live in the gateway globals
(system.util.getGlobals()["exchange"]["historyMigration"]), so no tags are created in the
customer's tag providers. Resume checkpoints are persisted to the audit database
(ex_hm_job_state) so a paused or interrupted job survives a gateway restart.

Each tool has at most one job at a time. A job is identified by a jobId; starting a new
job clears the previous checkpoint, so resume state can never leak into a different run.
"""
import threading
import java.lang
import java.lang.management
import java.util

logger = system.util.getLogger("exchange.historyMigration.script.jobs.Jobs")

AUDIT_DATABASE = "sqliteBenchMark"
AUDIT_CONNECT_URL = "jdbc:sqlite:${data}/sqliteBenchMark.db"
AUDIT_DRIVER = "SQLite"
CHECKPOINT_INTERVAL_MS = 3000
TOOLS = ["InternalMigrator", "CrossDBMigrator", "CsvMigrator", "SqlToNative", "NativeMigrator", "VirtualMigrator"]
# The names users see; keep them identical in tab labels, help text and status displays
TOOL_LABELS = {
	"InternalMigrator": "SQL Internal Migrator",
	"VirtualMigrator": "Core Historian Rename",
	"CrossDBMigrator": "SQL Cross-DB Migrator",
	"SqlToNative": "SQL to Historian Migrator",
	"NativeMigrator": "Historian to Historian Migrator",
	"CsvMigrator": "CSV Import",
}

STATUS_IDLE = "Idle"
STATUS_RUNNING = "Running"
STATUS_PAUSED = "Paused"
STATUS_CANCELLED = "Cancelled"
STATUS_COMPLETE = "Complete"
STATUS_ERROR = "Error"
STATUS_INTERRUPTED = "Interrupted"
RESUMABLE_STATUSES = (STATUS_PAUSED, STATUS_INTERRUPTED, STATUS_ERROR)

_lock = threading.RLock()


class JobPaused(Exception):
	"""Raised inside a migration loop when the user pauses the job."""


class JobCancelled(Exception):
	"""Raised inside a migration loop when the user cancels the job."""


def _resourceGlobals():
	"""Return this resource's dictionary in the gateway globals."""
	globalsDict = system.util.getGlobals()
	return globalsDict.setdefault("exchange", {}).setdefault("historyMigration", {})


def _blankState(tool):
	"""Return the state of a tool that has never run (status Idle, no job id)."""
	return {
		"tool": tool,
		"jobId": None,
		"status": STATUS_IDLE,
		"pauseRequested": False,
		"cancelRequested": False,
		"tagIndex": 0,
		"lastTimestamp": None,
		"totalRows": 0,
		"failedRows": 0,
		"config": {},
		"message": "",
		"startedAt": None,
		"updatedAt": None,
		"lastPersistMs": 0,
	}


def _jobStates():
	"""Return the in-memory state for every tool, loading persisted checkpoints once."""
	resource = _resourceGlobals()
	with _lock:
		states = resource.get("jobs")
		if states is None:
			states = {}
			for tool in TOOLS:
				states[tool] = _blankState(tool)
			for row in _loadPersistedStates():
				if row["tool"] in states:
					states[row["tool"]].update(row)
			resource["jobs"] = states
		return states


def _state(tool):
	"""Return the live (shared, not copied) state of a tool.

	Raises:
		ValueError: If the tool is not one of TOOLS.
	"""
	if tool not in TOOLS:
		raise ValueError("Unknown migration tool '%s'." % tool)
	return _jobStates()[tool]


# =============================================================================
# AUDIT DATABASE
# =============================================================================
def isAuditDatabaseReady():
	"""Return True when the audit connection exists, is enabled, and has the job table."""
	try:
		resource = system.config.getResource(moduleId="ignition", typeId="database-connection", name=AUDIT_DATABASE)
	except ValueError:
		return False
	if not resource.isEnabled():
		return False
	try:
		query = "SELECT name FROM sqlite_master WHERE type='table' AND name=?"
		return system.db.runPrepQuery(query, ["ex_hm_job_state"], AUDIT_DATABASE).getRowCount() > 0
	except:
		return False


def setupAuditDatabase():
	"""Create the SQLite audit connection and tables if they are missing.

	Returns:
		dict: {"ok": bool, "message": str}.
	"""
	try:
		system.config.getResource(moduleId="ignition", typeId="database-connection", name=AUDIT_DATABASE)
	except ValueError:
		system.db.addDatasource(jdbcDriver=AUDIT_DRIVER, name=AUDIT_DATABASE,
			description="Audit log and job checkpoints for the History Migration suite", connectUrl=AUDIT_CONNECT_URL)
		logger.info("Created audit database connection '%s'." % AUDIT_DATABASE)
		# The new connection needs a moment to come up before DDL can run
		for attempt in range(20):
			try:
				system.db.runPrepQuery("SELECT 1", [], AUDIT_DATABASE)
				break
			except:
				java.lang.Thread.sleep(500)
	statements = [
		"""CREATE TABLE IF NOT EXISTS migration_audit_log (
			id INTEGER PRIMARY KEY AUTOINCREMENT,
			created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
			tool TEXT, source_name TEXT, source_type TEXT, target_name TEXT, target_type TEXT,
			elapsed_ms INTEGER, rows_migrated INTEGER, os_cpu_pct REAL, os_mem_used_mb REAL, config_settings TEXT)""",
		"""CREATE TABLE IF NOT EXISTS ex_hm_job_state (
			id INTEGER PRIMARY KEY AUTOINCREMENT,
			tool TEXT NOT NULL UNIQUE,
			job_id TEXT, status TEXT, config_json TEXT,
			tag_index INTEGER, last_timestamp INTEGER, total_rows INTEGER, failed_rows INTEGER,
			message TEXT, started_at INTEGER, updated_at INTEGER)""",
		"""CREATE TABLE IF NOT EXISTS ex_hm_setting (
			id INTEGER PRIMARY KEY AUTOINCREMENT,
			setting_key TEXT NOT NULL UNIQUE,
			setting_value TEXT)""",
	]
	try:
		for statement in statements:
			system.db.runPrepUpdate(statement, [], AUDIT_DATABASE)
	except:
		import sys
		message = "Audit database setup failed: %s" % str(sys.exc_info()[1])
		logger.error(message)
		return {"ok": False, "message": message}
	return {"ok": True, "message": "Audit database ready."}


def _loadPersistedStates():
	"""Read checkpoints from the audit DB. A job persisted as Running was interrupted."""
	if not isAuditDatabaseReady():
		return []
	rows = []
	try:
		data = system.db.runPrepQuery("SELECT tool, job_id, status, config_json, tag_index, last_timestamp, total_rows, failed_rows, message, started_at, updated_at FROM ex_hm_job_state", [], AUDIT_DATABASE)
	except:
		import sys
		logger.warn("Could not load job checkpoints: %s" % str(sys.exc_info()[1]))
		return []
	for row in data:
		status = row["status"] or STATUS_IDLE
		if status == STATUS_RUNNING:
			status = STATUS_INTERRUPTED
		rows.append({
			"tool": row["tool"],
			"jobId": row["job_id"],
			"status": status,
			"config": system.util.jsonDecode(row["config_json"]) if row["config_json"] else {},
			"tagIndex": row["tag_index"] or 0,
			"lastTimestamp": row["last_timestamp"],
			"totalRows": row["total_rows"] or 0,
			"failedRows": row["failed_rows"] or 0,
			"message": row["message"] or "",
			"startedAt": row["started_at"],
			"updatedAt": row["updated_at"],
		})
	return rows


def _persist(state):
	"""Write one tool's checkpoint to the audit DB (best effort)."""
	if not isAuditDatabaseReady():
		return
	nowMs = system.date.toMillis(system.date.now())
	query = """INSERT INTO ex_hm_job_state (tool, job_id, status, config_json, tag_index, last_timestamp, total_rows, failed_rows, message, started_at, updated_at)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
		ON CONFLICT(tool) DO UPDATE SET job_id=excluded.job_id, status=excluded.status, config_json=excluded.config_json,
		tag_index=excluded.tag_index, last_timestamp=excluded.last_timestamp, total_rows=excluded.total_rows,
		failed_rows=excluded.failed_rows, message=excluded.message, started_at=excluded.started_at, updated_at=excluded.updated_at"""
	arguments = [state["tool"], state["jobId"], state["status"], system.util.jsonEncode(state["config"] or {}),
		state["tagIndex"], state["lastTimestamp"], state["totalRows"], state["failedRows"], state["message"],
		state["startedAt"], nowMs]
	try:
		system.db.runPrepUpdate(query, arguments, AUDIT_DATABASE)
		state["lastPersistMs"] = nowMs
	except:
		import sys
		logger.warn("Could not persist checkpoint for %s: %s" % (state["tool"], str(sys.exc_info()[1])))


# =============================================================================
# PUBLIC API (called from views and migrators)
# =============================================================================
def getState(tool, configMode="full"):
	"""Return a copy of a tool's job state, safe to bind to a view.

	Args:
		tool (str): Tool name from TOOLS.
		configMode (str): "full" returns the saved inputs, "scalars" drops list and dict inputs
			(such as tagMapList), "none" drops the inputs. Views that poll use "none".

	Returns:
		dict: tool, jobId, status, pauseRequested, cancelRequested, tagIndex, lastTimestamp,
		totalRows, failedRows, config, message, startedAt, updatedAt, canResume, isRunning.
	"""
	with _lock:
		state = dict(_state(tool))
		config = dict(state.get("config") or {})
	if configMode == "none":
		config = {}
	elif configMode == "scalars":
		config = dict([(key, value) for key, value in config.items() if not isinstance(value, (list, tuple, dict))])
	state["config"] = config
	state.pop("lastPersistMs", None)
	state["isRunning"] = state["status"] == STATUS_RUNNING
	state["canResume"] = state["status"] in RESUMABLE_STATUSES and state["jobId"] is not None
	return state


def getAllStates():
	"""Return getState() for every tool.

	Not used by the views; kept as public API for scripts and the live test harness.
	"""
	return [getState(tool) for tool in TOOLS]


def getToolLabel(tool):
	"""Return the name users see for a tool (the tool key if it has none)."""
	return TOOL_LABELS.get(tool, tool)


def getToolOptions():
	"""Return dropdown options for every tool, labelled with the names users see."""
	return [{"value": tool, "label": getToolLabel(tool)} for tool in TOOLS]


def describeJob(state):
	"""Return a one-line, human-readable summary of a job state (as returned by getState).

	Args:
		state (dict): A getState() result. None or an empty dict reads as no job.

	Returns:
		str: For example "Running: 12,500 rows copied." or "Paused: 800 rows copied. Click Resume to continue."
	"""
	if not state or state.get("jobId") is None:
		return "No job yet. Progress appears here once you start."
	status = state.get("status") or STATUS_IDLE
	rows = "{:,} rows copied".format(int(state.get("totalRows") or 0))
	failed = int(state.get("failedRows") or 0)
	if failed:
		rows += ", {:,} rejected".format(failed)
	message = (state.get("message") or "").strip()
	if status == STATUS_RUNNING:
		if state.get("pauseRequested"):
			return "Pausing at the next checkpoint: %s." % rows
		if state.get("cancelRequested"):
			return "Cancelling at the next checkpoint: %s." % rows
		return "Running: %s." % rows
	if status == STATUS_COMPLETE:
		return message or ("Complete: %s." % rows)
	if status in RESUMABLE_STATUSES:
		detail = (" " + message) if message and status == STATUS_ERROR else ""
		return "%s: %s.%s Click Resume to continue from the last checkpoint, or Reset to start over." % (status, rows, detail)
	if status == STATUS_CANCELLED:
		return "Cancelled: %s. Reset the tool to start a new job." % rows
	return message or status



def formatDuration(milliseconds):
	"""Return a duration as text, for example "850 ms", "12.4 s" or "3 min 05 s".

	Args:
		milliseconds (int): Duration in milliseconds. None reads as 0.

	Returns:
		str: The duration with units.
	"""
	milliseconds = int(milliseconds or 0)
	if milliseconds < 1000:
		return "%d ms" % milliseconds
	seconds = milliseconds / 1000.0
	if seconds < 60:
		return "%.1f s" % seconds
	minutes, seconds = divmod(int(seconds), 60)
	if minutes < 60:
		return "%d min %02d s" % (minutes, seconds)
	hours, minutes = divmod(minutes, 60)
	return "%d h %02d min" % (hours, minutes)


def describeProgress(payload):
	"""Return label/text rows for a jobProgress message, ready for a StatusRow repeater.

	Args:
		payload (dict): An exchange.historyMigration.jobProgress payload (tool, status, step,
			message, totalRows, failedRows, elapsedMs).

	Returns:
		list: [{"label": str, "text": str}, ...] in display order; missing values are left out.
	"""
	payload = payload or {}
	elapsedMs = payload.get("elapsedMs")
	rows = []
	if payload.get("tool"):
		rows.append({"label": "Tool", "text": getToolLabel(payload.get("tool"))})
	for key, label in (("status", "Status"), ("step", "Step"), ("message", "Message")):
		if payload.get(key) not in (None, ""):
			rows.append({"label": label, "text": payload.get(key)})
	if payload.get("totalRows") is not None:
		rows.append({"label": "Rows Copied", "text": "{:,}".format(int(payload.get("totalRows") or 0))})
	if payload.get("failedRows"):
		rows.append({"label": "Rows Rejected", "text": "{:,}".format(int(payload.get("failedRows")))})
	if elapsedMs:
		rows.append({"label": "Elapsed Time", "text": formatDuration(elapsedMs)})
		if payload.get("totalRows"):
			rate = float(payload.get("totalRows")) / (float(elapsedMs) / 1000.0)
			rows.append({"label": "Rate", "text": "{:,} rows/s".format(int(rate))})
	return rows


# Status dock labels for job state fields
STATE_LABELS = [("status", "Status"), ("message", "Message"), ("jobId", "Job ID"), ("tagIndex", "Tag #"),
	("lastTimestamp", "Last Timestamp"), ("totalRows", "Rows Copied"), ("failedRows", "Rows Rejected"), ("updatedAt", "Updated")]


def describeState(state):
	"""Return label/text rows for a job state (from getState), ready for a StatusRow repeater.

	Args:
		state (dict): A getState() result. None or {} returns no rows.

	Returns:
		list: [{"label": str, "text": value}, ...] with timestamps formatted as yyyy-MM-dd HH:mm:ss.
	"""
	rows = []
	if not state:
		return rows
	for key, label in STATE_LABELS:
		text = state.get(key)
		if key in ("lastTimestamp", "updatedAt") and text:
			text = system.date.format(system.date.fromMillis(long(text)), "yyyy-MM-dd HH:mm:ss")
		elif key == "tagIndex" and text is not None:
			# Stored zero-based; shown as the tag's position in the tag map
			text = int(text) + 1
		elif key in ("totalRows", "failedRows") and text is not None:
			text = "{:,}".format(int(text))
		rows.append({"label": label, "text": text})
	return rows


def getConfigLabel(key):
	"""Return a readable label for a job input key, for example "batchSize" becomes "Batch size".

	Args:
		key (str): A job config key.

	Returns:
		str: The key split at capitals, first letter upper case.
	"""
	words = []
	for char in key or "":
		if char.isupper() and words:
			words.append(" ")
			words.append(char.lower())
		else:
			words.append(char)
	text = "".join(words)
	return text[:1].upper() + text[1:]

def startJob(tool, config, resume=False):
	"""Claim a tool for a new or resumed job.

	Args:
		tool (str): Tool name from TOOLS.
		config (dict): The job's inputs; stored so a resume reuses exactly the same inputs.
		resume (bool): Continue the existing checkpoint instead of starting fresh.

	Returns:
		dict: The job state after claiming. On resume, "config" holds the saved inputs.

	Raises:
		ValueError: If the tool is already running, or resume was requested with nothing to resume.
	"""
	with _lock:
		state = _state(tool)
		if state["status"] == STATUS_RUNNING:
			raise ValueError("%s is already running (job %s)." % (tool, state["jobId"]))
		nowMs = system.date.toMillis(system.date.now())
		if resume:
			if state["status"] not in RESUMABLE_STATUSES or state["jobId"] is None:
				raise ValueError("%s has no paused or interrupted job to resume." % tool)
		else:
			state.update(_blankState(tool))
			state["jobId"] = str(java.util.UUID.randomUUID())
			state["config"] = dict(config or {})
			state["startedAt"] = nowMs
		state["status"] = STATUS_RUNNING
		state["pauseRequested"] = False
		state["cancelRequested"] = False
		state["message"] = "Resumed" if resume else "Started"
		state["updatedAt"] = nowMs
		_persist(state)
		return getState(tool)


def updateConfig(tool, changes):
	"""Change saved scalar inputs (batch size, chunk size, flags) of a paused or interrupted job.

	List and dict inputs (tag maps, system maps) cannot be changed; reset the job instead.

	Args:
		tool (str): Tool name.
		changes (dict): Input name -> new value. Unknown names are ignored.

	Returns:
		dict: The saved inputs after the change.

	Raises:
		ValueError: If the job is not paused, interrupted or failed.
	"""
	with _lock:
		state = _state(tool)
		if state["status"] not in RESUMABLE_STATUSES:
			raise ValueError("%s can only be edited while paused (status %s)." % (tool, state["status"]))
		config = dict(state["config"] or {})
		for key, value in dict(changes or {}).items():
			if key in config and not isinstance(config[key], (list, tuple, dict)):
				config[key] = value
		state["config"] = config
		_persist(state)
		logger.info("%s job %s inputs changed: %s" % (tool, state["jobId"], sorted(dict(changes or {}).keys())))
		return dict(config)


def requestPause(tool):
	"""Ask a running job to stop at its next checkpoint, keeping its progress."""
	with _lock:
		state = _state(tool)
		if state["status"] == STATUS_RUNNING:
			state["pauseRequested"] = True
			return True
		return False


def requestCancel(tool):
	"""Ask a running job to stop at its next checkpoint and discard its progress."""
	with _lock:
		state = _state(tool)
		if state["status"] == STATUS_RUNNING:
			state["cancelRequested"] = True
			return True
		if state["status"] in RESUMABLE_STATUSES:
			resetJob(tool)
			return True
		return False


def resetJob(tool):
	"""Clear a tool's checkpoint. Refuses while the job is running."""
	with _lock:
		state = _state(tool)
		if state["status"] == STATUS_RUNNING:
			raise ValueError("%s is running; pause or cancel it first." % tool)
		state.update(_blankState(tool))
		_persist(state)


def checkControl(tool):
	"""Raise JobPaused / JobCancelled when the user asked the running job to stop."""
	state = _state(tool)
	if state["cancelRequested"]:
		raise JobCancelled(tool)
	if state["pauseRequested"]:
		raise JobPaused(tool)


def checkpoint(tool, tagIndex=None, lastTimestamp=None, totalRows=None, failedRows=None, message=None, force=False):
	"""Record progress. Memory is updated every call; the DB at most every CHECKPOINT_INTERVAL_MS.

	Args:
		tool (str): Tool name.
		tagIndex (int): Index of the tag currently being migrated (resume restarts here).
		lastTimestamp (long): Epoch ms within the current tag already migrated.
		totalRows (int): Rows migrated so far in this job.
		failedRows (int): Rows the target rejected so far in this job.
		message (str): Human-readable progress text.
		force (bool): Persist immediately.
	"""
	with _lock:
		state = _state(tool)
		if tagIndex is not None:
			state["tagIndex"] = tagIndex
		if lastTimestamp is not None or tagIndex is not None:
			state["lastTimestamp"] = lastTimestamp
		if totalRows is not None:
			state["totalRows"] = totalRows
		if failedRows is not None:
			state["failedRows"] = failedRows
		if message is not None:
			state["message"] = message
		nowMs = system.date.toMillis(system.date.now())
		state["updatedAt"] = nowMs
		if force or nowMs - (state.get("lastPersistMs") or 0) >= CHECKPOINT_INTERVAL_MS:
			_persist(state)


def finishJob(tool, status, message="", totalRows=None, failedRows=None):
	"""Mark a job finished. Paused / Error / Interrupted jobs keep their checkpoint for resume.

	Args:
		tool (str): Tool name.
		status (str): One of STATUS_COMPLETE, STATUS_PAUSED, STATUS_CANCELLED, STATUS_ERROR.
		message (str): Final message.
		totalRows (int): Final row count.
		failedRows (int): Final failed-row count.
	"""
	with _lock:
		state = _state(tool)
		state["status"] = status
		state["message"] = message
		state["pauseRequested"] = False
		state["cancelRequested"] = False
		if totalRows is not None:
			state["totalRows"] = totalRows
		if failedRows is not None:
			state["failedRows"] = failedRows
		if status in (STATUS_COMPLETE, STATUS_CANCELLED):
			state["tagIndex"] = 0
			state["lastTimestamp"] = None
		state["updatedAt"] = system.date.toMillis(system.date.now())
		_persist(state)


def runJob(tool, config, work, resume=False, sessionId=None):
	"""Claim a tool and run a migration on a background thread.

	Args:
		tool (str): Tool name from TOOLS.
		config (dict): Job inputs (ignored on resume; the saved inputs are used).
		work (callable): work(state) -> int rows. Receives getState(tool) after claiming.
		resume (bool): Resume the saved checkpoint.
		sessionId (str): Perspective session to receive progress messages.

	Returns:
		dict: The job state right after claiming (status Running).

	Raises:
		ValueError: If the tool is busy or there is nothing to resume.
	"""
	state = startJob(tool, config, resume)

	def execute():
		"""Run the work on the async thread and record how it ended."""
		try:
			work(state)
		except JobPaused:
			finishJob(tool, STATUS_PAUSED, "Paused by user. Resume to continue.")
		except JobCancelled:
			finishJob(tool, STATUS_CANCELLED, "Cancelled by user.")
		except:
			import sys
			error = sys.exc_info()[1]
			logger.error("%s job %s failed: %s" % (tool, state["jobId"], str(error)))
			finishJob(tool, STATUS_ERROR, "Error: %s" % str(error))
		finally:
			# Never leave a job marked Running once its thread has ended
			if getState(tool)["status"] == STATUS_RUNNING:
				finishJob(tool, STATUS_ERROR, "Job thread ended unexpectedly.")
			_notify(tool, sessionId)

	system.util.invokeAsynchronous(execute, description="exchange.historyMigration.%s" % tool)
	return state


def _notify(tool, sessionId):
	"""Send the final job state to the session that started it."""
	state = getState(tool)
	payload = {
		"tool": tool,
		"status": state["status"],
		"step": state["status"],
		"message": state["message"],
		"totalRows": state["totalRows"],
		"failedRows": state["failedRows"],
		"elapsedMs": (state["updatedAt"] or 0) - (state["startedAt"] or 0),
	}
	try:
		if sessionId:
			system.perspective.sendMessage("exchange.historyMigration.jobFinished", payload, scope="session", sessionId=sessionId)
			system.perspective.sendMessage("exchange.historyMigration.jobProgress", payload, scope="session", sessionId=sessionId)
	except:
		import sys
		logger.debug("Could not notify session %s: %s" % (sessionId, str(sys.exc_info()[1])))


# =============================================================================
# SETTINGS + AUDIT LOG
# =============================================================================
def isBenchmarkingEnabled():
	"""Return True when benchmarking rows should be written to the audit log."""
	if not isAuditDatabaseReady():
		return False
	try:
		data = system.db.runPrepQuery("SELECT setting_value FROM ex_hm_setting WHERE setting_key='benchmarkingEnabled'", [], AUDIT_DATABASE)
		return data.getRowCount() == 0 or str(data.getValueAt(0, 0)).lower() == "true"
	except:
		return False


def setBenchmarkingEnabled(enabled):
	"""Persist the benchmarking flag."""
	query = """INSERT INTO ex_hm_setting (setting_key, setting_value) VALUES ('benchmarkingEnabled', ?)
		ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value"""
	system.db.runPrepUpdate(query, ["true" if enabled else "false"], AUDIT_DATABASE)


def logMigrationMetrics(tool, sourceName, sourceType, targetName, targetType, startTime, rowsMigrated, config):
	"""Write one benchmarking row to the audit log when benchmarking is enabled."""
	if not isBenchmarkingEnabled():
		return
	runtime = java.lang.Runtime.getRuntime()
	usedMemoryMb = float(runtime.totalMemory() - runtime.freeMemory()) / (1024.0 * 1024.0)
	cpuPercent = 0.0
	osBean = java.lang.management.ManagementFactory.getOperatingSystemMXBean()
	if hasattr(osBean, "getSystemCpuLoad") and osBean.getSystemCpuLoad() >= 0:
		cpuPercent = float(osBean.getSystemCpuLoad() * 100.0)
	elapsedMs = system.date.millisBetween(startTime, system.date.now())
	query = """INSERT INTO migration_audit_log (tool, source_name, source_type, target_name, target_type, elapsed_ms, rows_migrated, os_cpu_pct, os_mem_used_mb, config_settings)
		VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)"""
	try:
		system.db.runPrepUpdate(query, [tool, sourceName, sourceType, targetName, targetType, elapsedMs, rowsMigrated,
			cpuPercent, usedMemoryMb, system.util.jsonEncode(config or {})], AUDIT_DATABASE)
	except:
		import sys
		logger.warn("Failed to write audit log for %s: %s" % (tool, str(sys.exc_info()[1])))
