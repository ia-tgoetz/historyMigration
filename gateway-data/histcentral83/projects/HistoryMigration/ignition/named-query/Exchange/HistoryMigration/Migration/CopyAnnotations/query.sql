INSERT INTO sqlth_annotations (tagid, start_time, end_time, type, datavalue, annotationid)
SELECT :newTagId, src.start_time, src.end_time, src.type, src.datavalue, src.annotationid
FROM sqlth_annotations src
WHERE src.tagid = :oldTagId
  AND NOT EXISTS (
      SELECT 1
      FROM sqlth_annotations tgt
      WHERE tgt.tagid = :newTagId
        AND tgt.start_time = src.start_time
        AND tgt.annotationid = src.annotationid
  )
