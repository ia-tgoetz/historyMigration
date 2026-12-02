#!/bin/bash
# Wipes and recreates the test database containers and their data volumes.
# The Ignition gateway (histcentral83) is left untouched.

SERVICES="pgHist tsHist mySqlHist mssqlHist mssql-init mariaHist oracleHist oracle-init"
VOLUME_KEYS="pgHist tsData mssqlncData mysqlData mariaData oracleData"

# Compose prefixes named volumes with the project name (defaults to the folder name, lowercased).
PROJECT="${COMPOSE_PROJECT_NAME:-$(basename "$(cd "$(dirname "$0")" && pwd)" | tr '[:upper:]' '[:lower:]')}"
VOLUMES=""
for key in $VOLUME_KEYS; do VOLUMES="$VOLUMES ${PROJECT}_${key}"; done

echo "Stopping and removing services..."
docker compose rm -s -f -v $SERVICES

echo "Deleting named volumes:$VOLUMES"
docker volume rm $VOLUMES

echo "Restarting services..."
docker compose up -d $SERVICES

echo "Done! Services are fresh."
