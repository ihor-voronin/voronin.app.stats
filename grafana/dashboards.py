#!/usr/bin/env python3
"""The Grafana dashboards of stats.voronin.app, as code.

    python grafana/dashboards.py <out-dir>     # writes <uid>.json for every dashboard

The image build runs it (Dockerfile) and Grafana provisions the result read-only, so a
dashboard changes here, in a PR, never in the UI. Standard library only.

Metric sources (deploy/scrape.yml): node_exporter (the VPS), cAdvisor (containers, with a
`slug` label), the edge Caddy (requests per domain, `slug` too), postgres_exporter (`datname`
is the slug), blackbox (`probe_*`, `slug`), and stats-janitor's textfile (`stats_*`).
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

DS = {"type": "prometheus", "uid": "vm"}
# Umami's tables in PostgreSQL (schema umami), read as stats_app: grafana/provisioning/datasources.
UMAMI = {"type": "grafana-postgresql-datasource", "uid": "umami"}

# voronin.app.brand css/tokens.css (dark theme).
OK, WARN, DANGER, ACCENT, MUTED = "#6fd39b", "#f2c46d", "#ff8f8a", "#6ad7e5", "#8e9ab0"

# The edge Caddy instruments only each site's top-level handler: a site block is one `subroute`,
# so every request of a domain is counted exactly once there (measured 2026-11-30, Caddy 2.11).
PROXY = 'handler="subroute"'
DISK = 'device=~"[vsh]d[a-z]|nvme[0-9]+n[0-9]+"'
NIC = 'device=~"e.*"'
ROOT_FS = 'mountpoint="/"'
CORES = "scalar(count(count by (cpu) (node_cpu_seconds_total)))"


def steps(*pairs: tuple[float | None, str]) -> dict[str, Any]:
    return {"mode": "absolute", "steps": [{"value": value, "color": color} for value, color in pairs]}


GREEN = steps((None, OK))
LOAD = steps((None, OK), (70, WARN), (90, DANGER))
UPDOWN = [
    {
        "type": "value",
        "options": {
            "1": {"text": "живий", "color": OK, "index": 0},
            "0": {"text": "впав", "color": DANGER, "index": 1},
        },
    }
]
HEALTH = [
    {
        "type": "value",
        "options": {
            "1": {"text": "здоровий", "color": OK, "index": 0},
            "0": {"text": "стартує", "color": WARN, "index": 1},
            "-1": {"text": "хворий", "color": DANGER, "index": 2},
            "2": {"text": "без перевірки", "color": MUTED, "index": 3},
        },
    }
]


def target(expr: str, legend: str = "", *, instant: bool = False, ref: str = "A") -> dict[str, Any]:
    return {
        "datasource": DS,
        "refId": ref,
        "expr": expr,
        "legendFormat": legend or "__auto",
        "range": not instant,
        "instant": instant,
    }


def targets(queries: list[tuple[str, str]], *, instant: bool = False) -> list[dict[str, Any]]:
    return [target(expr, legend, instant=instant, ref=chr(ord("A") + i)) for i, (expr, legend) in enumerate(queries)]


def timeseries(
    title: str,
    queries: list[tuple[str, str]],
    unit: str = "short",
    *,
    stack: bool = False,
    min: float | None = None,
    max: float | None = None,
    description: str = "",
    fill: int = 10,
) -> dict[str, Any]:
    custom: dict[str, Any] = {
        "drawStyle": "line",
        "lineWidth": 1,
        "fillOpacity": 35 if stack else fill,
        "showPoints": "never",
        "spanNulls": False,
        "stacking": {"mode": "normal" if stack else "none", "group": "A"},
    }
    defaults: dict[str, Any] = {"unit": unit, "custom": custom, "color": {"mode": "palette-classic"}}
    if min is not None:
        defaults["min"] = min
    if max is not None:
        defaults["max"] = max
    return {
        "type": "timeseries",
        "title": title,
        "description": description,
        "datasource": DS,
        "targets": targets(queries),
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "legend": {"displayMode": "list", "placement": "bottom", "showLegend": True},
            "tooltip": {"mode": "multi", "sort": "desc"},
        },
    }


def stat(
    title: str,
    queries: list[tuple[str, str]] | str,
    unit: str = "short",
    *,
    thresholds: dict[str, Any] = GREEN,
    mappings: list[dict[str, Any]] | None = None,
    no_value: str = "—",
    background: bool = False,
    graph: bool = False,
    decimals: int | None = None,
    description: str = "",
) -> dict[str, Any]:
    if isinstance(queries, str):
        queries = [(queries, "")]
    defaults: dict[str, Any] = {
        "unit": unit,
        "noValue": no_value,
        "thresholds": thresholds,
        "mappings": mappings or [],
        "color": {"mode": "thresholds"},
    }
    if decimals is not None:
        defaults["decimals"] = decimals
    return {
        "type": "stat",
        "title": title,
        "description": description,
        "datasource": DS,
        "targets": targets(queries, instant=not graph),
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
            "colorMode": "background" if background else "value",
            "graphMode": "area" if graph else "none",
            "textMode": "auto",
            "justifyMode": "auto",
            "orientation": "auto",
            "wideLayout": True,
            "showPercentChange": False,
        },
    }


def bars(
    title: str,
    queries: list[tuple[str, str]],
    unit: str = "short",
    *,
    thresholds: dict[str, Any] = GREEN,
    max: float | None = None,
    description: str = "",
) -> dict[str, Any]:
    defaults: dict[str, Any] = {"unit": unit, "thresholds": thresholds, "color": {"mode": "thresholds"}, "min": 0}
    if max is not None:
        defaults["max"] = max
    return {
        "type": "bargauge",
        "title": title,
        "description": description,
        "datasource": DS,
        "targets": targets(queries, instant=True),
        "fieldConfig": {"defaults": defaults, "overrides": []},
        "options": {
            "orientation": "horizontal",
            "displayMode": "basic",
            "valueMode": "color",
            "showUnfilled": True,
            "namePlacement": "left",
            "sizing": "auto",
            "reduceOptions": {"calcs": ["lastNotNull"], "fields": "", "values": False},
        },
    }


def sql(raw: str, fmt: str = "table", ref: str = "A") -> dict[str, Any]:
    return {"datasource": UMAMI, "refId": ref, "rawSql": raw, "format": fmt, "rawQuery": True, "editorMode": "code"}


def on_umami(panel: dict[str, Any], *queries: str, fmt: str = "table") -> dict[str, Any]:
    """The same panel, reading Umami's tables with SQL instead of VictoriaMetrics."""
    panel["datasource"] = UMAMI
    panel["targets"] = [sql(raw, fmt, chr(ord("A") + i)) for i, raw in enumerate(queries)]
    return panel


