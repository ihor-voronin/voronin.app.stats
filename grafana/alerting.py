#!/usr/bin/env python3
"""Grafana's alerting for stats.voronin.app, as code: rules, the Telegram contact point, the
notification policy (grouping, night quiet hours, repeats) and the message template.

    python grafana/alerting.py <out-dir>     # writes alerting.yaml (JSON, which is YAML)

The image build runs it (Dockerfile) into /etc/grafana/provisioning/alerting, so a rule changes
here, in a PR, never in the UI. Standard library only.

Grafana expands environment variables in provisioning files, so `$` appears here only for the
bot token (STATS_TELEGRAM_BOT_TOKEN, deploy/secrets/prod.env). Templates use `.Labels` /
`.Values`, never `$labels`. The chat id can't come that way: Grafana turns an expanded "123" into
a number, which its Telegram settings refuse, so grafana/entrypoint.sh writes it in place of
CHAT_ID below when the container starts.
"""

from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Any

SITE = "https://stats.voronin.app"
FOLDER = "Сповіщення"
# docs/plan.md § Етапи 5: one message per alert and slug, a reminder at most every 4 hours,
# warnings wait out the night (Kyiv), critical ones always ring.
REPEAT = "4h"
CHAT_ID = "@@STATS_TELEGRAM_CHAT_ID@@"  # grafana/entrypoint.sh
NIGHT = ("23:00", "08:00")
PROXY = 'handler="subroute"'  # grafana/dashboards.py: one count per request at the edge Caddy
# While compose recreates a container, Docker briefly renames the old one `<12 hex>_<name>`.
OWN = 'name!~"[0-9a-f]{12}_.*"'


def value(ref: str = "A", fmt: str = "%.0f") -> str:
    return f'{{{{ printf "{fmt}" (index .Values "{ref}").Value }}}}'


def query(expr: str, *, seconds: int = 600) -> dict[str, Any]:
    return {
        "refId": "A",
        "relativeTimeRange": {"from": seconds, "to": 0},
        "datasourceUid": "vm",
        "model": {"refId": "A", "expr": expr, "instant": True, "range": False},
    }


def threshold(op: str, limit: float, on: str = "A", ref: str = "C") -> dict[str, Any]:
    evaluator = {"gt": "gt", "lt": "lt"}[op]
    return {
        "refId": ref,
        "datasourceUid": "__expr__",
        "model": {
            "refId": ref,
            "type": "threshold",
            "expression": on,
            "conditions": [{"evaluator": {"type": evaluator, "params": [limit]}}],
        },
    }


def rule(
    uid: str,
    title: str,
    expr: str,
    op: str,
    limit: float,
    *,
    summary: str,
    severity: str,
    hold: str = "0s",
    link: str = "/d/overview",
    no_data: str = "OK",
    labels: dict[str, str] | None = None,
) -> dict[str, Any]:
    """A VictoriaMetrics rule: the PromQL value per series, compared with the limit."""
    return {
        "uid": uid,
        "title": title,
        "condition": "C",
        "data": [query(expr), threshold(op, limit)],
        "for": hold,
        "noDataState": no_data,
        "execErrState": "Error",
        "labels": {"severity": severity, **(labels or {})},
        "annotations": {"summary": summary, "link": SITE + link},
        "isPaused": False,
    }


