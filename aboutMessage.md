## **History Migration Suite**

Moves Ignition tag history (and annotations) between tags, historian providers and databases from inside the gateway. It is built for **Ignition 8.3.8 or newer**: it reads gateway configuration through `system.config` and writes history through `system.historian`.

Six tools:

* **SQL Internal Migrator:** same database; merges or re-points tag history with server-side SQL.
* **Core Historian Virtual Migrator:** renames Core Historian paths without moving data.
* **SQL Cross-DB Migrator:** SQL Historian to SQL Historian across databases and platforms (for example MSSQL to TimescaleDB).
* **SQL to Historian Migrator:** SQL Historian tables into any historian provider, including the Core Historian.
* **Native-to-Anywhere Migrator:** any historian provider to any other, using only historian functions.
* **CSV Import:** loads a CSV export into a historical tag.

Every tool runs as a background job on the gateway. Progress is saved as it goes: you can **pause** and **resume**, a job that fails or is interrupted by a gateway restart can be **resumed** from where it stopped, and **reset** discards saved progress. The Status panel shows each tool's job.
