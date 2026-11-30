#!/bin/sh
# Grafana's entrypoint in this image: STATS_DATABASE_URL (postgresql://user:password@host/db,
# deploy/secrets/database.env) → STATS_DB_USER and STATS_DB_PASSWORD for the provisioned data
# source "umami" (grafana/provisioning/datasources). The password is URL-safe (vps-infra's
# new_project_secrets.py), so no decoding is needed.
#
# STATS_TELEGRAM_CHAT_ID → the Telegram contact point (grafana/alerting.py): the provisioning is
# copied to a writable place and the chat id written in as a string. Then Grafana's own /run.sh.
#
# Our own commands pass straight through: the deploy's migrate step runs `stats-migrate` in a
# one-shot container of this image (deploy/project.toml).
case "${1:-}" in
  stats-*) exec "$@" ;;
esac
if [ -n "${STATS_DATABASE_URL:-}" ]; then
  creds=${STATS_DATABASE_URL#*://}
  creds=${creds%%@*}
  STATS_DB_USER=${creds%%:*}
  STATS_DB_PASSWORD=${creds#*:}
  export STATS_DB_USER STATS_DB_PASSWORD
fi
if [ -n "${STATS_TELEGRAM_CHAT_ID:-}" ]; then
  case "$STATS_TELEGRAM_CHAT_ID" in
    *[!0-9-]* | -*-* | *?-*)
      echo "stats-grafana: STATS_TELEGRAM_CHAT_ID is not a Telegram chat id" >&2
      exit 1
      ;;
  esac
  rendered=/tmp/stats-provisioning
  rm -rf "$rendered" && cp -R /etc/grafana/provisioning "$rendered"
  sed -i "s/@@STATS_TELEGRAM_CHAT_ID@@/$STATS_TELEGRAM_CHAT_ID/g" "$rendered/alerting/alerting.yaml"
  export GF_PATHS_PROVISIONING="$rendered"
fi
exec /run.sh "$@"