def platform_rules() -> list[dict[str, Any]]:
    errors_5xx = f'sum by (slug) (increase(caddy_http_request_duration_seconds_count{{{PROXY},code=~"5.."}}[2m]))'
    all_requests = f"sum by (slug) (increase(caddy_http_request_duration_seconds_count{{{PROXY}}}[2m]))"
    return [
        # --- Сервіси ---
        rule(
            "site-down",
            "Сайт не відповідає",
            'max by (slug) (1 - probe_success{job="blackbox"})',
            "gt",
            0,
            summary="{{ .Labels.slug }}: сайт не відповідає ззовні",
            severity="critical",
            hold="2m",
        ),
        rule(
            "http-5xx",
            "Помилки 5xx",
            f"({errors_5xx} >= 5) and ({errors_5xx} / {all_requests} > 0.05)",
            "gt",
            0,
            summary=f"{{{{ .Labels.slug }}}}: 5xx уже 3 хв поспіль ({value()} за останні 2 хв, понад 5 % запитів)",
            severity="critical",
            # A deploy restarts a container: Caddy answers 502 for ~30 s. Only longer runs ring.
            hold="3m",
            link="/d/projects",
        ),
        rule(
            "container-unhealthy",
            "Контейнер хворий",
            f"min by (name, slug) (stats_container_health{{{OWN}}})",
            "lt",
            -0.5,
            summary="{{ .Labels.name }}: healthcheck не проходить",
            severity="critical",
            hold="2m",
            link="/d/projects",
        ),
        rule(
            "container-oom",
            "Контейнер вбито через пам'ять",
            'sum by (name, slug) (increase(container_oom_events_total{name!=""}[10m]))',
            "gt",
            0,
            summary="{{ .Labels.name }}: ядро вбило процес через нестачу пам'яті (OOM)",
            severity="critical",
            link="/d/projects",
        ),
        rule(
            "container-restarts",
            "Контейнер перезапускається",
            f"max by (name, slug) (changes(stats_container_restarts{{{OWN}}}[15m]))",
            "gt",
            0,
            summary=f"{{{{ .Labels.name }}}}: перезапускався {value()} раз за 15 хв",
            severity="warning",
            link="/d/projects",
        ),
        rule(
            "container-memory",
            "Пам'ять контейнера біля ліміту",
            'max by (name, slug) (container_memory_working_set_bytes{name!=""}'
            ' / (container_spec_memory_limit_bytes{name!=""} > 0)) * 100',
            "gt",
            90,
            summary=f"{{{{ .Labels.name }}}}: пам'ять {value()} % від mem_limit уже 5 хв",
            severity="warning",
            hold="5m",
            link="/d/projects",
        ),
        # --- VPS ---
        rule(
            "host-memory",
            "Пам'ять VPS",
            "(1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes) * 100",
            "gt",
            92,
            summary=f"VPS: зайнято {value()} % пам'яті вже 5 хв",
            severity="critical",
            hold="5m",
            link="/d/vps",
        ),
        rule(
            "disk",
            "Диск VPS",
            'max((1 - node_filesystem_avail_bytes{mountpoint="/"} / node_filesystem_size_bytes{mountpoint="/"}) * 100)',
            "gt",
            85,
            summary=f"Диск VPS заповнений на {value()} %",
            severity="critical",
            hold="10m",
            link="/d/vps",
        ),
        rule(
            "tls-expiry",
            "TLS-сертифікат спливає",
            "min by (slug) ((probe_ssl_earliest_cert_expiry - time()) / 86400)",
            "lt",
            14,
            summary=f"{{{{ .Labels.slug }}}}: TLS-сертифікат спливає за {value()} дн. (Caddy мав оновити його за 30)",
            severity="warning",
            hold="1h",
            link="/d/platform",
        ),
        # --- PostgreSQL ---
        rule(
            "pg-down",
            "PostgreSQL недоступний",
            "min(pg_up)",
            "lt",
            1,
            summary="PostgreSQL не відповідає postgres_exporter",
            severity="critical",
            hold="1m",
            link="/d/platform",
        ),
        rule(
            "pg-connections",
            "З'єднання PostgreSQL",
            "sum(pg_stat_database_numbackends) / max(pg_settings_max_connections) * 100",
            "gt",
            80,
            summary=f"PostgreSQL: зайнято {value()} % з'єднань",
            severity="warning",
            hold="5m",
            link="/d/platform",
        ),
        rule(
            "pg-long-transaction",
            "Довга транзакція PostgreSQL",
            'max by (datname) (pg_stat_activity_max_tx_duration{state=~"active|idle in transaction.*"}) / 60',
            "gt",
            10,
            summary=f"База {{{{ .Labels.datname }}}}: транзакція відкрита {value()} хв",
            severity="warning",
            hold="5m",
            link="/d/platform",
        ),
        # --- Бекапи (vps-infra backup.sh пише textfile; поки бекапи вимкнені, метрик немає й тиша) ---
        rule(
            "backup-stale",
            "Бекап баз застарів",
            "(time() - max(stats_backup_last_success_timestamp_seconds)) / 3600",
            "gt",
            26,
            summary=f"Бекап баз: останній вдалий {value()} год тому",
            severity="critical",
            link="/d/platform",
        ),
        rule(
            "backup-failed",
            "Бекап баз не вдався",
            "max(stats_backup_last_failure_timestamp_seconds) - max(stats_backup_last_success_timestamp_seconds)",
            "gt",
            0,
            summary="Бекап баз: остання спроба не вдалася",
            severity="critical",
            link="/d/platform",
        ),
        rule(
            "backup-offsite-stale",
            "Копія бекапу поза сервером застаріла",
            "(time() - max(stats_backup_offsite_last_success_timestamp_seconds)) / 3600",
            "gt",
            26,
            summary=f"Копія бекапу в R2: остання {value()} год тому",
            severity="warning",
            link="/d/platform",
        ),
        rule(
            "backup-restore-check-stale",
            "Перевірка відновлення застаріла",
            "(time() - max(stats_backup_restore_check_last_success_timestamp_seconds)) / 86400",
            "gt",
            8,
            summary=f"Перевірка відновлення бекапу: остання вдала {value()} дн. тому",
            severity="warning",
            link="/d/platform",
        ),
        # --- Сам моніторинг ---
        rule(
            "scrape-down",
            "Джерело метрик не відповідає",
            "max by (job, instance) (1 - up)",
            "gt",
            0,
            summary="Метрики: {{ .Labels.job }} ({{ .Labels.instance }}) не відповідає",
            severity="warning",
            hold="5m",
            link="/d/platform",
        ),
        rule(
            "janitor-stale",
            "stats-janitor мовчить",
            "time() - max(stats_janitor_last_run_timestamp_seconds)",
            "gt",
            120,
            summary="stats-janitor не оновлював стан контейнерів понад 2 хв",
            severity="warning",
            hold="2m",
            link="/d/platform",
        ),
        # The one rule that can't go through stats-board: Grafana tells Telegram itself.
        rule(
            "board-down",
            "stats-board не працює",
            'max(stats_container_up{name="stats-board"} * (stats_container_health{name="stats-board"} == bool 1))',
            "lt",
            1,
            summary="stats-board не працює: сповіщення й закріплений стан у Telegram не оновлюються",
            severity="critical",
            hold="3m",
            link="/d/platform",
            no_data="Alerting",
            labels={"channel": "direct"},
        ),
    ]


