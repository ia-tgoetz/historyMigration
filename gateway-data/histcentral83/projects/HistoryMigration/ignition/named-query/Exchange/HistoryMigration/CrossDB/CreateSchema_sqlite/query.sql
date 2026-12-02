CREATE TABLE {tableName} (
    tagid INTEGER,
    intvalue INTEGER,
    floatvalue REAL,
    stringvalue TEXT,
    datevalue TEXT,
    dataintegrity INTEGER,
    t_stamp INTEGER,
    PRIMARY KEY (tagid, t_stamp)
)
