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
ALTER USER SYSTEM ACCOUNT UNLOCK;
ALTER USER SYSTEM IDENTIFIED BY "Ignition123!";
EXIT;
"@

# The command to verify the fix
$verifySql = "EXIT;"

while (-not $isConfigured -and $retryCount -lt $maxRetries) {
    $retryCount++
    
    # Attempt 1: Try to apply the password change using internal 'sysdba' (no password needed)
    $setupSql | docker exec -i oracleHist sqlplus -L -s / as sysdba > $null 2>&1
    
    # Attempt 2: Verify if we can now log in normally with the NEW password
    # This mimics what Ignition is doing.
    $verifyLogon = $verifySql | docker exec -i oracleHist sqlplus -L -s SYSTEM/Ignition123!@localhost:1521/XE 2>&1
    
    if ($verifyLogon -match "Connected to") {
        Write-Host "Success! Oracle is accepting 'Ignition123!' connections." -ForegroundColor Green
        $isConfigured = $true
    } else {
        Write-Host "Oracle not ready or password not applied (Attempt $retryCount/$maxRetries)..." -ForegroundColor Gray
        Start-Sleep -Seconds 15
    }
}

if (-not $isConfigured) {
    Write-Error "Failed to verify Oracle configuration. Check docker logs oracleHist."
}

Write-Host "--- Environment is Ready ---" -ForegroundColor Green