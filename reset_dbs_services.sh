#!/bin/bash

# 1. Define your variables
SERVICES="pgHist tsHist mySqlHist mssqlHist mssql-init mariaHist oracleHist oracle-init"
VOLUMES="historymigrator_pgHist historymigrator_tsData historymigrator_mssqlncData historymigrator_mysqlData historymigrator_mariaData historymigrator_oracleData"

# 2. Stop and remove the containers
echo "Stopping and removing services..."
docker compose rm -s -f -v $SERVICES

# 3. Remove the named volumes
echo "Deleting named volumes..."
docker volume rm $VOLUMES

# 4. Bring the services back up
echo "Restarting services..."
docker compose up -d $SERVICES

echo "Done! Services are fresh."