### **The Internal Migrator (`InternalMigrator`)**
**The "High-Speed SQL Native" Tool**<br><br>

**How it works:** This tool operates entirely _inside_ your database engine. It uses lightning-fast `INSERT INTO ... SELECT` SQL commands. Because the data never actually leaves the database server to travel to the Ignition Gateway, it can move millions of rows very quickly.<br><br>

**Prerequisite:** History Paths Must Already Exist in the Target Provider.  This tool relies on mapping an `oldId` to a `newId`. It **does not** create new tags in the target database; it only moves historical data into existing ones.<br><br>
- **How to satisfy this:** Before running the migration tool, you must be recording tag data (`newId`) to the Target Tag Provider. Before running the migration tool, your system must already be recording data (generating a `newId`) to the Target Tag Provider. You can achieve this in two common ways:<br><br>
	1. **Simple Provider Change:** Open the Designer and simply change the "History Provider" property on your existing tags to point to the new target database. 
	2. **Gateway Scale-Out (Edge):** Move your tags and device connections to an Edge gateway. As they synchronize across the Gateway Network, Ignition will automatically create a new history provider and log the new IDs within the central historian.<br><br>

**When to use it:** Any time the Source and Target exist within the **exact same database connection** in Ignition.<br><br>

**Example Use Cases:**

- **Tag Refactoring / UDT Upgrades:** You reorganized your Tag Browser folders (e.g., moving `Line1/Motor/Amps` to `Enterprise/Site/Line1/Motor1/Amps`). Ignition treats this as a brand new tag. You use this tool to stitch the old history onto the new UDT path.
- **Edge Gateway Scale-Out (Architecture Shift):** You recently installed an Ignition Edge gateway on the plant floor to take over device polling from your central gateway. The Edge node pushes its history back to the central server via the Gateway Network, but Ignition logs it under a newly created Edge History Provider. Because both the old central data and the new Edge data reside in the exact same SQL database, you use this tool to map the old central Tag IDs to the new Edge Tag IDs, keeping your long-term trends perfectly unbroken.
- **Lineage Healing (The "Broken Trend" Fix):** A junior engineer accidentally deleted a critical `Tank_Level` tag and recreated it. Now, the Vision/Perspective trend only shows data from today, and years of history are "lost" on the retired Tag ID. You use this tool to merge the retired ID's data directly into the new active ID.
-   **Provider Consolidation (Same DB):** You have two Historical Providers (e.g., `Process_History` and `Packaging_History`) that both point to the same underlying Microsoft SQL Server instance, and you want to merge them into one.