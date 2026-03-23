SELECT 
    l.id AS logicalid, 
    p.id AS physicalid, 
    l.provider 
FROM sqlth_drv l 
JOIN sqlth_drv p ON l.name = p.name 
WHERE l.name = :gatewayName AND l.provider IS NOT NULL AND p.provider IS NULL