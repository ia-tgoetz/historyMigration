## **History Migration Suite**

The Enterprise History Migration Suite is a robust, object-oriented utility designed to safely and efficiently transfer Ignition Tag History data and annotations. Whether you are fixing broken tag lineages, consolidating historical providers, ingesting offline CSVs, or completely upgrading your database architecture, this suite provides a reliable ETL (Extract, Transform, Load) pipeline directly within the Ignition Gateway.

The suite is powered by six specialized migration engines:

* **Internal Migrator:** High-speed, database-native transfer within the exact same database connection.
* **Core Historian Virtual Migrator (8.3 only):** Instantly stitches broken URN paths together by modifying metadata without moving physical data.
* **Cross-DB Migrator:** Universal bridge for moving data between different database connections or platforms (e.g., MySQL to PostgreSQL).
* **SQL to Native Migrator:** Pulls raw database rows and officially routes them back through the active Ignition Historian API.
* **Native-to-Anywhere Migrator:** Uses Ignition's Gateway Network APIs to move data from any provider to any provider.
* **CSV to Historian Migrator:** Ingests offline CSV data and safely chunks it through the Gateway's Store & Forward engine.
