SELECT MIN(t_stamp) as min_t, MAX(t_stamp) as max_t 
FROM {tableName} 
WHERE tagid = :tagId