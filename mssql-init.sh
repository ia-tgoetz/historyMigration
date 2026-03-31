#!/bin/bash

echo "Waiting for SQL Server to initialize..."

# Grab the variables passed from docker-compose, using defaults if they are empty
SA_PASSWORD="${MSSQLNC_SA_PASSWORD:-MSSQLRoot1!}"
DB_NAME="${MSSQLNC_DB:-IgnitionDB}"

# This loop pings the server every 3 seconds until it gets a successful response
until /opt/mssql-tools18/bin/sqlcmd -S mssqlHist -U sa -P "$SA_PASSWORD" -C -Q "SELECT 1" &> /dev/null; do
  echo "SQL Server not ready yet. Waiting 3 seconds..."
  sleep 3
done

echo "SQL Server is online! Running database creation..."
/opt/mssql-tools18/bin/sqlcmd -S mssqlHist -U sa -P "$SA_PASSWORD" -C -Q "IF NOT EXISTS (SELECT * FROM sys.databases WHERE name = '$DB_NAME') BEGIN CREATE DATABASE [$DB_NAME] END"

echo "Database setup complete. Container shutting down."