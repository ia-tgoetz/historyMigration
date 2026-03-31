## **Preparing for Your Data Migration**

Migrating historical data is a major operation. Because this tool performs high-speed, direct SQL inserts behind the scenes, you must prepare your environment to ensure a safe and seamless transfer.

**This tool DOES NOT SUPPORT ORACLE, but has been officially tested against MSSQL, MySQL, Postgres, SQLite, MariaDB, and TimescaleDB.**

**Please complete the following checklist before initiating a migration:**

* **The Golden Rule (❗<u>Take a Database Backup</u>):** Before doing anything, take a full backup of both your Source and Target databases. Because some of the tools directly alters SQL tables and data, you must have a restore point in case of network failures, mapping errors, or unintended overwrites. Proceeding without a backup is done at your own risk.
* **Initialize the Target Tags:** This tool does not create new tags during migration; it only moves data into pre-existing tags. Ensure your tags are already configured to log to the new Target History Provider so Ignition can generate the new Tag IDs and URNs required for the data mapping.
* **Verify Database Permissions:** The database user configured in your Ignition Gateway Connection must have both **DML** (`SELECT`, `INSERT`, `UPDATE`, `DELETE`) and **DDL** (`CREATE TABLE`) privileges. The tool will need to dynamically create new partition tables on the fly.
* **Check for Overlapping Data:** Ensure the "Old Tag" and "New Tag" were not logging data at the exact same time. Ignition strictly enforces a rule that a tag cannot have two values at the exact same millisecond. Overlapping timestamps will cause the database engine to reject the migration batch.
* **Plan for Post-Migration Cleanup:** If your target database already contains pre-processed (rollup) partitions, be aware that migrating raw data into the past will not automatically update those rollups. You may need to drop the target's pre-processed tables after the migration so Ignition can accurately rebuild them.