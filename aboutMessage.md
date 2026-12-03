## **History Migration Suite**

Moves Ignition tag history (and annotations) between tags, historian providers and databases, from inside the gateway. Requires **Ignition 8.3.8 or newer**.

| Tool | Use it to |
|---|---|
| **SQL Internal Migrator** | Copy history between tags in the **same** SQL Historian database (renamed tags, UDT changes, consolidations). |
| **Core Historian Rename** | Move Core Historian history to a new tag path without copying data. |
| **SQL Cross-DB Migrator** | Copy SQL Historian history to **another database** or platform, for example SQL Server to TimescaleDB. |
| **SQL to Historian Migrator** | Load SQL Historian tables into **any historian provider**, including the Core Historian. |
| **Historian to Historian Migrator** | Copy history between **any two historian providers**, using only historian functions. |
| **CSV Import** | Load a CSV export into one historical tag. |

Each tab's **(i)** button explains its tool step by step.

**Jobs.** Every tool runs as a background job on the gateway, so you can close the browser while it runs. Progress is saved as it goes. Each tool shows its job in a status line at the bottom, with **Pause**, **Cancel** and **Reset** buttons; the **Status** panel (the handle on the left edge) shows every tool's job in detail. You can:
* **Pause** a running job and **resume** it later.
* **Resume** a job that failed or was interrupted by a gateway restart, from where it stopped.
* **Cancel** a job, or **reset** a tool to discard its saved progress and start again. Both ask you to confirm first.

**Tools menu** (top right):
* **History Charts.** A Power Chart: browse any historian and trend tags, for example to check a migration. Each tool's **Compare History** button opens the same chart with that tool's tag map; select a pair to trend its source and target together.
* **Tag History Configuration.** Edit one tag's history settings: history on or off, history provider, deadband and sample mode.
* **Unretire Tags.** Make a retired SQL Historian tag current again.
* **Configuration Scan.** Make the gateway re-read its configuration and project files after you edit them on disk.
* **Set Up Audit Database.** Create the SQLite audit database that saves job progress, if it is missing.
* **Delete SQL History.** Delete one tag's history from a SQL Historian database.