def table(title: str, raw: str, *, description: str = "", count_field: str | None = None) -> dict[str, Any]:
    overrides = []
    if count_field:  # the main number as a bar, so the top of the list reads at a glance
        overrides.append(
            {
                "matcher": {"id": "byName", "options": count_field},
                "properties": [
                    {
                        "id": "custom.cellOptions",
                        "value": {"type": "gauge", "mode": "basic", "valueDisplayMode": "text"},
                    },
                    {"id": "color", "value": {"mode": "fixed", "fixedColor": ACCENT}},
                ],
            }
        )
    return on_umami(
        {
            "type": "table",
            "title": title,
            "description": description,
            "fieldConfig": {"defaults": {"custom": {"align": "auto"}, "noValue": "—"}, "overrides": overrides},
            "options": {"showHeader": True, "cellHeight": "sm", "footer": {"show": False}},
        },
        raw,
    )


def row(title: str, *, repeat: str | None = None) -> dict[str, Any]:
    panel: dict[str, Any] = {"type": "row", "title": title, "collapsed": False, "panels": []}
    if repeat:
        panel["repeat"] = repeat
    return panel


@dataclass
class Dashboard:
    uid: str
    title: str
    refresh: str
    time_from: str
    description: str
    variables: list[dict[str, Any]] = field(default_factory=list)
    panels: list[dict[str, Any]] = field(default_factory=list)
    _x: int = 0
    _y: int = 0
    _row_h: int = 0

    def add(self, panel: dict[str, Any], w: int = 24, h: int = 1) -> Dashboard:
        """Place panels left to right, wrapping at Grafana's 24 columns."""
        if panel["type"] == "row":
            self.newline()
            w, h = 24, 1
        elif self._x + w > 24:
            self.newline()
        panel["id"] = len(self.panels) + 1
        panel["gridPos"] = {"x": self._x, "y": self._y, "w": w, "h": h}
        self.panels.append(panel)
        self._x += w
        self._row_h = max(self._row_h, h)
        if panel["type"] == "row":
            self.newline()
        return self

    def newline(self) -> None:
        self._y += self._row_h
        self._x, self._row_h = 0, 0

    def json(self) -> dict[str, Any]:
        return {
            "uid": self.uid,
            "title": self.title,
            "description": self.description,
            "tags": ["stats"],
            "timezone": "browser",
            "editable": False,
            "graphTooltip": 1,
            "liveNow": False,
            "refresh": self.refresh,
            "schemaVersion": 41,
            "version": 1,
            "time": {"from": self.time_from, "to": "now"},
            "timepicker": {"refresh_intervals": ["5s", "10s", "30s", "1m", "5m", "15m"]},
            "templating": {"list": self.variables},
            "annotations": {"list": []},
            "links": [
                {
                    "type": "dashboards",
                    "tags": ["stats"],
                    "title": "Панелі",
                    "asDropdown": False,
                    "keepTime": True,
                    "includeVars": False,
                    "targetBlank": False,
                    "icon": "external link",
                }
            ],
            "panels": self.panels,
        }


