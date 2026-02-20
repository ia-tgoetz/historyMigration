UPDATE sqlth_te 
SET scid = (
    SELECT MIN(id) 
    FROM sqlth_scinfo 
    WHERE drvid = :newLogId
) 
WHERE id = :tagId