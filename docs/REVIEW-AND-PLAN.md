# History Migration — Review & Optimization Plan

Branch: `tgoetz/ClaudeReviewAndOptimize` · Started 2026-12-02 · Lab gateway: `histcentral83` (8.3.11)

Inputs: field demo feedback (MSSQL → TimescaleDB migration on a pre-8.3.8 gateway),
GitHub issue #14 ("default provider"), full read of the 8.3 project, Ignition source (via Neo) for
`system.historian`, `system.config`, `system.db` and SQL Historian internals.

## Decisions

| Decision | Choice |
|---|---|
| Minimum version | **8.3.8+** (`system.config.*` first ships in 8.3.8). Tool checks at startup and asks to upgrade. Gateways older than 8.3.8 must upgrade first. |
| Tool state (pause / cancel / resume / benchmarking flag) | **No tags.** Live control in `system.util.getGlobals()`; resume checkpoints keyed by job id in the SQLite audit DB. Fixes issue #14 (hard-coded `[default]` provider). |
| 8.1 support | **Removed**: `gateway-data/histcentral`, `gateway-data/histedge`, 8.1 compose services, every `getVersion` branch and 8.1 API call. |
| Oracle | Kept as-is (still listed unsupported). |

## Findings

### Demo failures — root causes
1. **Historian writes never check the result.** `system.historian.storeDataPoints / storeAnnotations / updateRegisteredNodePath` return a `QualityCode`; a missing/disabled/failed provider comes back as Bad, *not* an exception. Row counters report success while nothing is stored; the "S&F buffer full" retry branch is unreachable. (`Migrate` lines ~373, 869, 1099, 1228, 1327)
2. **Provider lists read config files from one collection folder** (`FileSystem.get83HistoryProviders`). In `dev` mode only providers with a dev overlay appear (lab: only `mariaHist`); in `core` mode an overlay-enabled provider shows DISABLED. Effective config is local > mode > core.
3. **SQL provider option values are database-connection names**, not provider names. They are then used as `histprov:` names, as `historyProvider` on tags (TagHistoryConfig Save), and to build config paths that don't exist. Lab already has a mismatch: provider `sqliteHist` → database `SQLiteHist`. (Issue #14 part 3.)
4. Native source paths are lowercased and the custom-path radio builds 8.1 `/drv:` paths; per-chunk errors are swallowed so the job reports "Complete" with 0 rows.

### Data correctness (MSSQL → Timescale path, partitioning disabled)
5. **No-partition detection is wrong.** Ignition's no-partition row is `sqlth_<sysId>_data` with `end = start + 50 years`; code expects `end ≥ 2100` or `start == 0`, so it misses it and creates monthly tables.
6. **`prepare_timescale_target` runs implicitly** mid-migration: picks the newest `sqlth_partitions` row across *all* drivers incl. pre-processed tables (no `drvid`/`blocksize` filter, `LIMIT` syntax), rewrites its bounds to 0–2100 and converts it to a hypertable.
7. **Cross-DB routes a chunk by its start time only.** A chunk crossing a target partition end writes rows outside that partition's registered window — the gateway never reads them.
8. **`UpdateTagScanClass` rewrites the target tag's `scid`.** The SQL historian sink retires an active `sqlth_te` row whose scan class differs, splitting lineage again on the next live value. The target tag already has the right `scid`.
9. **Destructive deletes:** SQL→Native `delete_source_data` deletes the tag's whole partition after the first chunk, before S&F confirms. Internal migrator always deletes source rows (no toggle).
10. **Resume state leaks across jobs** (tag index stored with no job id; a crash makes the next job skip tags).
11. **Dialect detection:** `getConnectionInfo().DBType` is `MSSQL/POSTGRES/MYSQL/SQLITE/...`; code looks for `"sql server"`, so SQLite is treated as MSSQL. `_mariadb` queries are never used.
12. Missing named queries `Migration/GetTagPath`, `Migration/PurgeRetiredData` (tag path lookup silently returns None).
13. **Pre-processed partitions** (often enabled in production) are never back-filled by Ignition; migrated history in ranges they cover is hidden from trends that allow pre-processed data. Needs documentation and an optional rebuild step.
14. `sqlth_te.created` must be ≤ earliest migrated timestamp (handled) and `retired` must be ≥ latest (not checked).

