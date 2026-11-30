#!/bin/sh
# The deploy's migrate step (deploy/project.toml → vps-infra deploy_app.py): a one-shot
# container of this image on the `pg` network, as the owner role (STATS_DATABASE_URL from
# deploy/secrets/migrate.env), before `docker compose up -d`.
#
# GlitchTip's ORM driver ignores connection options in its URL, so its schema can't be chosen
# there: the owner's default search_path in this database points it at `glitchtip` instead.
# Everything else that connects as the owner names its schema explicitly (Umami's Prisma with
# ?schema=umami, our SQL with umami.* / glitchtip.*). Idempotent.
set -eu
psql "$STATS_DATABASE_URL" -qAt -v ON_ERROR_STOP=1 <<'SQL'
CREATE SCHEMA IF NOT EXISTS glitchtip;
ALTER ROLE CURRENT_USER IN DATABASE stats SET search_path = glitchtip;
SQL
echo "stats-migrate: schema glitchtip, the owner's search_path in stats"
