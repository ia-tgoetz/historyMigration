UPDATE sqlth_partitions 
SET start_time = 0, 
    end_time = 4102444800000 
WHERE pname = :tableName