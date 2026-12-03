SELECT COUNT(*)
FROM sqlth_annotations
WHERE tagid = :newTagId
  AND start_time = :start
  AND type = :type
  AND annotationid = :annotationId
