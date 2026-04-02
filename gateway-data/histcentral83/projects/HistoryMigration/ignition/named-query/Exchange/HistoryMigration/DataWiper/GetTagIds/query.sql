SELECT te.id 
FROM sqlth_te te
JOIN sqlth_scinfo sc ON te.scid = sc.id
JOIN sqlth_drv drv ON sc.drvid = drv.id
WHERE te.tagpath = :tagPath 
  AND drv.name = :systemName