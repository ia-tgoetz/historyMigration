SELECT count(extname) 
FROM pg_extension 
WHERE extname = 'timescaledb'