def sentry_rule() -> dict[str, Any]:
    """Any error event in Sentry during the last 15 minutes (all projects), told once."""
    return {
        "uid": "sentry-errors",
        "title": "Помилки в Sentry",
        "condition": "C",
        "data": [
            {
                "refId": "A",
                "relativeTimeRange": {"from": 900, "to": 0},
                "datasourceUid": "sentry",
                "model": {
                    "refId": "A",
                    "queryType": "eventsStats",
                    "projectIds": [],
                    "environments": [],
                    "eventsStatsQuery": "event.type:error",
                    "eventsStatsYAxis": ["count()"],
                    "eventsStatsGroups": [],
                    "eventsStatsLimit": 10,
                },
            },
            {
                "refId": "B",
                "datasourceUid": "__expr__",
                "model": {
                    "refId": "B",
                    "type": "reduce",
                    "expression": "A",
                    "reducer": "sum",
                    "settings": {"mode": ""},
                },
            },
            threshold("gt", 0, on="B"),
        ],
        "for": "0s",
        "noDataState": "OK",
        # Sentry's API hiccups shouldn't ring; the dashboard shows the data source state anyway.
        "execErrState": "KeepLast",
        # source=sentry: stats-board adds the issues themselves, each a link into Sentry.
        "labels": {"severity": "warning", "resolve": "silent", "source": "sentry"},
        "annotations": {"summary": f"Sentry: {value('B')} подій помилок за 15 хв", "link": SITE + "/d/errors"},
        "isPaused": False,
    }


