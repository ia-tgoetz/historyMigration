CREATE TABLE migration_audit_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at DATETIME DEFAULT CURRENT_TIMESTAMP,
    tool TEXT,
    source_name TEXT,
    source_type TEXT,
    target_name TEXT,
    target_type TEXT,
    elapsed_ms INTEGER,
    rows_migrated INTEGER,
    os_cpu_pct REAL,
    os_mem_used_mb REAL,
    config_settings TEXT
);