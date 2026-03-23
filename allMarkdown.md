### **Internal Migrator (`InternalMigrator`)**
**The "High-Speed SQL Native" Tool**
* **What it does:** Operates entirely *inside* your database engine using lightning-fast database-native `INSERT INTO ... SELECT` SQL commands to merge millions of rows in seconds.
* **When to use it:** Any time the Source and Target exist within the **exact same database connection** in Ignition. Perfect for tag refactoring, UDT upgrades, healing broken trends, or Provider consolidations.
* **How it works (Behind the Scenes):** Data never leaves the database server to travel to the Ignition Gateway. It merges the tables internally and cleanly transfers annotations alongside the data.
* **Pro-Tips & Guardrails:** * **Requires Existing Tags:** This tool does *not* create new tags; your target tags must already be actively logging to generate a valid destination ID.
  * **No Oracle Support:** Oracle databases are strictly unsupported for this tool.

---

### **Cross-DB Migrator (`CrossDBMigrator`)**
**The "Universal Bridge" Tool**

* **What it does:** An ETL (Extract, Transform, Load) tool that safely moves historical data across different databases or completely different SQL platforms. 
* **When to use it:** Platform upgrades (e.g., Rip-and-replace from MySQL to PostgreSQL), Edge-to-Enterprise stranded data synchronization, or migrating standard tables into a TimescaleDB Hypertable.
* **How it works (Behind the Scenes):** Uses a safe "Pump and Dump" strategy. It pulls 24-hour time chunks of data into the Gateway's memory, translates the database dialects, and dynamically generates new Target tables on the fly before bulk-inserting the data.
* **Pro-Tips & Guardrails:**
  * **Pre-Processed Partitions:** Ensure your partition queries filter out pre-processed rollup tables (e.g., `sqlt_data_1_2026_02_60`), or the tool will fail due to column mismatches.
  * **Overlapping Data:** Ignition strictly enforces that a tag cannot have two values at the exact same millisecond. If you migrate into a timeframe where the target already has data, the database will reject the batch.

---

### **CSV to Historian Migrator (`CsvMigrator`)**
**The "Offline Ingestion" Tool**

* **What it does:** Ingests raw CSV files containing historical data and routes them directly into the active Ignition Historian engine.
* **When to use it:** Importing legacy machine data, third-party historian backups, or recovering offline data logging where direct SQL injection isn't possible.
* **How it works (Behind the Scenes):** To protect Gateway memory, the script splits massive CSV files into bite-sized temporary chunks (defaulting to 50,000 rows per file). It then parses the timestamps and pushes them through Ignition's Store & Forward engine.
* **Pro-Tips & Guardrails:** * **Cleanup:** If the "Delete Source File" flag is enabled, the script will automatically wipe the temporary chunks and the original CSV off the disk upon completion to save space.

---

### **SQL to Native Historian Migrator (`SqlToHistorianMigrator`)**
**The "Engine Routing" Tool**

* **What it does:** Extracts raw SQL Tag History data and pushes it back into the active Ignition Historian engine using native API calls, rather than direct database queries.
* **When to use it:** Restoring offline database archives or migrating data where a direct SQL-to-SQL transfer isn't viable, forcing the data to be officially processed by the Gateway engine.
* **How it works (Behind the Scenes):** Extracts chunks of data (defaulting to 7-day windows) from the SQL database. It then uses a bulletproof Date Normalizer to convert raw integers into strict Java Date objects (required for Ignition 8.3) and pushes batches of 10,000 rows into the Historian API.
* **Pro-Tips & Guardrails:** * **Store & Forward Bottlenecks:** If you push data faster than your disk can write it, the Store & Forward buffer will fill up. The script will automatically pause for 2 seconds to let the engine flush, but you may need to reduce your Batch Size if this happens frequently.

---

### **Native-to-Anywhere Migrator (`NativeToAnywhereMigrator`)**
**The "Gateway Network" Tool**

* **What it does:** Extracts data from *any* active Ignition History Provider and pushes it into *any* other History Provider using pure Ignition APIs.
* **When to use it:** Moving data across the Gateway Network, shifting from an internal database to a remote one, or when you lack direct SQL access to the underlying tables.
* **How it works (Behind the Scenes):** Queries 4-hour chunks of data from the source system, strictly normalizes the timestamps to satisfy Ignition 8.3 API constraints, and sends it to the target in safe batches of 2,500 rows. 
* **Pro-Tips & Guardrails:** * **Memory Intensive:** Because this tool uses APIs for both extraction and insertion, it relies heavily on Gateway memory. Large date ranges will take time; rely on the UI progress updates to monitor the extraction chunks.

---

### **Core Historian Virtual Migrator (`CoreHistorianVirtualMigrator`)**
**The "Metadata Stitching" Tool**

* **What it does:** Instantly stitches broken history together by updating the internal metadata, without actually moving any physical data rows.
* **When to use it:** Re-organizing folders, renaming tags, or migrating to Ignition 8.3's new URN pathing structure.
* **How it works (Behind the Scenes):** Bypasses the database entirely and maps the `Source` URN directly to the `Target` URN using the native `system.historian.updateRegisteredNodePath` API.
* **Pro-Tips & Guardrails:** * **Speed & Accuracy:** This is the fastest tool in the suite because no data is moved, but it requires *exact* absolute path matching. It processes pure strings and updates the SQL metadata tables in milliseconds.