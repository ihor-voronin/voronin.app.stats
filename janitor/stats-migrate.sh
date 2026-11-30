#!/bin/sh
# The deploy's migrate step (deploy/project.toml → vps-infra deploy_app.py): a one-shot
# container of this image on the `pg` network, as the owner role (STATS_DATABASE_URL from
# deploy/secrets/migrate.env), before `docker compose up -d`.
#
# GlitchTip needed the owner's default search_path in this database pointed at its schema. It
# left the stack (2026-11-30), so the setting goes back to the default. The schemas umami and
# glitchtip with their data stay until the owner decides to drop them. Idempotent.
set -eu
psql "$STATS_DATABASE_URL" -qAt -v ON_ERROR_STOP=1 <<'SQL'
ALTER ROLE CURRENT_USER IN DATABASE stats RESET search_path;
SQL
echo "stats-migrate: the owner's search_path in stats is the default"