# --- Огляд ------------------------------------------------------------------------------------


def overview() -> Dashboard:
    d = Dashboard(
        "overview",
        "Огляд",
        "30s",
        "now-6h",
        "Один екран: чи живі сервіси, помилки, навантаження, диск, бекап.",
    )
    d.add(
        stat(
            "Сервіси",
            [("max by (slug) (probe_success)", "{{slug}}")],
            mappings=UPDOWN,
            thresholds=steps((None, DANGER), (1, OK)),
            background=True,
            no_value="немає перевірок",
            description="Перевірка ззовні через публічну адресу кожні 30 с (blackbox).",
        ),
        24,
        4,
    )
    d.add(
        stat(
            "5xx за годину",
            f'sum(increase(caddy_http_request_duration_seconds_count{{{PROXY},code=~"5.."}}[1h])) or vector(0)',
            thresholds=steps((None, OK), (1, WARN), (20, DANGER)),
            decimals=0,
        ),
        4,
        4,
    )
    d.add(
        stat(
            "CPU зараз",
            '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])))',
            "percent",
            thresholds=LOAD,
            decimals=0,
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Пам'ять",
            "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
            "percent",
            thresholds=steps((None, OK), (75, WARN), (88, DANGER)),
            decimals=0,
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Вільно на диску",
            f"node_filesystem_avail_bytes{{{ROOT_FS}}}",
            "bytes",
            thresholds=steps((None, DANGER), (4.5e9, WARN), (8e9, OK)),
            description="Сповіщення — коли зайнято понад 85 %.",
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Останній бекап",
            "time() - max(stats_backup_last_success_timestamp_seconds)",
            "s",
            thresholds=steps((None, OK), (26 * 3600, DANGER)),
            no_value="бекапів немає",
            description="Від vps-infra backup.sh (textfile). Поки бекапи вимкнені власником, тут «бекапів немає».",
        ),
        4,
        4,
    )
    d.add(
        stat(
            "TLS: днів до кінця",
            "min((probe_ssl_earliest_cert_expiry - time()) / 86400)",
            "d",
            thresholds=steps((None, DANGER), (14, WARN), (21, OK)),
            decimals=0,
            description="Найближчий до кінця сертифікат серед усіх доменів.",
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Контейнери",
            [
                ("sum(stats_container_up)", "працюють"),
                ("count(stats_container_health == -1) or vector(0)", "хворі"),
                ("sum(increase(stats_container_restarts[1h])) or vector(0)", "перезапуски за год"),
                ("sum(stats_container_oom_killed) or vector(0)", "OOM"),
            ],
            decimals=0,
        ),
        12,
        4,
    )
    d.add(
        stat(
            "Load",
            [("node_load1", "1 хв"), ("node_load15", "15 хв")],
            thresholds=steps((None, OK), (2, WARN), (4, DANGER)),
            decimals=2,
            description="2 vCPU: load 2 — обидва ядра зайняті повністю.",
        ),
        6,
        4,
    )
    d.add(
        stat(
            "Swap",
            "node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes",
            "bytes",
            thresholds=steps((None, OK), (256e6, WARN), (1e9, DANGER)),
        ),
        6,
        4,
    )
    for title, raw in (
        ("Відвідувачі сьогодні", f"SELECT count(DISTINCT session_id) FROM umami.website_event WHERE {TODAY}"),
        ("Перегляди сьогодні", f"SELECT count(*) FROM umami.website_event WHERE {TODAY} AND event_type = 1"),
        (
            "Зараз на сайтах",
            "SELECT count(DISTINCT session_id) FROM umami.website_event WHERE created_at > now() - interval '5 minutes'",
        ),
    ):
        d.add(number(title, raw, description="Усі сайти з аналітикою; «сьогодні» — за Києвом."), 8, 4)
    d.add(
        timeseries(
            "Запити за проєктами",
            [(f"sum by (slug) (rate(caddy_http_request_duration_seconds_count{{{PROXY}}}[1m]))", "{{slug}}")],
            "reqps",
        ),
        12,
        8,
    )
    d.add(
        timeseries(
            "5xx за проєктами",
            [
                (
                    f'sum by (slug) (increase(caddy_http_request_duration_seconds_count{{{PROXY},code=~"5.."}}[5m]))',
                    "{{slug}}",
                )
            ],
            min=0,
        ),
        12,
        8,
    )
    d.add(
        timeseries(
            "CPU, %",
            [('100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])))', "CPU")],
            "percent",
            min=0,
            max=100,
        ),
        12,
        7,
    )
    d.add(
        timeseries(
            "Пам'ять за проєктами",
            [('sum by (slug) (container_memory_working_set_bytes{name!=""})', "{{slug}}")],
            "bytes",
            stack=True,
        ),
        12,
        7,
    )
    return d


