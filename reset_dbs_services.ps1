# Wipes and recreates the test database containers and their data volumes.
# The Ignition gateway (histcentral83) is left untouched.

$SERVICES = "pgHist", "tsHist", "mySqlHist", "mssqlHist", "mssql-init", "mariaHist", "oracleHist", "oracle-init"
$VOLUME_KEYS = "pgHist", "tsData", "mssqlncData", "mysqlData", "mariaData", "oracleData"

# Compose prefixes named volumes with the project name (defaults to the folder name, lowercased).
$PROJECT = if ($env:COMPOSE_PROJECT_NAME) { $env:COMPOSE_PROJECT_NAME } else { (Split-Path -Leaf $PSScriptRoot).ToLower() }
$VOLUMES = $VOLUME_KEYS | ForEach-Object { "${PROJECT}_$_" }

Write-Host "Stopping and removing services..." -ForegroundColor Cyan
docker compose rm -s -f -v $SERVICES

Write-Host "Deleting named volumes: $($VOLUMES -join ', ')" -ForegroundColor Cyan
docker volume rm $VOLUMES

Write-Host "Restarting services..." -ForegroundColor Cyan
docker compose up -d $SERVICES

Write-Host "Done! Services are fresh." -ForegroundColor Green