### UI / runtime
15. Four migrate buttons run the whole migration synchronously on the Perspective event thread (`invokeAsynchronous` commented out): CrossDB, Native, SameCore, SameDB.
16. Error payloads omit `tool/step/totalRows/elapseTime` → KeyError in StatusPopup and Status dock; UI stays at "Please Wait".
17. `NativeMigrationFinished` / `CsvMigrationFinished` sent with session scope to page-only handlers → never received.
18. GetHistoryPath / HistTargetSelection do three full recursive historian crawls per selection in bindings.
19. DeleteSQLHistory disables the tag's history before validating input; ignores the selected gateway.
20. Resume defaults have unit errors (CrossDB `CHUNK_SIZE` 24 ms; Native `batch_size` 12).
21. Logic duplicated across 6–7 views (toolInfo transforms, `histprov:` path builders, connection dropdowns, scan helpers).

### Infrastructure
22. `reset_dbs_services.*` deleted `historymigrator_*` volumes; real names are `historymigration_*` → reset never wiped data. **Fixed** (derives the project name).

### Found during the Phase 2 rewrite
23. **Batch inserts always fell back to row-by-row.** The multi-row INSERT bound `batchSize × 7` parameters (10,000 rows = 70,000). PostgreSQL caps a statement at 32,767 parameters and SQL Server at 2,100, so every batch failed and went through the single-row fallback. That fallback also swallowed every row error silently. This is the likely cause of the slow Timescale run in the demo.
24. **Empty 50-year windows were scanned.** Chunks walked each source partition's registered window plus a day. On a single-table source that window is 50 years, which means about 18,000 empty one-day queries per tag. Chunks now walk the tag's actual MIN/MAX(t_stamp) in each table.
25. **Quality codes.** `dataintegrity` stores legacy DataQuality ints (192 = Good), while `storeDataPoints` takes QualityCode *user codes*. 192 means Good in both. Other legacy values (0, 500, 600, …) are misread unless they are translated with `DataQuality.getQualityFor(int).getQualityCode().getUserCode()`. TALL `queryRawPoints` quality is already a user code (source: Neo, ignition main 80b98b2).
26. **Mirror tables.** Mirror tables built with `SELECT * INTO` (MSSQL) and `CREATE TABLE AS` (SQLite, Oracle) have no primary key and no t_stamp index. Internal now creates tables with the same `CreateSchema_<dialect>` plus index as Cross-DB.
27. **CSV resume.** A crash during the split left a partial chunk folder that a resume treated as the whole file. The split now writes to `.partial` and renames that folder only when the split completes. Unparsable rows are now counted as failed instead of dropped silently.
28. **Annotations duplicated.** Re-running or resuming Cross-DB inserted every annotation again. Each annotation is now checked first (`CrossDB/CountAnnotation`). Internal copies annotations by default and moves them only when `deleteSourceData` is set; previously it always moved them.

### Found during the Phase 4 live test (all fixed and re-tested)
29. **`migrate/code.py` had a UTF-8 BOM** (introduced in Phase 2). The gateway refused to load the module (`no viable alternative at character`), so every tool was dead. The offline compile did not catch it; the file checks now include a BOM scan.
30. **`system.db.execUpdate` called positionally.** Its signature is `(path, parameters, tx, getKey, project)`, so the project name landed in `getKey` ("expected Boolean instance"). `execQuery`/`execScalar` have `project` 4th. All calls now use keyword arguments.
31. **Double-read rows in single-table (TimescaleDB) targets.** The SQL Historian reads each `sqlth_partitions` window with `t_stamp >= start AND t_stamp <= end` and does not de-duplicate rows by table (`DatasourceQueryExecutor.getReadQuery`). Two windows of the same table sharing an endpoint returned a row on that endpoint twice. Registered windows are now stored 1 ms short on a shared endpoint, and read back as contiguous. A window registered by an earlier build can be repaired with `UPDATE sqlth_partitions SET end_time = end_time - 1` on the earlier row.
32. **Internal "delete source" could lose data.** The copy skips timestamps the target already has; the delete then removed the whole source range anyway. The delete now runs only when every source row in the window was copied (`DataWiper/CountTagRows`, same transaction); otherwise the source tag is kept, not retired, and the job warns.
33. **SQL Historian browse returns `/drv:GW:TP:` paths on 8.3**, which `parseHistoryPath` did not read, and `prov:` was matched inside `histprov:`. Target pickers would have had no systems or tag providers. `parseHistoryPath` handles both forms; `browseHistorian` returns canonical `/sys:/prov:` paths.
34. **Core Historian store calls cost ~1–2 s each.** SQL to Core stored once per 1-day window (90 days of 3-hourly data took >150 s). SqlToNative and Native now adapt the window to the data (double while sparse, halve when dense, capped at 31 days): the same copy takes 4 s.
35. **Cross-DB counted rows sent, not inserted.** A re-run reported 720 rows for 0 inserted. It now reports the statement's insert count.
36. A project save or scan during a job can briefly expose a named query with no parameters ("Parameter mismatch. Expected: []"). The job stops with status Error and resumes cleanly from its checkpoint (tested).

