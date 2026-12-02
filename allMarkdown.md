### **Internal Migrator (`InternalMigrator`)**
**Same database: merge or re-point tag history**

* **What it does:** Copies a tag's history to another tag inside **one database connection**, using `INSERT ... SELECT` that runs entirely on the database server.
* **When to use it:** Renamed or moved tags, UDT restructures, provider or gateway consolidation: anything where source and target live in the same SQL Historian database.
* **How it works:** For each tag it reads only the time span that actually holds data, copies it in windows (default 30 days), and registers partition windows on the target system so the history trends. Annotations are copied too.
* **Options:**
  * **Delete source rows after copying** (off by default). The delete runs in the same transaction as the copy. If any source row shares a timestamp with an existing target row, that row is not copied, so the source is **kept** (not deleted or retired) and the job reports a warning.
  * **Retire source tags** marks the old tag retired when it is done.
* **Guardrails:**
  * The target tag must already exist in the historian (let it log at least one value), so it has an id to map to.
  * Re-running is safe: rows the target already has are skipped.
  * Oracle is not supported.

---

### **Core Historian Virtual Migrator (`VirtualMigrator`)**
**Rename Core Historian paths without moving data**

* **What it does:** Points existing Core Historian history at a new path with `system.historian.updateRegisteredNodePath`. No data is copied.
* **When to use it:** A tag was renamed or moved and its Core Historian history should follow it.
* **How it works:** The history keeps its node and gets a new path. The new path returns all of the history. The old path still answers for the time before the rename.
* **Guardrails:** Source and target must be exact, fully qualified historical paths (`histprov:...:/sys:...:/prov:...:/tag:...`). Core Historian providers only.

---

### **Cross-DB Migrator (`CrossDBMigrator`)**
**SQL Historian to SQL Historian, across databases or platforms**

* **What it does:** Copies tag history from one SQL Historian database to another, for example MSSQL to PostgreSQL or TimescaleDB. Rows go straight from database to database; they do not pass through store and forward.
* **When to use it:** Platform moves, edge-to-enterprise consolidation, moving onto TimescaleDB.
* **How it works:** Reads each tag in time windows (default 1 day), creates any missing partition tables (with Ignition's schema and timestamp index) on the target, and inserts with multi-row statements sized to each database's parameter limit. Measured on a local test gateway: 100,000 rows PostgreSQL to MSSQL in 3 s.
* **Options:**
  * **Convert target to TimescaleDB hypertable:** for a PostgreSQL target with the timescaledb extension and **partitioning disabled** on the target historian provider. Turns the target's single data table into a hypertable before copying.
  * **Retire source tags** when done.
* **Guardrails:**
  * Re-running is safe: rows the target already has are skipped, and the result counts only rows actually inserted.
  * Only raw partitions are read; pre-processed (rollup) tables on the source are ignored.
  * Source data is never deleted by this tool. Oracle is not supported.

---

### **SQL to Historian Migrator (`SqlToNative`)**
**SQL Historian tables into any historian provider**

* **What it does:** Reads SQL Historian rows directly and stores them through `system.historian.storeDataPoints`, so any historian provider can be the target, including the Core Historian.
* **When to use it:** Restoring an offline SQL Historian database, or moving SQL Historian data into the Core Historian.
* **How it works:** Reads each tag in time windows that adapt to the data: sparse history is read in larger windows, dense history in smaller ones, so each store call carries a useful batch. Legacy data-quality values are converted to 8.3 quality codes.
* **Options:** **Delete source rows** after the historian has accepted them; **Retire source tags**.
* **Guardrails:** A rejected store is retried, then the job stops with an error and can be resumed; source rows are only deleted after the historian accepted them.

---

### **Native-to-Anywhere Migrator (`NativeMigrator`)**
**Any historian provider to any historian provider**

* **What it does:** Reads history with `system.historian.queryRawPoints` and stores it with `system.historian.storeDataPoints`. No direct database access is needed.
* **When to use it:** Between provider types (SQL Historian and Core Historian), across the gateway network, or when you have no SQL access to the source.
* **How it works:** Copies each tag between the start and end dates in adaptive time windows. A point on a window boundary is copied once.
* **Guardrails:** Slower than the SQL tools for large volumes, because every point goes through the historian on both sides.

---

### **CSV to Historian Migrator (`CsvMigrator`)**
**Load a CSV export into one historical tag**

* **What it does:** Loads a CSV file with `DATE`, `TIME` and a value column into a historian provider through `system.historian.storeDataPoints`.
* **When to use it:** Legacy or third-party historian exports, offline data loggers.
* **How it works:** Splits the file into temporary chunk files (default 50,000 rows) next to the source file, stores each chunk, and deletes a chunk only after all of its points were accepted. Rows that cannot be parsed are counted as rejected and skipped.
* **Options:** **Delete source file** when every chunk has been stored.
* **Guardrails:** Timestamps are read as `M/d/yyyy H:mm:ss.SSS` plus the selected time zone offset. All points are stored with Good quality.