# --- VPS --------------------------------------------------------------------------------------


def vps() -> Dashboard:
    d = Dashboard("vps", "VPS", "5s", "now-15m", "Сервер у реальному часі: сирі дані з кроком 5 с.")
    rate = "$__rate_interval"
    d.add(
        stat(
            "CPU",
            f'100 * (1 - avg(rate(node_cpu_seconds_total{{mode="idle"}}[{rate}])))',
            "percent",
            thresholds=LOAD,
            graph=True,
            decimals=0,
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Пам'ять",
            "100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)",
            "percent",
            thresholds=steps((None, OK), (75, WARN), (88, DANGER)),
            graph=True,
            decimals=0,
        ),
        4,
        4,
    )
    d.add(
        stat("Load 1 хв", "node_load1", thresholds=steps((None, OK), (2, WARN), (4, DANGER)), graph=True, decimals=2),
        4,
        4,
    )
    d.add(
        stat(
            "Диск зайнято",
            f"100 * (1 - node_filesystem_avail_bytes{{{ROOT_FS}}} / node_filesystem_size_bytes{{{ROOT_FS}}})",
            "percent",
            thresholds=steps((None, OK), (75, WARN), (85, DANGER)),
            decimals=1,
        ),
        4,
        4,
    )
    d.add(stat("Процеси", "node_processes_pids", decimals=0, graph=True), 4, 4)
    d.add(stat("Контейнери", "sum(stats_container_up)", decimals=0), 4, 4)

    d.add(row("Процесор"))
    d.add(
        timeseries(
            "CPU за режимами, % усього сервера",
            [
                (
                    f'100 * sum by (mode) (rate(node_cpu_seconds_total{{mode!="idle"}}[{rate}])) / {CORES}',
                    "{{mode}}",
                )
            ],
            "percent",
            stack=True,
            min=0,
            max=100,
            description="user, system, iowait (чекає диск), steal (гіпервізор забрав у нас), irq, softirq, nice.",
        ),
        12,
        8,
    )
    d.add(
        timeseries(
            "CPU за ядрами, %",
            [(f'100 * (1 - rate(node_cpu_seconds_total{{mode="idle"}}[{rate}]))', "ядро {{cpu}}")],
            "percent",
            min=0,
            max=100,
        ),
        12,
        8,
    )
    d.add(
        timeseries(
            "steal та iowait, %",
            [
                (
                    f'100 * sum by (mode) (rate(node_cpu_seconds_total{{mode=~"steal|iowait"}}[{rate}])) / {CORES}',
                    "{{mode}}",
                )
            ],
            "percent",
            min=0,
            description="steal росте, коли сусіди на хості навантажують процесор; iowait — коли процеси чекають на диск.",
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Load",
            [
                ("node_load1", "1 хв"),
                ("node_load5", "5 хв"),
                ("node_load15", "15 хв"),
                (CORES.replace("scalar(", "(", 1), "ядер"),
            ],
            min=0,
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Тиск (PSI), % часу в очікуванні",
            [
                (f"100 * rate(node_pressure_cpu_waiting_seconds_total[{rate}])", "CPU"),
                (f"100 * rate(node_pressure_memory_waiting_seconds_total[{rate}])", "пам'ять"),
                (f"100 * rate(node_pressure_io_waiting_seconds_total[{rate}])", "диск"),
            ],
            "percent",
            min=0,
        ),
        8,
        7,
    )

    d.add(row("Пам'ять"))
    d.add(
        timeseries(
            "Пам'ять",
            [
                ("node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes", "зайнято"),
                (
                    "node_memory_Buffers_bytes + node_memory_Cached_bytes + node_memory_SReclaimable_bytes",
                    "кеш і буфери",
                ),
                ("node_memory_MemAvailable_bytes", "доступно"),
                ("node_memory_MemTotal_bytes", "усього"),
            ],
            "bytes",
            min=0,
        ),
        12,
        8,
    )
    d.add(
        timeseries(
            "Swap",
            [
                ("node_memory_SwapTotal_bytes - node_memory_SwapFree_bytes", "зайнято"),
                (f"rate(node_vmstat_pswpin[{rate}]) * 4096", "читання з swap, B/s"),
                (f"rate(node_vmstat_pswpout[{rate}]) * 4096", "запис у swap, B/s"),
            ],
            "bytes",
            min=0,
        ),
        12,
        8,
    )

    d.add(row("Диск"))
    d.add(
        timeseries(
            "IOPS",
            [
                (f"rate(node_disk_reads_completed_total{{{DISK}}}[{rate}])", "читання {{device}}"),
                (f"rate(node_disk_writes_completed_total{{{DISK}}}[{rate}])", "запис {{device}}"),
            ],
            "iops",
            min=0,
        ),
        8,
        8,
    )
    d.add(
        timeseries(
            "Швидкість",
            [
                (f"rate(node_disk_read_bytes_total{{{DISK}}}[{rate}])", "читання {{device}}"),
                (f"rate(node_disk_written_bytes_total{{{DISK}}}[{rate}])", "запис {{device}}"),
            ],
            "Bps",
            min=0,
        ),
        8,
        8,
    )
    d.add(
        timeseries(
            "Зайнятість диска і місце",
            [
                (f"100 * rate(node_disk_io_time_seconds_total{{{DISK}}}[{rate}])", "зайнятість {{device}}, %"),
                (
                    f"100 * (1 - node_filesystem_avail_bytes{{{ROOT_FS}}} / node_filesystem_size_bytes{{{ROOT_FS}}})",
                    "місце зайнято, %",
                ),
            ],
            "percent",
            min=0,
            max=100,
        ),
        8,
        8,
    )

    d.add(row("Мережа і процеси"))
    d.add(
        timeseries(
            "Мережа",
            [
                (f"8 * rate(node_network_receive_bytes_total{{{NIC}}}[{rate}])", "вхід {{device}}"),
                (f"8 * rate(node_network_transmit_bytes_total{{{NIC}}}[{rate}])", "вихід {{device}}"),
            ],
            "bps",
            min=0,
        ),
        12,
        8,
    )
    d.add(
        timeseries(
            "Процеси і контейнери",
            [
                ("node_processes_pids", "процеси"),
                ("node_procs_running", "виконуються"),
                ("node_procs_blocked", "чекають IO"),
                ("sum(stats_container_up)", "контейнери"),
            ],
            min=0,
        ),
        12,
        8,
    )
    return d


