SELECT create_hypertable(CAST(:tableName AS regclass), 't_stamp', chunk_time_interval => 604800000, if_not_exists => TRUE, migrate_data => TRUE)
