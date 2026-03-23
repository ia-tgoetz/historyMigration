CREATE TABLE {tableName} (
    tagid NUMBER(10),
    intvalue NUMBER(19),
    floatvalue FLOAT(126),
    stringvalue VARCHAR2(255),
    datevalue DATE,
    dataintegrity NUMBER(10),
    t_stamp NUMBER(19),
    CONSTRAINT pk_{tableName} PRIMARY KEY (tagid, t_stamp)
)