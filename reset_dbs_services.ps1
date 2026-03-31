# 1. Define your variables as arrays
$SERVICES = "pgHist", "tsHist", "mySqlHist", "mssqlHist", "mssql-init", "mariaHist", "oracleHist", "oracle-init"
$VOLUMES = "historymigrator_pgHist", "historymigrator_tsData", "historymigrator_mssqlncData", "historymigrator_mysqlData", "historymigrator_mariaData", "historymigrator_oracleData"

# 2. Stop and remove the containers
Write-Host "Stopping and removing services..." -ForegroundColor Cyan
docker compose rm -s -f -v $SERVICES

# 3. Remove the named volumes
Write-Host "Deleting named volumes..." -ForegroundColor Cyan
docker volume rm $VOLUMES

# 4. Bring the services back up
Write-Host "Restarting services..." -ForegroundColor Cyan
docker compose up -d $SERVICES

Write-Host "Done! Services are fresh." -ForegroundColor Green