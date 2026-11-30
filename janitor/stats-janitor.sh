#!/bin/sh
# stats-janitor: what neither cAdvisor nor node_exporter knows, as a node_exporter textfile.
#
#   every 15 s  each container: running, healthcheck state, restarts by Docker, OOM-killed
#               (Docker API over the read-only mounted socket; GET requests only)
#   every 5 min the size of every /opt/<slug> on the host
#   Umami (stage 3), once it answers and then hourly: the admin password from the secrets instead
#               of the seeded one, a website for every domain in STATS_UMAMI_SITES (their ids
#               go to the textfile), and SELECT for stats_app on the tables Grafana reads
#   daily       Umami data older than a year is deleted (voronin.app.brand analytics.md)
#   GlitchTip (stage 4), once its tables exist and then hourly: SELECT for stats_app on the
#               tables Grafana reads, and every project's DSN into the textfile
#               (GlitchTip deletes its own data after GLITCHTIP_RETENTION_DAYS)
#
# Files appear atomically (write, then rename) in /textfile = /opt/stats/textfile on the host,
# which stats-node reads. Metric names start with stats_; `slug` is the container name up to
# the first `-`, as in deploy/scrape.yml.
set -u
umask 022
OUT=${STATS_TEXTFILE_DIR:-/textfile}
OPT=${STATS_OPT_DIR:-/host/opt}
SOCK=${DOCKER_SOCK:-/var/run/docker.sock}
INTERVAL=${STATS_JANITOR_INTERVAL:-15}
DU_EVERY=${STATS_JANITOR_DU_EVERY:-20} # ticks: 20 × 15 s = 5 min
UMAMI_EVERY=${STATS_JANITOR_UMAMI_EVERY:-240} # 1 h
RETENTION_EVERY=${STATS_JANITOR_RETENTION_EVERY:-5760} # 24 h
UMAMI=${STATS_UMAMI_URL:-http://stats-umami:3000}
# Umami's DATABASE_URL (the owner role) without Prisma's own parameters, which psql refuses.
PG_URL=${DATABASE_URL:+${DATABASE_URL%%\?*}}

docker_get() {
  curl -fsS --max-time 10 --unix-socket "$SOCK" "http://localhost$1"
}

write() { # write <name> < content
  cat >"$OUT/.$1.tmp" && mv "$OUT/.$1.tmp" "$OUT/$1.prom"
}

containers() {
  ids=$(docker_get "/containers/json?all=true" | jq -r '.[].Id') || return 1
  {
    echo "# HELP stats_container_up 1 if the container is running."
    echo "# TYPE stats_container_up gauge"
    echo "# HELP stats_container_health 1 healthy, 0 starting, -1 unhealthy, 2 no healthcheck."
    echo "# TYPE stats_container_health gauge"
    echo "# HELP stats_container_restarts Restarts by Docker's restart policy since the container was created."
    echo "# TYPE stats_container_restarts gauge"
    echo "# HELP stats_container_oom_killed 1 if the last exit was the kernel's OOM killer."
    echo "# TYPE stats_container_oom_killed gauge"
    for id in $ids; do
      docker_get "/containers/$id/json" | jq -r '
        (.Name | ltrimstr("/")) as $n
        | ($n | capture("^(?<s>[a-z0-9]+)").s // $n) as $s
        | "name=\"\($n)\",slug=\"\($s)\"" as $l
        | "stats_container_up{\($l)} \(if .State.Running then 1 else 0 end)",
          "stats_container_health{\($l)} \({"healthy": 1, "starting": 0, "unhealthy": -1}[.State.Health.Status // ""] // 2)",
          "stats_container_restarts{\($l)} \(.RestartCount)",
          "stats_container_oom_killed{\($l)} \(if .State.OOMKilled then 1 else 0 end)"'
    done
    echo "# HELP stats_janitor_last_run_timestamp_seconds When this file was written."
    echo "# TYPE stats_janitor_last_run_timestamp_seconds gauge"
    echo "stats_janitor_last_run_timestamp_seconds $(date +%s)"
  } | write containers
}

disk() {
  {
    echo "# HELP stats_opt_bytes Size of /opt/<slug> on the host (du, every 5 min)."
    echo "# TYPE stats_opt_bytes gauge"
    for dir in "$OPT"/*/; do
      [ -d "$dir" ] || continue
      slug=$(basename "$dir")
      bytes=$(du -sb "$dir" 2>/dev/null | cut -f1)
      [ -n "$bytes" ] && echo "stats_opt_bytes{slug=\"$slug\"} $bytes"
    done
  } | write opt
}

umami_login() { # umami_login <password> → token
  jq -n --arg p "$1" '{username: "admin", password: $p}' |
    curl -fsS --max-time 10 -X POST "$UMAMI/api/auth/login" -H "Content-Type: application/json" -d @- |
    jq -er .token
}

umami_api() { # umami_api <token> <method> <path> [json]
  curl -fsS --max-time 10 -X "$2" "$UMAMI$3" -H "Authorization: Bearer $1"     -H "Content-Type: application/json" ${4:+-d "$4"}
}

umami_token() {
  token=$(umami_login "$STATS_UMAMI_ADMIN_PASSWORD" 2>/dev/null) && { echo "$token"; return; }
  # The first start: Umami seeds admin / umami. Its UI and API aren't reachable from outside
  # (deploy/site.caddy routes only the collection), and the password changes right away.
  token=$(umami_login umami 2>/dev/null) || return 1
  jq -n --arg p "$STATS_UMAMI_ADMIN_PASSWORD" '{currentPassword: "umami", newPassword: $p}' |
    umami_api "$token" POST /api/me/password "$(cat)" >/dev/null || return 1
  echo "stats-janitor: Umami's seeded admin password is replaced" >&2
  umami_login "$STATS_UMAMI_ADMIN_PASSWORD"
}

# Grafana reads analytics as stats_app (the data source "umami"): only these tables, never
# users, API keys or 2FA secrets. Umami creates its tables on its first start, so this runs after.
UMAMI_GRANTS="GRANT USAGE ON SCHEMA umami TO stats_app;
GRANT SELECT ON umami.website, umami.website_event, umami.session, umami.event_data,
  umami.session_data TO stats_app;"

umami() {
  [ -n "${STATS_UMAMI_ADMIN_PASSWORD:-}" ] || return 0
  token=$(umami_token) || return 1
  sites=$(umami_api "$token" GET "/api/websites?pageSize=200") || return 1
  for domain in ${STATS_UMAMI_SITES:-}; do
    echo "$sites" | jq -e --arg d "$domain" '.data[] | select(.domain == $d)' >/dev/null && continue
    umami_api "$token" POST /api/websites "$(jq -n --arg d "$domain" '{name: $d, domain: $d}')" >/dev/null || return 1
    echo "stats-janitor: Umami website $domain created" >&2
  done
  {
    echo "# HELP stats_umami_website Umami's website id for a domain (the tracker's data-website-id)."
    echo "# TYPE stats_umami_website gauge"
    umami_api "$token" GET "/api/websites?pageSize=200" |
      jq -r '.data[] | "stats_umami_website{domain=\"\(.domain)\",website_id=\"\(.id)\"} 1"'
  } | write umami
  [ -z "$PG_URL" ] || psql "$PG_URL" -qAt -v ON_ERROR_STOP=1 -c "$UMAMI_GRANTS" >/dev/null
}

# Grafana's «Помилки»: issues, their counts and latest events (scrubbed before storing), the
# projects and releases. Partitioned tables: SELECT on the parent covers every partition.
GLITCHTIP_GRANTS="GRANT USAGE ON SCHEMA glitchtip TO stats_app;
GRANT SELECT ON glitchtip.issue_events_issue, glitchtip.issue_events_issueindex,
  glitchtip.issue_events_issueevent, glitchtip.projects_project, glitchtip.releases_release,
  glitchtip.projects_issueeventprojecthourlystatistic TO stats_app;"

glitchtip() {
  [ -n "$PG_URL" ] || return 0
  ready=$(psql "$PG_URL" -qAt -c "SELECT to_regclass('glitchtip.projects_projectkey') IS NOT NULL") || return 1
  [ "$ready" = t ] || return 1
  psql "$PG_URL" -qAt -v ON_ERROR_STOP=1 -c "$GLITCHTIP_GRANTS" >/dev/null || return 1
  # The tables exist before GlitchTip's bootstrap creates the projects: until then, not ready.
  projects=$(psql "$PG_URL" -qAt -c "SELECT count(*) FROM glitchtip.projects_project WHERE NOT is_deleted") || return 1
  [ "$projects" -gt 0 ] || return 1
  {
    echo "# HELP stats_glitchtip_project A GlitchTip project and its DSN (the Sentry SDK's dsn)."
    echo "# TYPE stats_glitchtip_project gauge"
    psql "$PG_URL" -qAt -F ' ' -c "SELECT DISTINCT ON (p.id) p.slug, replace(k.public_key::text, '-', ''), p.id
      FROM glitchtip.projects_project p JOIN glitchtip.projects_projectkey k ON k.project_id = p.id AND k.is_active
      WHERE NOT p.is_deleted ORDER BY p.id, k.id" |
      while read -r slug key id; do
        base=${STATS_GLITCHTIP_DSN_BASE:-https://stats.voronin.app/errors}
        echo "stats_glitchtip_project{project=\"$slug\",dsn=\"${base%%://*}://$key@${base#*://}/$id\"} 1"
      done
  } | write glitchtip
}

retention() {
  [ -n "$PG_URL" ] || return 0
  psql "$PG_URL" -qAt -v ON_ERROR_STOP=1 >/dev/null <<'SQL' || return 1
SET statement_timeout = '5min';
DELETE FROM umami.event_data WHERE created_at < now() - interval '365 days';
DELETE FROM umami.website_event WHERE created_at < now() - interval '365 days';
DELETE FROM umami.session_data WHERE created_at < now() - interval '365 days';
DELETE FROM umami.revenue WHERE created_at < now() - interval '365 days';
DELETE FROM umami.heatmap_event WHERE created_at < now() - interval '365 days';
DELETE FROM umami.session_replay WHERE created_at < now() - interval '365 days';
DELETE FROM umami.error_event WHERE created_at < now() - interval '365 days';
DELETE FROM umami.session_link WHERE created_at < now() - interval '365 days';
DELETE FROM umami.session s WHERE s.created_at < now() - interval '365 days'
  AND NOT EXISTS (SELECT 1 FROM umami.website_event e WHERE e.session_id = s.session_id);
SQL
  {
    echo "# HELP stats_retention_last_run_timestamp_seconds When data older than its retention was last deleted."
    echo "# TYPE stats_retention_last_run_timestamp_seconds gauge"
    echo "stats_retention_last_run_timestamp_seconds{store=\"umami\"} $(date +%s)"
  } | write retention
}

[ "${1:-}" = "once" ] && { containers && disk; exit; }

tick=0
glitchtip_ok=0
umami_ok=0
retention_ok=0
while :; do
  containers || echo "stats-janitor: the Docker API did not answer" >&2
  [ $((tick % DU_EVERY)) -eq 0 ] && disk
  # Until the first success every tick (Umami may still be starting), then on schedule.
  if [ "$umami_ok" -eq 0 ] || [ $((tick % UMAMI_EVERY)) -eq 0 ]; then
    if umami; then umami_ok=1; elif [ "$umami_ok" -eq 1 ]; then echo "stats-janitor: Umami setup failed" >&2; fi
  fi
  if [ "$umami_ok" -eq 1 ] && { [ "$retention_ok" -eq 0 ] || [ $((tick % RETENTION_EVERY)) -eq 0 ]; }; then
    if retention; then retention_ok=1; else echo "stats-janitor: Umami retention failed" >&2; fi
  fi
  if [ "$glitchtip_ok" -eq 0 ] || [ $((tick % UMAMI_EVERY)) -eq 0 ]; then
    if glitchtip; then glitchtip_ok=1; elif [ "$glitchtip_ok" -eq 1 ]; then echo "stats-janitor: GlitchTip setup failed" >&2; fi
  fi
  tick=$((tick + 1))
  sleep "$INTERVAL"
done
