## **Before You Migrate**

**Requirements:** Ignition **8.3.8 or newer**. The SQL tools (SQL Internal, SQL Cross-DB and SQL to Historian Migrators) have been tested against MSSQL, PostgreSQL, TimescaleDB, MySQL, MariaDB and SQLite. **Oracle is not supported** by the SQL tools.

* **Take a backup.** Back up the source and target databases first. The SQL tools write directly to historian tables.
* **Test on a copy first.** Run the migration against a copy of production on a test gateway, check the trends, then run it on production.
* **Create the target tags first.** The SQL tools map onto tags that already exist in the target historian. Point the tags at the target historian provider and let each log at least one value. (**Tools > Tag History Configuration** can switch a tag's history provider.)
* **Database permissions.** The database user needs `SELECT`, `INSERT`, `UPDATE` and `DELETE`, plus `CREATE TABLE` / `CREATE INDEX`, because missing partition tables are created on the target.
* **Overlapping timestamps.** A tag can only have one value per millisecond. Rows the target already has are skipped, not overwritten. With *Delete source rows*, a source tag that had skipped rows is kept so nothing is lost.
* **Pre-processed partitions on the target.** Ignition never builds pre-processed (rollup) data for history written into the past, and aggregated trends read pre-processed tables wherever they exist. History migrated into a time range that already has pre-processed tables is stored, but aggregated trends over that range will not show it (raw queries will). Best: migrate before enabling pre-processed partitions on the target. Otherwise, after migrating, delete the target's pre-processed tables (and their `sqlth_partitions` rows, `blocksize > 0`) for the affected range and restart the historian. Those ranges are then read from raw data (correct, but slower). Ignition only regenerates pre-processed data for the current month.
* **TimescaleDB targets.** Disable partitioning on the TimescaleDB historian provider (TimescaleDB does its own chunking), then use *Convert target to TimescaleDB hypertable* in the SQL Cross-DB Migrator.
