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
# The database stats in PostgreSQL (schemas umami and glitchtip), read as stats_app:
# grafana/provisioning/datasources.
UMAMI = {"type": "grafana-postgresql-datasource", "uid": "statsdb"}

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
    """The same panel, reading the database stats with SQL instead of VictoriaMetrics."""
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
    # "stats" puts it in every dashboard's link bar; a details page opened from another one gets
    # "stats-details" instead (empty without its variable).
    tags: tuple[str, ...] = ("stats",)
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
            "tags": list(self.tags),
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
    for title, metric in (("Відвідувачі сьогодні", "activeUsers"), ("Перегляди сьогодні", "screenPageViews")):
        tile = on(
            stat(
                title,
                "",
                decimals=0,
                thresholds=steps((None, ACCENT)),
                description="GA4, усі сайти; «сьогодні» — за Києвом.",
            ),
            GA,
            {**ga([metric]), "dimensionFilter": None},
        )
        tile["timeFrom"] = "now/d"
        tile["hideTimeOverride"] = True
        d.add(tile, 6, 4)
    d.add(
        on(
            stat(
                "Зараз на сайтах",
                "",
                decimals=0,
                thresholds=steps((None, MUTED), (1, OK)),
                description="GA4 realtime, 30 хв.",
            ),
            GA,
            {**ga(["activeUsers"], mode="realtime"), "dimensionFilter": None},
        ),
        6,
        4,
    )
    d.add(
        sentry_count(
            "Нові помилки за 24 год",
            "is:unresolved firstSeen:-24h",
            thresholds=steps((None, OK), (1, DANGER)),
            description="Sentry, усі проєкти: помилки, яких раніше не було. Деталі — «Помилки».",
            projects=[],
        ),
        6,
        4,
    )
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
    d.add(
        timeseries(
            "Входи через id.voronin.app за сервісами",
            [("sum by (service) (increase(id_sign_ins_total[1h]))", "{{service}}")],
            min=0,
            stack=True,
            description="Скільки разів сервіс отримав токени входу за годину (id-bridge). «id» — акаунт і консоль.",
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Способи входу",
            [("sum by (provider) (increase(id_idp_sign_ins_total[1h]))", "{{provider}}")],
            min=0,
            stack=True,
            description="Входи, реєстрації й прив'язки за провайдером за годину.",
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Помилки входу",
            [("sum by (provider, stage) (increase(id_sign_in_errors_total[1h]))", "{{provider}} · {{stage}}")],
            min=0,
            description="start — ZITADEL не зміг почати вхід через провайдера; idp — провайдер повернув помилку.",
        ),
        8,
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


# --- Аналітика (Google Analytics 4) ------------------------------------------------------------

GA = {"type": "blackcowmoo-googleanalytics-datasource", "uid": "ga"}
SENTRY = {"type": "grafana-sentry-datasource", "uid": "sentry"}
GA_PROPERTY = {"accountId": "accounts/417683209", "webPropertyId": "properties/566223264", "timezone": "Europe/Kyiv"}
SITES = ("voronin.app", "dnd.voronin.app", "homebrew.voronin.app", "lol.voronin.app")


def on(panel: dict[str, Any], source: dict[str, str], *queries: dict[str, Any]) -> dict[str, Any]:
    """The same panel, reading another data source (GA4 or Sentry) with these targets."""
    panel["datasource"] = source
    panel["targets"] = [{"datasource": source, "refId": chr(ord("A") + i), **q} for i, q in enumerate(queries)]
    return panel


def event_is(*names: str) -> dict[str, Any]:
    return {"filter": {"fieldName": "eventName", "inListFilter": {"values": list(names)}}}


# Every GA4 query keeps to the sites chosen in the dashboard's «Сайт» variable.
ON_SITES = {"filter": {"fieldName": "hostName", "inListFilter": {"values": ["$host"]}}}


def ga(
    metrics: list[str],
    dimensions: list[str] | None = None,
    *,
    mode: str = "table",
    time: str = "",
    only: dict | None = None,
) -> dict[str, Any]:
    """A GA4 Data API report (plugin blackcowmoo-googleanalytics-datasource 0.3)."""
    sites = ON_SITES if only is None else {"andGroup": {"expressions": [ON_SITES, only]}}
    return {
        **GA_PROPERTY,
        "profileId": "",
        "mode": mode,
        "metrics": metrics,
        "dimensions": dimensions or [],
        "timeDimension": time,
        "dimensionFilter": sites,
        "cacheDurationSeconds": 300,
    }


def ga_table(
    title: str, query: dict[str, Any], *, count_field: str, rename: dict[str, str], description: str = ""
) -> dict[str, Any]:
    panel = table(title, "", description=description, count_field=rename.get(count_field, count_field))
    panel["transformations"] = [
        {"id": "organize", "options": {"renameByName": rename}},
        {"id": "sortBy", "options": {"sort": [{"field": rename.get(count_field, count_field), "desc": True}]}},
        {"id": "limit", "options": {"limitField": 25}},
    ]
    return on(panel, GA, query)


def ga_number(
    title: str, metric: str, unit: str = "short", *, decimals: int = 0, description: str = ""
) -> dict[str, Any]:
    panel = stat(title, "", unit, decimals=decimals, thresholds=steps((None, ACCENT)), description=description)
    return on(panel, GA, ga([metric]))


def analytics() -> Dashboard:
    d = Dashboard(
        "analytics",
        "Аналітика",
        "5m",
        "now-7d",
        "Google Analytics 4 (property «voronin.app»): лише відвідувачі, що погодилися на аналітику в банері"
        " бренду. Шляхи — шаблони, без ідентифікаторів. Зберігається 14 місяців. voronin.app.brand analytics.md.",
        variables=[
            {
                "type": "custom",
                "name": "host",
                "label": "Сайт",
                "query": ",".join(SITES),
                "multi": True,
                "includeAll": True,
                "current": {"text": ["All"], "value": ["$__all"]},
                "options": [],
            }
        ],
    )
    for title, metric, unit, decimals in (
        ("Відвідувачі", "activeUsers", "short", 0),
        ("Нові", "newUsers", "short", 0),
        ("Сесії", "sessions", "short", 0),
        ("Перегляди", "screenPageViews", "short", 0),
        ("Залучені сесії", "engagementRate", "percentunit", 0),
        ("Сер. тривалість сесії", "averageSessionDuration", "s", 0),
    ):
        d.add(ga_number(title, metric, unit, decimals=decimals), 4, 4)
    d.add(
        on(
            timeseries("Відвідувачі й перегляди", [], min=0, fill=20),
            GA,
            ga(["activeUsers", "screenPageViews"], mode="time series", time="dateHour"),
        ),
        16,
        8,
    )
    realtime = on(
        stat(
            "Зараз на сайтах",
            "",
            thresholds=steps((None, MUTED), (1, OK)),
            decimals=0,
            description="За останні 30 хвилин, усі сайти разом (realtime API не фільтрує за сайтом).",
        ),
        GA,
        {**ga(["activeUsers"], mode="realtime"), "dimensionFilter": None},
    )
    d.add(realtime, 8, 8)

    d.add(row("Де застрягають"))
    d.add(
        ga_table(
            "Сторінки: перегляди, відмови, залученість",
            ga(["screenPageViews", "activeUsers", "bounceRate", "averageSessionDuration"], ["hostName", "pagePath"]),
            count_field="screenPageViews",
            rename={
                "hostName": "Сайт",
                "pagePath": "Сторінка (шаблон)",
                "screenPageViews": "Перегляди",
                "activeUsers": "Відвідувачі",
                "bounceRate": "Відмови",
                "averageSessionDuration": "Сер. сесія, с",
            },
            description="Висока частка відмов на сторінці — люди приходять і йдуть, не зробивши нічого.",
        ),
        12,
        10,
    )
    d.add(
        ga_table(
            "Прокрутили до кінця (90 %)",
            ga(["eventCount", "totalUsers"], ["hostName", "pagePath"], only=event_is("scroll")),
            count_field="eventCount",
            rename={"hostName": "Сайт", "pagePath": "Сторінка", "eventCount": "Разів", "totalUsers": "Людей"},
            description="Порівняйте з переглядами: мало прокручувань на довгій сторінці — читати незручно.",
        ),
        12,
        10,
    )
    d.add(
        ga_table(
            "Пошук: що шукають",
            ga(
                ["eventCount", "totalUsers"], ["hostName", "searchTerm"], only=event_is("search", "view_search_results")
            ),
            count_field="eventCount",
            rename={"hostName": "Сайт", "searchTerm": "Запит", "eventCount": "Пошуків", "totalUsers": "Людей"},
            description="Подія search із search_term (до 100 символів, без емейлів і телефонів).",
        ),
        8,
        10,
    )
    d.add(
        ga_table(
            "Форми: почали й надіслали",
            ga(
                ["eventCount", "totalUsers"],
                ["hostName", "customEvent:form_id", "eventName"],
                only=event_is("form_start", "form_submit"),
            ),
            count_field="eventCount",
            rename={
                "hostName": "Сайт",
                "customEvent:form_id": "Форма",
                "eventName": "Дія",
                "eventCount": "Разів",
                "totalUsers": "Людей",
            },
            description="form_start без form_submit — людина почала заповнювати й кинула.",
        ),
        8,
        10,
    )
    funnel = bars(
        "Майстер dnd: до якого кроку доходять",
        [],
        thresholds=steps((None, ACCENT)),
        description="Люди, що дійшли до кроку майстра (wizard_step, параметр step).",
    )
    funnel["options"]["reduceOptions"] = {"calcs": [], "fields": "/totalUsers/", "values": True}
    d.add(on(funnel, GA, ga(["totalUsers"], ["customEvent:step"], only=event_is("wizard_step"))), 8, 10)

    d.add(row("Звідки й хто"))
    for title, dims, rename in (
        ("Джерела", ["sessionSourceMedium"], {"sessionSourceMedium": "Джерело / канал"}),
        ("Сторінки входу", ["landingPage"], {"landingPage": "Перша сторінка"}),
        ("Країни й міста", ["country", "city"], {"country": "Країна", "city": "Місто"}),
    ):
        d.add(
            ga_table(
                title,
                ga(["activeUsers"], dims),
                count_field="activeUsers",
                rename={**rename, "activeUsers": "Відвідувачі"},
            ),
            8,
            9,
        )
    for title, dims, rename in (
        ("Пристрої", ["deviceCategory"], {"deviceCategory": "Пристрій"}),
        ("Браузери", ["browser", "browserVersion"], {"browser": "Браузер", "browserVersion": "Версія"}),
        ("Системи", ["operatingSystemWithVersion"], {"operatingSystemWithVersion": "Система"}),
        ("Екрани", ["screenResolution"], {"screenResolution": "Екран"}),
    ):
        d.add(
            ga_table(
                title,
                ga(["activeUsers"], dims),
                count_field="activeUsers",
                rename={**rename, "activeUsers": "Відвідувачі"},
            ),
            6,
            9,
        )

    d.add(row("Події"))
    d.add(
        ga_table(
            "Події",
            ga(["eventCount", "totalUsers"], ["hostName", "eventName"]),
            count_field="eventCount",
            rename={"hostName": "Сайт", "eventName": "Подія", "eventCount": "Разів", "totalUsers": "Людей"},
            description="Таблиця подій кожного сервісу — у voronin.app.brand analytics.md.",
        ),
        8,
        10,
    )
    d.add(
        ga_table(
            "Записи homebrew за типом",
            ga(["eventCount"], ["eventName", "customEvent:kind"], only=event_is("entry_create", "entry_publish")),
            count_field="eventCount",
            rename={"eventName": "Подія", "customEvent:kind": "Тип", "eventCount": "Разів"},
        ),
        8,
        10,
    )
    d.add(
        ga_table(
            "Завантаження й зовнішні посилання",
            ga(["eventCount"], ["eventName", "fileName", "linkDomain"], only=event_is("file_download", "click")),
            count_field="eventCount",
            rename={"eventName": "Подія", "fileName": "Файл", "linkDomain": "Домен", "eventCount": "Разів"},
        ),
        8,
        10,
    )
    return d


# --- Помилки (Sentry) ---------------------------------------------------------------------------

# Sentry's web UI for one issue; the plugin returns its Permalink.
SENTRY_ISSUES = "https://voronin-app.sentry.io/issues/"


def sentry_issues(
    query: str, sort: str = "date", limit: int = 100, *, projects: list[str] | None = None
) -> dict[str, Any]:
    return {
        "queryType": "issues",
        "projectIds": ["${project}"] if projects is None else projects,
        "environments": [],
        "issuesQuery": query,
        "issuesSort": sort,
        "issuesLimit": limit,
    }


def issue_table(title: str, query: dict[str, Any], *, description: str = "") -> dict[str, Any]:
    panel = table(title, "", description=description, count_field="Подій")
    panel["transformations"] = [
        {
            "id": "organize",
            "options": {
                "indexByName": {
                    "Project.Slug": 0,
                    "Title": 1,
                    "Culprit": 2,
                    "Level": 3,
                    "Count": 4,
                    "UserCount": 5,
                    "FirstSeen": 6,
                    "LastSeen": 7,
                    "Status": 8,
                    "Permalink": 9,
                },  # fmt: skip
                "renameByName": {
                    "Project.Slug": "Проєкт",
                    "Title": "Помилка",
                    "Culprit": "Де",
                    "Level": "Рівень",
                    "Count": "Подій",
                    "UserCount": "Людей",
                    "FirstSeen": "Вперше",
                    "LastSeen": "Востаннє",
                    "Status": "Статус",
                },  # fmt: skip
                "excludeByName": {
                    name: True
                    for name in (
                        "ID",
                        "ShortID",
                        "Substatus",
                        "Type",
                        "Platform",
                        "HasSeen",
                        "IsUnhandled",
                        "IsPublic",
                        "Project.ID",
                        "Project.Name",
                        "Project.Platform",
                        "Permalink",
                    )  # fmt: skip
                },
            },
        }
    ]
    panel["fieldConfig"]["overrides"] += [
        {
            "matcher": {"id": "byName", "options": "Помилка"},
            "properties": [
                {
                    "id": "links",
                    "value": [{"title": "Відкрити в Sentry", "url": "${__data.fields.Permalink}", "targetBlank": True}],
                }
            ],
        },
        {
            "matcher": {"id": "byName", "options": "Рівень"},
            "properties": [
                {
                    "id": "mappings",
                    "value": [
                        {
                            "type": "value",
                            "options": {
                                "fatal": {"color": DANGER, "index": 0},
                                "error": {"color": DANGER, "index": 1},
                                "warning": {"color": WARN, "index": 2},
                                "info": {"color": ACCENT, "index": 3},
                            },
                        }
                    ],
                },
                {"id": "custom.cellOptions", "value": {"type": "color-text"}},
            ],
        },
    ]
    return on(panel, SENTRY, query)


def sentry_count(
    title: str, query: str, *, thresholds: dict[str, Any], description: str = "", projects: list[str] | None = None
) -> dict[str, Any]:
    """How many issues match: the number of rows the issues query returns."""
    panel = stat(title, "", decimals=0, thresholds=thresholds, description=description, no_value="0")
    panel["options"]["reduceOptions"] = {"calcs": ["count"], "fields": "/^Title$/", "values": False}
    return on(panel, SENTRY, sentry_issues(query, limit=1000, projects=projects))


def errors() -> Dashboard:
    d = Dashboard(
        "errors",
        "Помилки",
        "1m",
        "now-7d",
        "Sentry (EU, voronin-app): винятки бекендів і фронтендів, згруповані в помилки. Персональні дані"
        " вирізаються до збереження (налаштування організації). Деталі й стек — у Sentry за посиланням.",
        variables=[
            {
                "type": "query",
                "name": "project",
                "label": "Проєкт",
                "datasource": SENTRY,
                "query": {"type": "projects"},
                "definition": "Sentry projects",
                "refresh": 1,
                "multi": True,
                "includeAll": True,
                "current": {"text": ["All"], "value": ["$__all"]},
            }
        ],
    )
    d.add(
        sentry_count(
            "Нові за 24 год",
            "is:unresolved firstSeen:-24h",
            thresholds=steps((None, OK), (1, DANGER)),
            description="Помилки, яких раніше не було. Сповіщення в Telegram — на кожну нову (етап 5).",
        ),
        6,
        4,
    )
    d.add(sentry_count("Відкриті", "is:unresolved", thresholds=steps((None, OK), (1, WARN))), 6, 4)
    accepted = stat("Подій за період", "", decimals=0, thresholds=steps((None, ACCENT)), graph=True)
    accepted["options"]["reduceOptions"] = {"calcs": ["sum"], "fields": "", "values": False}
    d.add(
        on(
            accepted,
            SENTRY,
            {
                "queryType": "statsV2",
                "projectIds": ["${project}"],
                "statsFields": ["sum(quantity)"],
                "statsGroupBy": [],
                "statsCategory": ["error"],
                "statsOutcome": ["accepted"],
                "statsReason": [],
                "statsInterval": "1h",
            },
        ),
        6,
        4,
    )
    dropped = stat(
        "Відкинуто (ліміт, фільтри)",
        "",
        decimals=0,
        thresholds=steps((None, OK), (1, WARN)),
        description="Події, які Sentry не прийняв: понад ліміт безкоштовного тарифу (5 тис./міс.), фільтри, сміття.",
    )
    dropped["options"]["reduceOptions"] = {"calcs": ["sum"], "fields": "", "values": False}
    d.add(
        on(
            dropped,
            SENTRY,
            {
                "queryType": "statsV2",
                "projectIds": ["${project}"],
                "statsFields": ["sum(quantity)"],
                "statsGroupBy": [],
                "statsCategory": ["error"],
                "statsOutcome": ["filtered", "rate_limited", "invalid", "abuse"],
                "statsReason": [],
                "statsInterval": "1h",
            },
        ),
        6,
        4,
    )
    d.add(
        on(
            timeseries("Помилки за проєктами", [], min=0, fill=20, stack=True),
            SENTRY,
            {
                "queryType": "eventsStats",
                "projectIds": ["${project}"],
                "environments": [],
                "eventsStatsQuery": "event.type:error",
                "eventsStatsYAxis": ["count()"],
                "eventsStatsGroups": ["project"],
                "eventsStatsLimit": 10,
            },
        ),
        24,
        7,
    )
    d.add(
        issue_table(
            "Відкриті помилки",
            sentry_issues("is:unresolved"),
            description="Назва веде в Sentry: стек, події, реліз, браузер. Там же — «вирішено» чи «ігнорувати».",
        ),
        24,
        12,
    )
    d.add(issue_table("Нові за період", sentry_issues("is:unresolved", sort="new", limit=50)), 14, 9)
    releases = table("За релізами", "", count_field="Подій")
    releases["transformations"] = [
        {
            "id": "organize",
            "options": {
                "indexByName": {"release": 0, "count()": 1, "count_unique(issue)": 2},
                "renameByName": {"release": "Реліз", "count()": "Подій", "count_unique(issue)": "Помилок"},
            },
        }
    ]
    d.add(
        on(
            releases,
            SENTRY,
            {
                "queryType": "events",
                "projectIds": ["${project}"],
                "environments": [],
                "eventsQuery": "event.type:error",
                "eventsFields": ["release", "count()", "count_unique(issue)"],
                "eventsSort": "count()",
                "eventsSortDirection": "desc",
                "eventsLimit": 20,
            },
        ),
        10,
        9,
    )
    return d


# --- Бекапи й платформа -------------------------------------------------------------------------

# vps-infra postgres/backup.sh writes these into /opt/stats/textfile/backup.prom (docs/alerts.md).
# Until the owner turns backups on, there are none and the tiles say so.
BACKUP_AGE = steps((None, OK), (26 * 3600, DANGER))


def alert_list() -> dict[str, Any]:
    """Grafana's own alert rules (grafana/alerting.py) that are firing or about to."""
    return {
        "type": "alertlist",
        "title": "Сповіщення зараз",
        "description": "Правила з grafana/alerting.py. Попередження вночі (23:00–08:00) не дзвонять, але видно тут.",
        "options": {
            "viewMode": "list",
            "groupMode": "default",
            "groupBy": [],
            "maxItems": 20,
            "sortOrder": 1,
            "dashboardAlerts": False,
            "alertName": "",
            "alertInstanceLabelFilter": "",
            "folder": None,
            "stateFilter": {"firing": True, "pending": True, "noData": True, "error": True, "normal": False},
        },
    }


def platform() -> Dashboard:
    d = Dashboard(
        "platform",
        "Бекапи й платформа",
        "1m",
        "now-24h",
        "Бекапи баз, TLS і доступність ззовні, стан PostgreSQL, сповіщення і сам моніторинг.",
    )
    d.add(alert_list(), 24, 6)

    d.add(row("Бекапи (vps-infra backup.sh)"))
    for title, metric, limit, empty, description in (
        (
            "Останній вдалий бекап",
            "stats_backup_last_success_timestamp_seconds",
            26 * 3600,
            "вимкнено",
            "Нічний pg_dump кожної бази. Сповіщення — якщо понад 26 год.",
        ),
        (
            "Копія поза сервером",
            "stats_backup_offsite_last_success_timestamp_seconds",
            26 * 3600,
            "вимкнено",
            "Вивантаження дампів у R2. Без нього бекап на тому ж диску, що й дані.",
        ),
        (
            "Перевірка відновлення",
            "stats_backup_restore_check_last_success_timestamp_seconds",
            8 * 86400,
            "не було",
            "Щотижня найновіший дамп кожної бази відновлюється в тимчасову базу.",
        ),
    ):
        d.add(
            stat(
                title,
                f"time() - max({metric})",
                "s",
                thresholds=steps((None, OK), (limit, DANGER)),
                no_value=empty,
                description=description,
            ),
            5,
            4,
        )
    d.add(
        stat(
            "Остання невдача",
            "max(stats_backup_last_failure_timestamp_seconds) * 1000",
            "dateTimeFromNow",
            thresholds=steps((None, WARN)),
            no_value="не було",
            description="Коли backup.sh востаннє завершився з помилкою.",
        ),
        4,
        4,
    )
    d.add(
        bars(
            "Дампи за базами",
            [("max by (database) (stats_backup_size_bytes)", "{{database}}")],
            "bytes",
            thresholds=steps((None, ACCENT)),
            description="Розмір останнього дампу кожної бази.",
        ),
        5,
        4,
    )

    d.add(row("TLS і доступність ззовні"))
    d.add(
        bars(
            "TLS: днів до кінця",
            [("min by (slug) ((probe_ssl_earliest_cert_expiry - time()) / 86400)", "{{slug}}")],
            "d",
            thresholds=steps((None, DANGER), (14, WARN), (21, OK)),
            description="Caddy оновлює сертифікат за 30 днів до кінця; менше 14 — оновлення зламалось.",
        ),
        8,
        6,
    )
    d.add(
        stat(
            "Сервіси ззовні",
            [("max by (slug) (probe_success)", "{{slug}}")],
            mappings=UPDOWN,
            thresholds=steps((None, DANGER), (1, OK)),
            background=True,
            description="blackbox через публічну адресу кожні 30 с.",
        ),
        6,
        6,
    )
    d.add(
        timeseries(
            "Відповідь ззовні",
            [("max by (slug) (probe_duration_seconds)", "{{slug}}")],
            "s",
            min=0,
            description="Повний запит з VPS через публічне ім'я: DNS, TLS, відповідь.",
        ),
        10,
        6,
    )

    d.add(row("PostgreSQL"))
    d.add(
        stat("Postgres", "min(pg_up)", mappings=UPDOWN, thresholds=steps((None, DANGER), (1, OK)), background=True),
        4,
        4,
    )
    d.add(
        stat(
            "З'єднання від ліміту",
            "sum(pg_stat_database_numbackends) / max(pg_settings_max_connections) * 100",
            "percent",
            thresholds=LOAD,
            decimals=0,
            description="Усі бази разом проти max_connections. Сповіщення — понад 80 %.",
        ),
        5,
        4,
    )
    d.add(
        stat(
            "Найдовша транзакція",
            'max(pg_stat_activity_max_tx_duration{state=~"active|idle in transaction.*"})',
            "s",
            thresholds=steps((None, OK), (60, WARN), (600, DANGER)),
            description="Відкрита транзакція тримає блокування й не дає VACUUM прибрати. Сповіщення — понад 10 хв.",
        ),
        5,
        4,
    )
    d.add(
        stat(
            "Влучання в кеш",
            "sum(rate(pg_stat_database_blks_hit[5m])) / (sum(rate(pg_stat_database_blks_hit[5m]))"
            " + sum(rate(pg_stat_database_blks_read[5m]))) * 100",
            "percent",
            thresholds=steps((None, DANGER), (90, WARN), (99, OK)),
            decimals=1,
            description="Частка читань зі shared_buffers, а не з диска.",
        ),
        5,
        4,
    )
    d.add(
        stat(
            "Дедлоки за добу",
            "sum(increase(pg_stat_database_deadlocks[24h]))",
            thresholds=steps((None, OK), (1, WARN)),
            decimals=0,
            no_value="0",
        ),
        5,
        4,
    )
    d.add(
        bars(
            "Розмір баз",
            [('max by (datname) (pg_database_size_bytes{datname!~"postgres|template.*"})', "{{datname}}")],
            "bytes",
            thresholds=steps((None, ACCENT)),
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "З'єднання за базами",
            [('sum by (datname) (pg_stat_database_numbackends{datname!~"|template.*"})', "{{datname}}")],
            stack=True,
            min=0,
        ),
        8,
        7,
    )
    d.add(
        timeseries(
            "Транзакції за секунду",
            [
                ('sum by (datname) (rate(pg_stat_database_xact_commit{datname!~"|template.*"}[1m]))', "{{datname}}"),
                ('sum(rate(pg_stat_database_xact_rollback{datname!=""}[1m]))', "відкати, усі бази"),
            ],
            "ops",
            min=0,
        ),
        8,
        7,
    )

    d.add(row("Сам моніторинг"))
    d.add(
        stat(
            "Джерела метрик",
            [("min by (job) (up)", "{{job}}")],
            mappings=UPDOWN,
            thresholds=steps((None, DANGER), (1, OK)),
            background=True,
            description="Що VictoriaMetrics збирає (deploy/scrape.yml).",
        ),
        12,
        4,
    )
    d.add(
        stat(
            "stats-janitor",
            "time() - max(stats_janitor_last_run_timestamp_seconds)",
            "s",
            thresholds=steps((None, OK), (60, WARN), (120, DANGER)),
            description="Скільки секунд тому janitor записав стан контейнерів (пише кожні 15 с).",
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Метрики на диску",
            "sum(vm_data_size_bytes)",
            "bytes",
            thresholds=steps((None, ACCENT)),
            description="Дані VictoriaMetrics (зберігання — у deploy/compose.yml).",
        ),
        4,
        4,
    )
    d.add(
        stat(
            "Вільно для метрик",
            "min(vm_free_disk_space_bytes)",
            "bytes",
            thresholds=steps((None, DANGER), (4.5e9, WARN), (8e9, OK)),
        ),
        4,
        4,
    )
    return d


DASHBOARDS = (overview, vps, projects, analytics, errors, platform)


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