# --- Проєкти ----------------------------------------------------------------------------------


def projects() -> Dashboard:
    d = Dashboard(
        "projects",
        "Проєкти",
        "10s",
        "now-1h",
        "Споживання кожного проєкту: контейнери за slug, його домен в edge Caddy, база в Postgres.",
        variables=[
            {
                "type": "query",
                "name": "slug",
                "label": "Проєкт",
                "datasource": DS,
                "query": {"query": 'label_values(container_memory_working_set_bytes{name!=""}, slug)', "refId": "slug"},
                "definition": 'label_values(container_memory_working_set_bytes{name!=""}, slug)',
                "refresh": 2,
                "multi": True,
                "includeAll": True,
                "current": {"text": ["All"], "value": ["$__all"]},
                "sort": 1,
            }
        ],
    )
    rate = "$__rate_interval"
    d.add(
        bars(
            "Пам'ять / ліміт за проєктами, %",
            [
                (
                    'sum by (slug) (container_memory_working_set_bytes{name!=""})'
                    ' / sum by (slug) (container_spec_memory_limit_bytes{name!=""} > 0) * 100',
                    "{{slug}}",
                )
            ],
            "percent",
            thresholds=steps((None, OK), (80, WARN), (90, DANGER)),
            max=100,
        ),
        8,
        8,
    )
    d.add(
        bars(
            "Пам'ять за проєктами",
            [('sum by (slug) (container_memory_working_set_bytes{name!=""})', "{{slug}}")],
            "bytes",
            thresholds=steps((None, ACCENT)),
        ),
        8,
        8,
    )
    d.add(
        timeseries(
            "CPU за проєктами, % одного ядра",
            [(f'100 * sum by (slug) (rate(container_cpu_usage_seconds_total{{name!=""}}[{rate}]))', "{{slug}}")],
            "percent",
            stack=True,
            min=0,
        ),
        8,
        8,
    )

    sel = 'slug="$slug",name!=""'
    d.add(row("$slug", repeat="slug"))
    d.add(
        timeseries(
            "CPU, % одного ядра",
            [(f"100 * sum by (name) (rate(container_cpu_usage_seconds_total{{{sel}}}[{rate}]))", "{{name}}")],
            "percent",
            min=0,
        ),
        8,
        7,
    )
    d.add(
        bars(
            "Пам'ять / mem_limit, %",
            [
                (
                    f"100 * sum by (name) (container_memory_working_set_bytes{{{sel}}})"
                    f" / sum by (name) (container_spec_memory_limit_bytes{{{sel}}} > 0)",
                    "{{name}}",
                )
            ],
            "percent",
            thresholds=steps((None, OK), (80, WARN), (90, DANGER)),
            max=100,
            description="Сповіщення — коли контейнер довго тримається вище 90 % свого ліміту.",
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Пам'ять",
            [
                (f"sum by (name) (container_memory_working_set_bytes{{{sel}}})", "{{name}}"),
                (f"sum(container_spec_memory_limit_bytes{{{sel}}} > 0)", "ліміт разом"),
            ],
            "bytes",
            min=0,
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Мережа",
            [
                (f"8 * sum by (name) (rate(container_network_receive_bytes_total{{{sel}}}[{rate}]))", "{{name}} вхід"),
                (
                    f"8 * sum by (name) (rate(container_network_transmit_bytes_total{{{sel}}}[{rate}]))",
                    "{{name}} вихід",
                ),
            ],
            "bps",
            min=0,
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Диск: читання і запис",
            [
                (f"sum by (name) (rate(container_fs_reads_bytes_total{{{sel}}}[{rate}]))", "{{name}} читання"),
                (f"sum by (name) (rate(container_fs_writes_bytes_total{{{sel}}}[{rate}]))", "{{name}} запис"),
            ],
            "Bps",
            min=0,
        ),
        8,
        7,
    )
    d.add(
        stat(
            "Місце і база",
            [
                ('stats_opt_bytes{slug="$slug"}', "/opt/$slug"),
                ('pg_database_size_bytes{datname="$slug"}', "база"),
            ],
            "bytes",
            thresholds=steps((None, ACCENT)),
        ),
        4,
        7,
    )
    d.add(
        stat(
            "З'єднання до бази",
            'sum(pg_stat_database_numbackends{datname="$slug"})',
            thresholds=steps((None, OK), (10, WARN), (15, DANGER)),
            decimals=0,
        ),
        4,
        7,
    )
    edge = f'slug="$slug",{PROXY}'
    d.add(
        timeseries(
            "Запити за кодами",
            [(f"sum by (code) (rate(caddy_http_request_duration_seconds_count{{{edge}}}[1m]))", "{{code}}")],
            "reqps",
            stack=True,
            min=0,
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Затримка",
            [
                (
                    f"histogram_quantile(0.5, sum by (le) (rate(caddy_http_request_duration_seconds_bucket{{{edge}}}[1m])))",
                    "p50",
                ),
                (
                    f"histogram_quantile(0.95, sum by (le) (rate(caddy_http_request_duration_seconds_bucket{{{edge}}}[1m])))",
                    "p95",
                ),
            ],
            "s",
            min=0,
        ),
        8,
        7,
    )
    d.add(
        stat(
            "5xx за годину",
            f'sum(increase(caddy_http_request_duration_seconds_count{{{edge},code=~"5.."}}[1h])) or vector(0)',
            thresholds=steps((None, OK), (1, WARN), (20, DANGER)),
            decimals=0,
        ),
        4,
        7,
    )
    d.add(
        stat(
            "Healthcheck",
            [('stats_container_health{slug="$slug"}', "{{name}}")],
            mappings=HEALTH,
            thresholds=steps((None, MUTED)),
            background=True,
        ),
        4,
        7,
    )
    d.add(
        stat(
            "Перезапуски за добу",
            [('increase(stats_container_restarts{slug="$slug"}[24h])', "{{name}}")],
            thresholds=steps((None, OK), (1, WARN), (5, DANGER)),
            decimals=0,
            description="Перезапуски політикою Docker (падіння). Деплой створює контейнер наново і сюди не входить.",
        ),
        8,
        7,
    )
    return d