### Found during the UI test (Playwright, fixed and re-tested)
37. **A rejected config became a resumable job.** Input validation ran inside the job thread, so a bad mapping (for example the same database as source and target in Cross-DB) finished as status Error. The button then read "Resume Migration", and resume replays the saved inputs, so correcting the mapping and retrying repeated the same error until the user found Reset Tool. `startMigration` now builds the migrator on the caller's thread first: a bad config is reported as "Not started" and leaves no job behind.
38. CSV tool: "CVS File Location" and "Delete Origanal CSV" typos; the target-path preview label showed `histprov:None:/sys:None:...` before anything was selected (now hidden until the path is complete).

## system.config replacement map

| Today | Replacement |
|---|---|
| `FileSystem.get83HistoryProviders / getHistoryProviderType / getProviderDb / get83HistoryProviderStatus` (file reads per mode) | `system.config.getResources(moduleId="com.inductiveautomation.historian", typeId="historian-provider")` → `getName()`, `isEnabled()`, `getConfig()["profile"]["type"]`, `getConfig()["settings"]["database"]` (blank ⇒ provider name), `settings.partition.{enabled,optimized,...}` |
| `configEdit` writes + `scanFileSystem` (`IgnitionGateway…requestScan()`) | `system.config.replace(..., signature=r.getSignature())` — no scan needed |
| `_get_db_dialect` via `getConnectionInfo().DBType` string matching | `database-connection` config `translator` (+ `database-driver` `classname` to split MariaDB/MySQL) |
| Timescale "single table" guessing from `sqlth_partitions` | provider `settings.partition.enabled == False` + `sqlth_<sysId>_data` |
| `setupAuditDB` existence checks via `getConnections()` | `system.config.getResource(moduleId="ignition", typeId="database-connection", name=...)` (raises `ValueError` if missing) |
| `system.db.runNamedQuery` (deprecated in 8.3) | `system.db.execQuery / execScalar(path, parameters, tx, project)`, `execUpdate(path, parameters, tx, getKey, project)`: always pass keywords |

## Script library (Phase 2 result)

| Module | Role |
|---|---|
| `exchange.historyMigration.gatewayConfig` | `system.config` readers: historian providers (name, type, database, partition settings), connections + dialect (translator, driver class for MariaDB), tag providers, `setHistoryProviderEnabled`, `checkVersion()` (feature-detects `system.config`/`system.historian`), `buildHistoryPath` / `parseHistoryPath` (case preserved). |
| `exchange.historyMigration.jobs` | Replaces the ToolControl UDT. State in `getGlobals()["exchange"]["historyMigration"]["jobs"]`; checkpoints in `ex_hm_job_state` (SQLite `sqliteBenchMark`), settings in `ex_hm_setting`. `runJob` claims the tool, runs on `invokeAsynchronous`, maps `JobPaused`/`JobCancelled`/errors to final status. A job persisted as Running loads as **Interrupted** (resumable). Each start gets a new job id, so a resume never reuses another job's progress. |
| `exchange.historyMigration.migrate` | One entry point: `startMigration(tool, config, sessionId, resume)`. Config is a JSON dict saved with the job (documented per class). Every historian write goes through `storeDataPoints()`, which checks the QualityCode, retries with backoff and raises. `PartitionRouter` finds the target window for each timestamp or registers one (extra rows for a single table; never rewrites existing rows). Chunks are clipped to the target window. Inserts are capped per driver (see finding 23) and duplicate-safe on every dialect. Lineage: `created` lowered to the first migrated value; a target retired before the last value raises a warning. Timescale is an explicit `prepareTimescale` opt-in that only runs on single-table targets. Source deletes are opt-in, per range, and happen only after the write succeeds. |
| `exchange.historyMigration.fileSystem` | Only `listAllFolders` / `listAllFiles` (CSV file picker). |

Named queries: added `CrossDB/CreateTimestampIndex`, `CrossDB/CountAnnotation`, `Migration/CopyAnnotations`, `Migration/GetTagEntity`; `ConsolidateTagData` is now time-bounded; `CreateSchema_*` are single statements; `TimescalePrep/CreateHypertable` casts to `regclass`; `DataWiper/GetPartitions` skips pre-processed tables. Removed `Migration/Mirror/*`, `CreateMirrorTable`, `UpdateTagScanClass`, `GetCreatedDate`, `DeleteSourceData`, `CrossDB/CreateIndex_mysql`, `TimescalePrep/GetActivePartition`, `UpdatePartitionBounds`, `Setup/SetupAuditTable` (the jobs module owns the audit DDL). All four modules compile under the gateway's Jython 2.7.4.

## Work plan

