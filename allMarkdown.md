### **SQL Internal Migrator**
**Copy history between tags in the same SQL Historian database**

**How to use**
1. **Database:** choose the SQL Historian database.
2. **Source:** choose the system (gateway) and tag provider, then select the tag whose history you want to move.
3. **Target:** choose the system and tag provider, then select the tag that receives the history. The search box fills in the source tag's name to help you find its match.
4. Click **Add Pair to Tag Map**. Repeat steps 2 to 4 for more tags.
5. Choose the options and click **Migrate**. Check the summary and click **Start Migration**. Progress appears in the status line at the bottom of the tool and in the Status panel (left edge).

**What happens**
* Each tag's history is copied on the database server (`INSERT ... SELECT`), so nothing passes through the gateway. Only the time span that actually holds data is read.
* Partition windows are registered on the target system so the copied history shows on trends. Annotations are copied too.

**Options**
* **Retire source tags when done:** marks each source tag retired, so it no longer appears in tag browsing.
* **Delete source rows after copying** (off by default): removes the copied rows in the same transaction. The button then reads **Migrate and Delete Source**. If a source row could not be copied because the target already has a value at that exact time, the source tag is kept (not deleted or retired) and the job warns you.

**Good to know**
* The target tag must already exist in the historian: point the tag at the provider and let it log at least one value.
* Running it again is safe. Rows the target already has are skipped.
* Oracle databases are listed but cannot be selected; the SQL tools do not support Oracle.

---

### **Core Historian Rename**
**Move Core Historian history to a new tag path, without copying data**

**How to use**
1. **Core Historian provider:** choose the provider.
2. **Current path:** choose the system and tag provider, then select the current (old) path.
3. **New path:** enter or select the new path.
4. Click **Add Pair to Tag Map**. Repeat for more tags.
5. Click **Migrate**, check the summary and click **Start Migration**.

**What happens**
* The history keeps its storage and gets the new path (`system.historian.updateRegisteredNodePath`). No data is copied, so it is instant.
* The new path returns all of the history. The old path still answers for the time before the rename.

**Good to know**
* Core Historian providers only. For SQL Historian tags, use the SQL Internal Migrator.

---

### **SQL Cross-DB Migrator**
**Copy SQL Historian history from one database to another**

**How to use**
1. **Source:** choose the source database, system and tag provider, then select a tag.
2. **Target:** choose the target database, system and tag provider, then select the tag that receives the history.
3. Click **Add Pair to Tag Map**. Repeat for more tags.
4. Choose the options and click **Migrate**, check the summary and click **Start Migration**.

**What happens**
* Rows are read from the source in time windows and inserted directly into the target database. They do not pass through store and forward.
* Missing partition tables are created on the target with Ignition's schema and timestamp index. Inserts use multi-row statements sized for each database. Example: 100,000 rows from PostgreSQL to SQL Server took 3 seconds on a test gateway.

**Options**
* **Retire source tags when done.**
* **Convert target to TimescaleDB hypertable:** for a PostgreSQL target with the TimescaleDB extension, whose historian provider has **partitioning disabled**. Converts the target's data table into a hypertable before copying.
* **Batch size:** rows per INSERT statement. **Read window:** hours of history read at a time.

**Good to know**
* The database list includes connections that no historian provider uses, so you can copy from a restored historian database.
* Source data is never deleted by this tool. Running it again is safe, and the result counts only rows actually inserted.
* Only raw history is copied. Pre-processed (rollup) tables are ignored.
* Oracle databases are listed but cannot be selected.

---

### **SQL to Historian Migrator**
**Load SQL Historian tables into any historian provider, including the Core Historian**

**How to use**
1. **Source:** choose the source database, system and tag provider, then select a tag.
2. **Target:** choose the target historian provider, system and tag provider, then select the target tag or type a custom tag path.
3. Click **Add Pair to Tag Map**. Repeat for more tags.
4. Choose the options and click **Migrate**, check the summary and click **Start Migration**.

**What happens**
* Rows are read directly from the SQL Historian tables and stored through `system.historian.storeDataPoints`, so any historian provider can be the target.
* The read window grows while history is sparse and shrinks while it is dense, so every store call carries a useful batch. Legacy quality values are converted to 8.3 quality codes.

**Options**
* **Retire source tags when done.**
* **Delete source rows after copying** (off by default): source rows are deleted only after the target historian has accepted them. The button then reads **Migrate and Delete Source**.
* **Batch size:** points per store call. **Read window:** hours of history read at a time (default 24; a starting value that adapts).

**Good to know**
* Use it to restore an offline SQL Historian database, or to move SQL Historian data into the Core Historian.
* If the historian rejects a batch, it is retried; if it still fails, the job stops with an error and can be resumed.
* Oracle source databases are listed but cannot be selected.

---

### **Historian to Historian Migrator**
**Copy history between any two historian providers**

**How to use**
1. **Source:** choose the historian provider, system and tag provider, set the **start** and **end** dates, then select a tag.
2. **Target:** choose the historian provider, system and tag provider, then select the target tag or type a custom tag path.
3. Click **Add Pair to Tag Map**. Repeat for more tags.
4. Set the batch size and read window, click **Migrate**, check the summary and click **Start Migration**.

**What happens**
* History is read with `system.historian.queryRawPoints` and stored with `system.historian.storeDataPoints`, so no database access is needed on either side.
* A point on a read-window boundary is copied once.

**Good to know**
* Works between any provider types (SQL Historian, Core Historian, Oracle-backed historians, remote historians over the gateway network).
* It is slower than the SQL tools for large volumes, because every point goes through the historian on both sides.
* The source is never changed.

---

### **CSV Import**
**Load a CSV file into one historical tag**

**How to use**
1. **CSV file:** pick the file with the folder button. The file must be on the **gateway server**, not on your computer.
2. **Time zone:** choose the time zone the file's timestamps were recorded in.
3. **Target:** choose the historian provider, system and tag provider, then select the tag or type a custom tag path.
4. **Options:** set the batch size and rows per chunk file, and choose whether to delete the file afterwards.
5. Click **Import CSV**, check the summary and confirm.

**File format**
* A header row, then one row per value. Columns named `DATE` and `TIME`, with the value in the **third** column.
* `DATE` as `M/d/yyyy` and `TIME` as `H:mm:ss.SSS`, for example `3/14/2025,13:05:00.000,42.7`.

**What happens**
* The file is split into temporary chunk files (default 50,000 rows) next to the source file. Each chunk is stored and deleted only after all of its points were accepted, so an interrupted import resumes where it stopped.
* Rows that cannot be read are counted as rejected and skipped. All points are stored with Good quality.

**Options**
* **Batch size:** points per store call.
* **Rows per chunk file:** rows in each temporary chunk file (default 50,000).
* **Delete the CSV file when the import is complete.** The confirm button then reads **Import and Delete File**.
