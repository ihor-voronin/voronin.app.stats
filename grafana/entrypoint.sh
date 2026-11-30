#!/bin/sh
# Grafana's entrypoint in this image: STATS_DATABASE_URL (postgresql://user:password@host/db,
# deploy/secrets/database.env) → STATS_DB_USER and STATS_DB_PASSWORD for the provisioned data
# source "umami" (grafana/provisioning/datasources). The password is URL-safe (vps-infra's
# new_project_secrets.py), so no decoding is needed. Then Grafana's own /run.sh.
if [ -n "${STATS_DATABASE_URL:-}" ]; then
  creds=${STATS_DATABASE_URL#*://}
  creds=${creds%%@*}
  STATS_DB_USER=${creds%%:*}
  STATS_DB_PASSWORD=${creds#*:}
  export STATS_DB_USER STATS_DB_PASSWORD
fi
exec /run.sh "$@"