- [x] Phase 1 — Remove 8.1 tree, 8.1 compose services/vars; fix reset scripts.
- [x] Phase 2 — Script library (above). Fixes findings 1, 5–12, 14, 23–28.
- [x] Phase 3 — Views (21 patched, 209 view scripts compile under the gateway's Jython 2.7; project loads with no errors):
  - Migrate buttons build a config dict and call `migrate.startFromUi` (resumes a paused/interrupted/failed job with its saved inputs, otherwise validates and starts). Tool state is a 1 s `jobs.getState(tool, 'none')` poll; the UDT tag bindings are gone.
  - `exchange.historyMigration.jobFinished` handlers replace the per-tool `XFinished` handlers and re-send `refreshRadios` with page scope (the session-scope send never reached the page-scoped handlers).
  - New options: CrossDB "Convert target to TimescaleDB hypertable", SameDB "Delete source rows after copying" (default is copy only).
  - Provider vs database: historian dropdowns list provider names (`getHistoryProviderOptions`), database dropdowns list connections with the providers that use them. TagHistoryConfig now writes provider names into tags.
  - Target pickers: one historian crawl per provider; this gateway's system name and its tag providers are always offered, so an empty historian can be a target (issue #14 "didn't populate").
  - Paths: every builder uses `gatewayConfig.buildHistoryPath` / `historyPathForDatabase`; no `/drv:` and no lowercasing (Core paths are case sensitive).
  - toolControl: Pause / Cancel / Reset wired to `jobs`. Status dock reads `jobs.getState`; "Apply" edits a paused job's scalar inputs via `jobs.updateConfig`. Header/Main readiness from `checkVersion` + `isAuditDatabaseReady`.
  - DeleteSQLHistory validates first, only disables history for tags on this gateway, and runs the delete asynchronously.
  - `Templates/HistorySwitch` → `Templates/HistoryCompare` (demo buttons removed); `Templates/scanFileSystem` and `UI/GetTagLineage` deleted. `GetTagsByLogicalId` already compares an Int4 `= 1`, which works on every dialect.
- [x] Phase 4 — Live test on `histcentral83` (8.3.11), library driven through `shared/gateway-api/run-script.sh` with `tests/live/selfTest.py`. Every result checked with direct SQL counts **and** `system.historian.queryRawPoints` (what a trend reads). Findings 29–36 fixed and re-tested.
  - Internal: all six databases (PostgreSQL, MSSQL, MySQL, MariaDB, SQLite, TimescaleDB), 720 rows each, exact.
  - Cross-DB: ring pg→mssql→mysql→maria→sqlite→timescale→pg, exact; Timescale hypertable conversion; 100,000 rows pg→MSSQL 3.1 s, pg→MySQL 2.1 s; Internal 100,000 rows 0.6 s.
  - SqlToNative (to MSSQL and Core), Native (to MySQL and Core), CSV (2,500 rows + 1 bad row, 1,000-row chunks, temp folder removed), Virtual (Core rename).
  - Job control: pause → resume, cancel, resume after a failed job, reset/edit refused while running, scalar edit of a paused job, `startFromUi` validation and auto-resume.
  - Re-running Internal, Cross-DB and SqlToNative adds no rows; Core de-duplicates re-sent points.
  - Copy-then-delete (Internal and SqlToNative), retire, `deleteTagHistory` (SQLite, where provider `sqliteHist` ≠ connection `SQLiteHist`), audit DB setup, benchmarking toggle, every library call the views make.
  - `gatewayConfig.setHistoryProviderEnabled` through `system.config.replace`: enable/disable, no-op, unknown name.
  - UI test (headless Chromium via Playwright, real Perspective session): startup popup, all seven tabs, Tools and Check Gateway, Status dock render with no browser console errors and no gateway errors. Internal (pgHist `hmsrc` → `hmtgt`) and Cross-DB (pgHist → mariaHist) driven entirely through the UI: pick database/system/provider, select tags, add mapping, Migrate; status popup reported 720 rows and SQL counts matched. Findings 37–38 fixed and re-tested.
  - Not covered: Oracle (container not running); the SqlToNative, Native, CSV and Virtual screens were opened but not driven end to end through the UI (their library paths were tested above).
  - Note: the SQL Historian adds a point at "now" to raw queries for a tag in the gateway's own system; it is not a stored row.
- [x] Phase 5 — Help text rewritten to match tested behaviour (`aboutMessage.md`, `startupMessage.md`, `allMarkdown.md`; copied into `Main` view custom props): 8.3.8 requirement, job control, delete/retire semantics, pre-processed partition guidance (Ignition never backfills pre-processed data; dropping those tables makes ranges read raw, it does not rebuild them), TimescaleDB setup.
