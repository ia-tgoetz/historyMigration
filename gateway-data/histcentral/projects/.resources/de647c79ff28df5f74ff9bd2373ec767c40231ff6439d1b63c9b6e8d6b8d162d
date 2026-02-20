SELECT id, tagpath, retired
FROM sqlth_te
WHERE scid IN (SELECT id FROM sqlth_scinfo WHERE drvid = :logicalId)
AND (retired IS NULL OR :retired = true)
ORDER BY tagpath ASC, created DESC