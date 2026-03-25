# 1. Define your variables
$SERVICES = "pgHist", "tsHist", "mySqlHist", "mssqlHist", "mssql-init", "mariaHist", "oracleHist"
$VOLUMES = "historymigrator_pgHist", "historymigrator_tsData", "historymigrator_mssqlncData", "historymigrator_mysqlData", "historymigrator_mariaData", "historymigrator_oracleData"

# 2. Stop and remove the containers
Write-Host "--- Resetting Environment ---" -ForegroundColor Cyan
docker compose rm -s -f -v $SERVICES
docker volume rm $VOLUMES

# 3. Bring the services back up
Write-Host "--- Restarting services ---" -ForegroundColor Cyan
docker compose up -d $SERVICES

# 4. Wait for Oracle and Apply Config
Write-Host "--- Configuring Oracle (Handling ORA-01017 / ORA-01034) ---" -ForegroundColor Yellow

$maxRetries = 20
$retryCount = 0
$isConfigured = $false

# The command to fix the account
$setupSql = @"
WHENEVER SQLERROR EXIT FAILURE;
ALTER USER SYSTEM ACCOUNT UNLOCK;
ALTER USER SYSTEM IDENTIFIED BY "Ignition123!";
EXIT;
"@

while (-not $isConfigured -and $retryCount -lt $maxRetries) {
    $retryCount++
    
    # Use -i instead of -it for piping
    # We try to run the setup. If it fails, the loop continues.
    $setupSql | docker exec -i oracleHist sqlplus -s / as sysdba > $null 2>&1
    
    # Verification: Try connecting directly without the @localhost networking layer first
    $verifyLogon = "EXIT;" | docker exec -i oracleHist sqlplus -L -s SYSTEM/Ignition123! 2>&1
    
    if ($verifyLogon -match "Connected to" -or $LASTEXITCODE -eq 0) {
        Write-Host "Success! Oracle is accepting 'Ignition123!' connections." -ForegroundColor Green
        $isConfigured = $true
    } else {
        Write-Host "Oracle not ready (Attempt $retryCount/$maxRetries)..." -ForegroundColor Gray
        Start-Sleep -Seconds 20 # Oracle needs more than 15s usually
    }
}

Write-Host "--- Environment is Ready ---" -ForegroundColor Green