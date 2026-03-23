CREATE TABLE {tableName} (
    tagid int,
    intvalue bigint,
    floatvalue double,
    stringvalue varchar(255),
    datevalue datetime,
    dataintegrity int,
    t_stamp bigint,
    PRIMARY KEY (tagid, t_stamp)
);