# Every alert goes to stats-board (board/stats_board.py), which sends it to Telegram and deletes
# the message once the alert resolves; Sentry's (resolve=silent) stay. Only «stats-board не
# працює» goes to Telegram directly, through this template.
BOARD_WEBHOOK = "http://stats-board:8080/grafana"

TEMPLATE = """{{ define "tg.alert" -}}
{{ if .Annotations.summary }}{{ .Annotations.summary }}{{ else }}{{ .Labels.rulename }}: немає даних або запит не вдався{{ end }}
{{- with .Annotations.link }} · <a href="{{ . }}">панель</a>{{ end }}
{{- end }}

{{ define "tg.message" -}}
{{ range .Alerts.Firing }}{{ if eq .Labels.severity "critical" }}🔴{{ else }}🟠{{ end }} {{ template "tg.alert" . }}
{{ end }}{{ range .Alerts.Resolved }}✅ минуло: {{ template "tg.alert" . }}
{{ end }}
{{- end }}"""


def board_receiver() -> dict[str, Any]:
    return {
        "uid": "stats-board",
        "type": "webhook",
        "disableResolveMessage": False,  # the board deletes the message on «resolved»
        "settings": {"url": BOARD_WEBHOOK, "httpMethod": "POST", "maxAlerts": 0},
    }


def receiver(uid: str, *, resolved: bool) -> dict[str, Any]:
    return {
        "uid": uid,
        "type": "telegram",
        "disableResolveMessage": not resolved,
        "settings": {
            "bottoken": "$STATS_TELEGRAM_BOT_TOKEN",
            "chatid": CHAT_ID,
            "message": '{{ template "tg.message" . }}',
            "parse_mode": "HTML",
            "disable_web_page_preview": True,
        },
    }


def provisioning() -> dict[str, Any]:
    start, end = NIGHT
    return {
        "apiVersion": 1,
        "templates": [{"orgId": 1, "name": "telegram", "template": TEMPLATE}],
        "contactPoints": [
            {"orgId": 1, "name": "stats-board", "receivers": [board_receiver()]},
            {"orgId": 1, "name": "telegram-direct", "receivers": [receiver("telegram-direct", resolved=True)]},
        ],
        "muteTimes": [
            {
                "orgId": 1,
                "name": "night",
                "time_intervals": [
                    {
                        "times": [{"start_time": start, "end_time": "24:00"}, {"start_time": "00:00", "end_time": end}],
                        "location": "Europe/Kyiv",
                    }
                ],
            }
        ],
        "policies": [
            {
                "orgId": 1,
                "receiver": "stats-board",
                "group_by": ["alertname", "slug"],
                "group_wait": "30s",
                "group_interval": "5m",
                "repeat_interval": REPEAT,
                "routes": [
                    {"receiver": "telegram-direct", "object_matchers": [["channel", "=", "direct"]]},
                    {
                        "receiver": "stats-board",
                        "object_matchers": [["severity", "=", "warning"]],
                        "mute_time_intervals": ["night"],
                    },
                ],
            }
        ],
        "groups": [
            {"orgId": 1, "name": "platform", "folder": FOLDER, "interval": "1m", "rules": platform_rules()},
            {"orgId": 1, "name": "sentry", "folder": FOLDER, "interval": "5m", "rules": [sentry_rule()]},
        ],
    }


def build(out: Path) -> Path:
    out.mkdir(parents=True, exist_ok=True)
    path = out / "alerting.yaml"  # Grafana reads .yaml/.yml here; JSON is valid YAML
    path.write_text(json.dumps(provisioning(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return path


if __name__ == "__main__":
    print(build(Path(sys.argv[1] if len(sys.argv) > 1 else "out")))
