INSERT INTO {targetTable} (tagid, intvalue, floatvalue, stringvalue, datevalue, dataintegrity, t_stamp)
SELECT
    :newTagId,
    src.intvalue,
    src.floatvalue,
    src.stringvalue,
    src.datevalue,
    src.dataintegrity,
    src.t_stamp
FROM {sourceTable} src
WHERE src.tagid = :oldTagId
  AND src.t_stamp >= :startTime
  AND src.t_stamp < :endTime
  AND NOT EXISTS (
      SELECT 1
      FROM {targetTable} tgt
      WHERE tgt.tagid = :newTagId
        AND tgt.t_stamp = src.t_stamp
  )