# --- Аналітика -------------------------------------------------------------------------------

# Every query keeps to the chosen websites and the dashboard's time range.
SITES = "website_id::text IN (${website:singlequote})"


def where(alias: str = "", *, events: bool = True) -> str:
    a = f"{alias}." if alias else ""
    return f"{a}{SITES} AND $__timeFilter({a}created_at)" if events else f"{a}{SITES}"


# Today in Kyiv, whatever the dashboard's range: the «Огляд» tiles.
TODAY = "created_at >= date_trunc('day', now() AT TIME ZONE 'Europe/Kyiv') AT TIME ZONE 'Europe/Kyiv'"
EV = "FROM umami.website_event e"


def number(title: str, raw: str, *, decimals: int = 0, description: str = "", thresholds=None) -> dict[str, Any]:
    panel = stat(title, "", decimals=decimals, thresholds=thresholds or steps((None, ACCENT)), description=description)
    return on_umami(panel, raw)


def analytics() -> Dashboard:
    d = Dashboard(
        "analytics",
        "Аналітика",
        "1m",
        "now/d",
        "Umami: перегляди, відвідувачі, джерела, сторінки, пристрої й події сайтів без cookies"
        " (voronin.app.brand docs/guide/analytics.md). Зберігається рік.",
        variables=[
            {
                "type": "query",
                "name": "website",
                "label": "Сайт",
                "datasource": UMAMI,
                "query": "SELECT domain AS __text, website_id::text AS __value FROM umami.website"
                " WHERE deleted_at IS NULL ORDER BY domain",
                "definition": "Umami websites",
                "refresh": 1,
                "multi": True,
                "includeAll": True,
                "current": {"text": ["All"], "value": ["$__all"]},
            }
        ],
    )
    w = where("e")
    d.add(number("Відвідувачі", f"SELECT count(DISTINCT session_id) {EV} WHERE {w}"), 4, 4)
    d.add(number("Перегляди", f"SELECT count(*) {EV} WHERE {w} AND event_type = 1"), 4, 4)
    d.add(number("Візити", f"SELECT count(DISTINCT visit_id) {EV} WHERE {w}"), 4, 4)
    d.add(
        number(
            "Переглядів на візит",
            "SELECT count(*) FILTER (WHERE event_type = 1)::numeric / nullif(count(DISTINCT visit_id), 0)"
            f" {EV} WHERE {w}",
            decimals=1,
        ),
        4,
        4,
    )
    d.add(number("Подій", f"SELECT count(*) {EV} WHERE {w} AND event_type = 2"), 4, 4)
    d.add(
        number(
            "Зараз на сайті",
            f"SELECT count(DISTINCT session_id) {EV} WHERE {where('e', events=False)}"
            " AND e.created_at > now() - interval '5 minutes'",
            description="Відвідувачі за останні 5 хвилин.",
            thresholds=steps((None, MUTED), (1, OK)),
        ),
        4,
        4,
    )
    series = timeseries("Перегляди й відвідувачі", [], min=0, fill=20)
    series["interval"] = "1h"
    d.add(
        on_umami(
            series,
            'SELECT $__timeGroupAlias(created_at, $__interval, 0), count(*) FILTER (WHERE event_type = 1) AS "Перегляди",'
            f' count(DISTINCT session_id) AS "Відвідувачі" {EV} WHERE {w} GROUP BY 1 ORDER BY 1',
            fmt="time_series",
        ),
        16,
        8,
    )
    d.add(
        table(
            "За сайтами",
            'SELECT w.domain AS "Сайт", count(DISTINCT e.session_id) AS "Відвідувачі",'
            f' count(*) FILTER (WHERE e.event_type = 1) AS "Перегляди" {EV} JOIN umami.website w USING (website_id)'
            f" WHERE {w} GROUP BY 1 ORDER BY 2 DESC",
            count_field="Відвідувачі",
        ),
        8,
        8,
    )

    d.add(row("Сторінки і джерела"))
    d.add(
        table(
            "Сторінки",
            'SELECT e.hostname || e.url_path AS "Сторінка", count(*) AS "Перегляди",'
            f' count(DISTINCT e.session_id) AS "Відвідувачі" {EV} WHERE {w} AND e.event_type = 1'
            " GROUP BY 1 ORDER BY 2 DESC LIMIT 25",
            count_field="Перегляди",
        ),
        12,
        10,
    )
    d.add(
        table(
            "Джерела",
            "SELECT coalesce(nullif(e.referrer_domain, ''), '(напряму)') AS \"Звідки\","
            f' count(DISTINCT e.session_id) AS "Відвідувачі" {EV} WHERE {w} AND e.event_type = 1'
            " GROUP BY 1 ORDER BY 2 DESC LIMIT 25",
            count_field="Відвідувачі",
            description="Домен сторінки, з якої прийшли; без шляху й параметрів.",
        ),
        12,
        10,
    )

    d.add(row("Відвідувачі"))
    for title, column in (("Пристрої", "device"), ("Браузери", "browser"), ("Системи", "os"), ("Країни", "country")):
        d.add(
            table(
                title,
                f'SELECT coalesce(s.{column}, \'—\') AS "{title}", count(DISTINCT s.session_id) AS "Відвідувачі"'
                f" {EV} JOIN umami.session s USING (session_id) WHERE {w} GROUP BY 1 ORDER BY 2 DESC LIMIT 15",
                count_field="Відвідувачі",
            ),
            6,
            8,
        )

    d.add(row("Події"))
    d.add(
        table(
            "Події",
            'SELECT e.event_name AS "Подія", count(*) AS "Разів", count(DISTINCT e.visit_id) AS "Візитів"'
            f" {EV} WHERE {w} AND e.event_type = 2 GROUP BY 1 ORDER BY 2 DESC",
            count_field="Разів",
            description="Події з таблиці voronin.app.brand analytics.md (наприклад, wizard-step, pdf-export).",
        ),
        8,
        9,
    )
    d.add(
        table(
            "Властивості подій",
            'SELECT e.event_name AS "Подія", d.data_key AS "Властивість",'
            ' coalesce(d.string_value, d.number_value::text, d.date_value::text) AS "Значення", count(*) AS "Разів"'
            " FROM umami.event_data d JOIN umami.website_event e ON e.event_id = d.website_event_id"
            f" WHERE {where('d')} GROUP BY 1, 2, 3 ORDER BY 1, 4 DESC LIMIT 50",
            count_field="Разів",
        ),
        10,
        9,
    )
    funnel = bars(
        "Майстер dnd: до якого кроку доходять",
        [],
        thresholds=steps((None, ACCENT)),
        description="Візити, що дійшли до кроку майстра персонажа (подія wizard-step, властивість step).",
    )
    funnel["options"]["reduceOptions"] = {"calcs": [], "fields": "", "values": True}
    d.add(
        on_umami(
            funnel,
            'SELECT d.string_value AS "Крок", count(DISTINCT e.visit_id) AS "Візитів"'
            " FROM umami.event_data d JOIN umami.website_event e ON e.event_id = d.website_event_id"
            f" WHERE {where('d')} AND e.event_name = 'wizard-step' AND d.data_key = 'step'"
            " GROUP BY 1 ORDER BY 2 DESC",
        ),
        6,
        9,
    )

    d.add(row("Останні події"))
    d.add(
        table(
            "Останні 30 подій",
            'SELECT e.created_at AS "Час", e.hostname AS "Сайт",'
            " CASE e.event_type WHEN 1 THEN 'перегляд' ELSE e.event_name END AS \"Подія\","
            ' e.url_path AS "Сторінка", s.device AS "Пристрій", s.country AS "Країна"'
            f" {EV} LEFT JOIN umami.session s USING (session_id) WHERE {w} ORDER BY e.created_at DESC LIMIT 30",
        ),
        24,
        10,
    )
    return d


DASHBOARDS = (overview, vps, projects, analytics)


def build(out: Path) -> list[Path]:
    out.mkdir(parents=True, exist_ok=True)
    written = []
    for make in DASHBOARDS:
        board = make()
        path = out / f"{board.uid}.json"
        path.write_text(json.dumps(board.json(), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
        written.append(path)
    return written


if __name__ == "__main__":
    for path in build(Path(sys.argv[1] if len(sys.argv) > 1 else "out")):
        print(path)
