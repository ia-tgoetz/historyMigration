SELECT 
    id, 
    tagpath, 
    retired -- Bring this back so the UI can use it for styling
FROM sqlth_te 
WHERE scid IN (SELECT id FROM sqlth_scinfo WHERE drvid = :logicalId) 
AND (retired IS NULL OR :retired = true)
ORDER BY tagpath ASC, created DESC