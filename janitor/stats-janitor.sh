#!/bin/sh
# stats-janitor: what neither cAdvisor nor node_exporter knows, as a node_exporter textfile.
#
#   every 15 s  each container: running, healthcheck state, restarts by Docker, OOM-killed
#               (Docker API over the read-only mounted socket; GET requests only)
#   every 5 min the size of every /opt/<slug> on the host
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

[ "${1:-}" = "once" ] && { containers && disk; exit; }

# Umami and GlitchTip left the stack (2026-11-30): their files would keep stale series alive.
rm -f "$OUT/umami.prom" "$OUT/glitchtip.prom" "$OUT/retention.prom"

tick=0
while :; do
  containers || echo "stats-janitor: the Docker API did not answer" >&2
  [ $((tick % DU_EVERY)) -eq 0 ] && disk
  tick=$((tick + 1))
  sleep "$INTERVAL"
done
