#!/bin/bash

echo "--- Configuring Oracle (Handling ORA-01017 / ORA-01034) ---"

maxRetries=20
retryCount=0
isConfigured=false

# Grab the password from the environment, falling back to Ignition123! if not found
DB_PASSWORD="${ORACLE_PASSWORD:-Ignition123!}"

# Inject the variable into the SQL command
setupSql="WHENEVER SQLERROR EXIT FAILURE;\nALTER USER SYSTEM ACCOUNT UNLOCK;\nALTER USER SYSTEM IDENTIFIED BY \"$DB_PASSWORD\";\nEXIT;"

while [ "$isConfigured" = false ] && [ "$retryCount" -lt "$maxRetries" ]; do
  ((retryCount++))
  
  # 1. Run the setup via docker exec using local OS authentication
  echo -e "$setupSql" | docker exec -i oracleHist sqlplus -s / as sysdba > /dev/null 2>&1
  
  # 2. Verification via docker exec (using the DB_PASSWORD variable)
  if echo "EXIT;" | docker exec -i oracleHist sqlplus -L -s SYSTEM/"$DB_PASSWORD" > /dev/null 2>&1; then
    echo "Success! Oracle is accepting connections with the configured password."
    isConfigured=true
  else
    echo "Oracle not ready (Attempt $retryCount/$maxRetries). Waiting 20 seconds..."
    sleep 20
  fi
done

if [ "$isConfigured" = false ]; then
  echo "Failed to configure Oracle after maximum retries."
  exit 1
fi

echo "Oracle setup complete. Container shutting down."