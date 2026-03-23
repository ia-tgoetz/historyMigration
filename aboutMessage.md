## **History Migration Suite**

The Enterprise History Migration Suite is a robust, object-oriented utility designed to safely and efficiently transfer Ignition Tag History data and annotations. Whether you are fixing broken tag lineages, consolidating historical providers, or completely upgrading your database architecture, this suite provides a reliable ETL (Extract, Transform, Load) pipeline directly within the Ignition Gateway.

The suite is powered by two distinct migration engines:

-   **Internal Migrator (High-Speed SQL Native):** Designed for data moving within the _exact same database connection_. It bypasses Gateway memory entirely, utilizing high-speed, database-native `INSERT INTO ... SELECT` commands to merge millions of rows in seconds. Ideal for tag refactoring, UDT upgrades, or healing broken historical trends.
-   **Cross-DB Migrator (Universal Bridge):** Designed for moving data between _different database connections or completely different SQL platforms_ (e.g., MySQL to PostgreSQL, or Edge SQLite to Enterprise MSSQL). It uses a memory-safe, chunked batch-insert strategy. It automatically translates database dialects, generates target schemas on the fly, and routes data into the correct partitions.
**Key Enterprise Features:**
-   **Real-Time UI Feedback:** Deep integration with Perspective session messaging provides operators with live status updates, step tracking, and row counts so the UI never freezes during heavy database operations.
-   **Smart Partition Resolution:** Automatically interrogates target databases to route data into existing partitions, prevents overlapping partition creation, and safely filters out pre-processed rollup tables (where `blocksize > 0`).
-   **Transactional Safety:** All data and annotation movements are wrapped in strict SQL transactions. If a batch fails or hits a duplicate key constraint, the entire chunk rolls back instantly, preventing data corruption or orphaned records.
-   **Universal Compatibility:** Dynamically handles dialect differences for Microsoft SQL Server, PostgreSQL, MySQL/MariaDB, Oracle, and SQLite.

**Core Requirement:** This tool bridges the gap between old and new data sets by mapping Retired Tag IDs to Active Tag IDs. To use it, target tags must already be actively logging to the new destination provider so that the necessary ID mappings exist in the database.