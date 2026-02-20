CREATE TABLE {tableName} (
    tagid int,
    intvalue bigint,
    floatvalue double precision,
    stringvalue varchar(255),
    datevalue timestamp,
    dataintegrity int,
    t_stamp bigint,
    PRIMARY KEY (tagid, t_stamp)
);
CREATE INDEX {tableName}_t_stamp_ndx ON {tableName} (t_stamp);