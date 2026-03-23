### **The Cross-DB Migrator (`Cross-DB Migrator`)**
**The "Universal Bridge" Tool**<br><br>

**How it works:** This is an ETL (Extract, Transform, Load) tool. It uses a safe "Pump and Dump" strategy: it queries a chunk of data from Database A, pulls it into the Ignition Gateway's memory, translates the data types for the new database dialect, and bulk-inserts it into Database B. To protect your Gateway's memory from crashing, it processes the data in strict 24-hour time chunks and safe batch sizes.<br><br>

**Prerequisite:** History Paths Must Already Exist in the Target Provider. This tool relies on mapping an `oldId` to a `newId`. It does not create new tags in the target database; it only moves historical data into existing ones.<br><br>

- **How to satisfy this:** Before running the migration tool, your system must already be recording data (generating a `newId`) to the Target Tag Provider. You can achieve this in two common ways:<br><br>
	1. **Simple Provider Change:** Open the Designer and simply change the “History Provider” property on your existing tags to point to the new target database.<br><br>
	2. **Gateway Scale-Out (Edge):** Move your tags and device connections to an Edge gateway. As they synchronize across the Gateway Network, Ignition will automatically create a new history provider and log the new IDs within the central historian.<br><br>
    

**When to use it:** Any time the Source and Target are **different database connections** in Ignition, or completely different database platforms.<br><br>

**Example Use Cases:**
- **Platform Upgrades (Rip and Replace):** Your company is migrating away from an aging, on-premise `MySQL` server to a highly available `PostgreSQL` cluster. This tool automatically translates the database dialects and safely moves the historical data across the network from the old server to the new one.
- **Edge to Enterprise Synchronization (Stranded Data):** You had an Ignition Edge node logging locally to a lightweight `SQLite` database during a network outage or as a standalone machine. You now need to push that stranded local history up to the central corporate `MSSQL` historian.
- **Architecture Shifts (e.g., TimescaleDB):** You are moving from standard Ignition monthly partitions (e.g., 12 tables per year) to a modern, single-partition database architecture like a TimescaleDB Hypertable. The tool's "Smart Resolution" seamlessly routes data from dozens of small source tables into the correct, unified target schema.<br><br>

**Important Caveats & Edge Cases:**<br><br>
- **Pre-Processed Partitions:** If your Source database has "Pre-processed Partitions" enabled (which create secondary rollup tables like `sqlt_data_1_2026_02_60`), you must ensure your `GetAllPartitions` query filters them out. Otherwise, the tool will try to migrate them as raw data and fail due to table column differences.
- **Partition Size Mismatches:** If your Source database uses large partitions (e.g., Monthly) but your Target is optimized for smaller ones (e.g., Daily), the script may not find a perfectly matching target partition. As a fallback, it will forcefully create a Monthly table on the Target database to fit the incoming data chunk.
- **Overlapping Data (Duplicate Keys):** Ignition strictly enforces that a tag cannot have two values at the exact same millisecond. Because this tool inserts data in batches, if the "Old Tag" and "New Tag" were logging data at the exact same time during your transition, the overlapping timestamps will cause the database engine to reject the batch. Ensure you are not migrating data into timeframes where the new tag already has data.