#!/usr/bin/env python3
"""stats-board: the pinned status of voronin.app in the owner's Telegram chat.

It also delivers Grafana's alerts (a webhook on :8080): one message per alert, deleted once the
alert resolves, so the chat holds only what is wrong now.

Every minute it gathers the state (VictoriaMetrics; Grafana for alerts, GA4 and Sentry, every
5 minutes for the two SaaS) and edits one message of @voronin_stats_bot in place. At 05:00 Kyiv
it sends a fresh one, pins it and deletes yesterday's. Telegram's own HTML only (no CSS), so the
look is bold, monospace bars and status dots. When the bot API's widgets reach this bot, the same
snapshot can feed a widget instead (docs/alerts.md).

Standard library only; runs in the stats image (deploy/compose.yml → stats-board).
"""

from __future__ import annotations

import base64
import contextlib
import datetime as dt
import html
import json
import logging
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

sys.path.insert(0, os.environ.get("STATS_LIB", str(Path(__file__).resolve().parents[1] / "grafana")))
from dashboards import GA_PROPERTY, SENTRY_ISSUES, sentry_issues  # noqa: E402  (one source for the GA/Sentry queries)

KYIV = ZoneInfo("Europe/Kyiv")
NEW_DAY_HOUR = 5
SITE = "https://stats.voronin.app"
SAAS_EVERY = 5  # minutes between GA4 / Sentry reads (their quotas; the numbers move slowly)
MAX_ALERTS = 6
WEEKDAYS = ("понеділок", "вівторок", "середа", "четвер", "пʼятниця", "субота", "неділя")
MONTHS = (
    "січня", "лютого", "березня", "квітня", "травня", "червня",
    "липня", "серпня", "вересня", "жовтня", "листопада", "грудня",
)  # fmt: skip

log = logging.getLogger("stats-board")


# --- What the message shows -------------------------------------------------------------------


@dataclass
class Snapshot:
    """None anywhere means «couldn't read it»; the message shows a dash, not a zero."""

    services: dict[str, bool] | None = None
    alerts: list[tuple[str, str]] | None = None  # (severity, summary), firing only
    cpu: float | None = None
    mem: float | None = None
    disk: float | None = None
    net_in: float | None = None  # bit/s
    net_out: float | None = None
    projects: dict[str, float] | None = None  # slug → % of its mem_limit
    online: int | None = None
    users_today: int | None = None
    views_today: int | None = None
    users_by_site: dict[str, int] | None = None  # host → people today
    new_errors: int | None = None
    backup_age: float | None = None  # seconds; None: backups are off
    tls_days: float | None = None
    pg_up: bool | None = None
    pg_conn: float | None = None
    extra: dict[str, Any] = field(default_factory=dict)


def bar(percent: float, width: int = 10) -> str:
    filled = max(0, min(width, round(percent / 100 * width)))
    return "█" * filled + "░" * (width - filled)


def mark(percent: float, warn: float, danger: float) -> str:
    return "  🔴" if percent >= danger else "  🟡" if percent >= warn else ""


def num(value: float | int | None, suffix: str = "") -> str:
    return "—" if value is None else f"{value:.0f}{suffix}"


def speed(bits: float | None) -> str:
    if bits is None:
        return "—"
    return f"{bits / 1e6:.1f} Мбіт/с" if bits >= 1e6 else f"{bits / 1e3:.0f} кбіт/с"


def age(seconds: float) -> str:
    hours = seconds / 3600
    return f"{hours:.0f} год тому" if hours < 48 else f"{hours / 24:.0f} дн. тому"


def render(s: Snapshot, now: dt.datetime) -> str:
    def e(text: str) -> str:
        return html.escape(text, quote=False)

    lines = [
        f"<b>voronin.app</b> · стан на {now:%H:%M}",
        f"<i>{WEEKDAYS[now.weekday()]}, {now.day} {MONTHS[now.month - 1]} · оновлюється щохвилини</i>",
        "",
    ]

    if s.services is None:
        lines.append("⚪️ <b>Сервіси: немає даних</b>")
    else:
        down = sorted(slug for slug, up in s.services.items() if not up)
        if down:
            lines.append(f"🔴 <b>Не відповідає: {e(', '.join(down))}</b>")
        else:
            lines.append("🟢 <b>Усі сервіси працюють</b>")
        lines.append(" · ".join(f"{'🔴 ' if not up else ''}{e(slug)}" for slug, up in sorted(s.services.items())))
    lines.append("")

    if s.alerts is None:
        lines.append("⚪️ Сповіщення: немає даних")
    elif not s.alerts:
        lines.append("✅ Сповіщень немає")
    else:
        for severity, summary in s.alerts[:MAX_ALERTS]:
            lines.append(f"{'🔴' if severity == 'critical' else '🟠'} {e(summary)}")
        if len(s.alerts) > MAX_ALERTS:
            lines.append(f"<i>і ще {len(s.alerts) - MAX_ALERTS}</i>")
    lines.append("")

    vps = []
    for label, value, warn, danger in (("CPU", s.cpu, 70, 90), ("Пам'ять", s.mem, 80, 92), ("Диск", s.disk, 75, 85)):
        if value is None:
            vps.append(f"{label:<8}{'—':>16}")
        else:
            vps.append(f"{label:<8}{bar(value)} {value:>3.0f} %{mark(value, warn, danger)}")
    vps.append(f"{'Мережа':<8}↓ {speed(s.net_in)}  ↑ {speed(s.net_out)}")
    lines += ["<b>VPS</b>", "<pre>" + e("\n".join(vps)) + "</pre>", ""]

    if s.projects:
        width = max(len(slug) for slug in s.projects) + 2
        rows = [
            f"{slug:<{width}}{bar(p)} {p:>3.0f} %{mark(p, 80, 90)}"
            for slug, p in sorted(s.projects.items(), key=lambda kv: -kv[1])
        ]
        lines += ["<b>Проєкти</b> · пам'ять від ліміту", "<pre>" + e("\n".join(rows)) + "</pre>", ""]

    lines += [
        f'<b>Люди</b> · GA4 · <a href="{SITE}/d/analytics">аналітика</a>',
        f"👥 зараз <b>{num(s.online)}</b> · сьогодні <b>{num(s.users_today)}</b> · переглядів <b>{num(s.views_today)}</b>",
    ]
    if s.users_by_site:
        sites = sorted(s.users_by_site.items(), key=lambda kv: -kv[1])
        lines.append(
            " · ".join(
                f'<a href="{SITE}/d/analytics?var-host={urllib.parse.quote(host)}">{e(site_name(host))}</a> {n}'
                for host, n in sites
            )
        )
    lines += [
        "",
        "<b>Помилки</b> · Sentry",
        f"🐞 нових за 24 год: <b>{num(s.new_errors)}</b>",
        "",
        "<b>Платформа</b>",
    ]
    if s.backup_age is None:
        lines.append("💾 Бекап: вимкнено")
    else:
        lines.append(f"💾 Бекап: {age(s.backup_age)}{'  🔴' if s.backup_age > 26 * 3600 else ''}")
    tls = "—" if s.tls_days is None else f"ще {s.tls_days:.0f} дн.{'  🟡' if s.tls_days < 21 else ''}"
    pg = "немає даних" if s.pg_up is None else "лежить 🔴" if not s.pg_up else f"{num(s.pg_conn, ' %')} з'єднань"
    lines.append(f"🔒 HTTPS-сертифікати: {tls}")
    lines.append(f"🐘 Postgres: {pg}")
    return "\n".join(lines)


KEYBOARD = {
    "inline_keyboard": [
        [
            {"text": "Огляд", "url": f"{SITE}/d/overview"},
            {"text": "Проєкти", "url": f"{SITE}/d/projects"},
            {"text": "Платформа", "url": f"{SITE}/d/platform"},
        ],
        [
            {"text": "Аналітика (GA4)", "url": f"{SITE}/d/analytics"},
            {"text": "Помилки (Sentry)", "url": f"{SITE}/d/errors"},
        ],
    ]
}


def site_name(host: str) -> str:
    """dnd.voronin.app → dnd; the home page stays voronin.app."""
    return host.removesuffix(".voronin.app") if host != "voronin.app" else host


# --- Where the numbers come from ----------------------------------------------------------------


class Sources:
    def __init__(self, vm: str, grafana: str, grafana_auth: str) -> None:
        self.vm = vm.rstrip("/")
        self.grafana = grafana.rstrip("/")
        self.auth = "Basic " + base64.b64encode(grafana_auth.encode()).decode()

    def _get(self, url: str, data: dict | None = None, *, grafana: bool = False) -> Any:
        body = None if data is None else json.dumps(data).encode()
        headers = {"Content-Type": "application/json"}
        if grafana:
            headers["Authorization"] = self.auth
        req = urllib.request.Request(url, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.load(r)

    def vector(self, expr: str) -> list[tuple[dict[str, str], float]]:
        r = self._get(f"{self.vm}/api/v1/query?" + urllib.parse.urlencode({"query": expr}))
        return [(x["metric"], float(x["value"][1])) for x in r["data"]["result"]]

    def scalar(self, expr: str) -> float | None:
        v = self.vector(expr)
        return v[0][1] if v else None

    def by(self, expr: str, label: str = "slug") -> dict[str, float]:
        return {m.get(label, ""): value for m, value in self.vector(expr)}

    def alerts(self) -> list[tuple[str, str]]:
        r = self._get(f"{self.grafana}/api/prometheus/grafana/api/v1/alerts", grafana=True)
        firing = [a for a in r["data"]["alerts"] if a.get("state", "").lower() in {"alerting", "firing"}]
        order = {"critical": 0, "warning": 1}
        firing.sort(key=lambda a: (order.get(a["labels"].get("severity", ""), 2), a.get("activeAt", "")))
        return [
            (a["labels"].get("severity", ""), a["annotations"].get("summary") or a["labels"].get("alertname", ""))
            for a in firing
        ]

    def grafana_number(self, query: dict[str, Any], since: str) -> float | None:
        body = {"from": since, "to": "now", "queries": [{"refId": "A", **query}]}
        r = self._get(f"{self.grafana}/api/ds/query", body, grafana=True)
        frames = r["results"]["A"].get("frames", [])
        for frame in frames:
            fields = frame["schema"]["fields"]
            values = frame["data"]["values"]
            for f, column in zip(fields, values, strict=False):
                if f.get("type") == "number" and column:
                    return float(sum(x or 0 for x in column)) if len(column) > 1 else float(column[-1] or 0)
        return 0.0 if frames else None

    def ga(self, metric: str, *, mode: str = "table", since: str = "now/d") -> int | None:
        query = {
            "datasource": {"type": "blackcowmoo-googleanalytics-datasource", "uid": "ga"},
            **GA_PROPERTY,
            "profileId": "",
            "mode": mode,
            "metrics": [metric],
            "dimensions": [],
            "timeDimension": "",
            "dimensionFilter": None,
            "cacheDurationSeconds": 60,
        }
        value = self.grafana_number(query, since)
        return None if value is None else int(value)

    def ga_by_site(self, metric: str) -> dict[str, int]:
        query = {
            "datasource": {"type": "blackcowmoo-googleanalytics-datasource", "uid": "ga"},
            **GA_PROPERTY,
            "profileId": "",
            "mode": "table",
            "metrics": [metric],
            "dimensions": ["hostName"],
            "timeDimension": "",
            "dimensionFilter": None,
            "cacheDurationSeconds": 60,
        }
        body = {"from": "now/d", "to": "now", "queries": [{"refId": "A", **query}]}
        r = self._get(f"{self.grafana}/api/ds/query", body, grafana=True)
        out: dict[str, int] = {}
        for frame in r["results"]["A"].get("frames", []):
            names = [f["name"] for f in frame["schema"]["fields"]]
            values = frame["data"]["values"]
            if "hostName" not in names or metric not in names:
                continue
            hosts, counts = values[names.index("hostName")], values[names.index(metric)]
            for host, count in zip(hosts, counts, strict=False):
                if host and host.endswith("voronin.app") and count:
                    out[host] = out.get(host, 0) + int(float(count))
        return out

    def sentry_recent(self, minutes: int = 15, limit: int = 5) -> list[dict[str, str]]:
        """The issues with events in the last minutes, newest first: what a Sentry alert is about."""
        query = {
            "datasource": {"type": "grafana-sentry-datasource", "uid": "sentry"},
            **sentry_issues(f"lastSeen:-{minutes}m", sort="date", limit=limit, projects=[]),
        }
        body = {"from": f"now-{minutes}m", "to": "now", "queries": [{"refId": "A", **query}]}
        r = self._get(f"{self.grafana}/api/ds/query", body, grafana=True)
        out = []
        for frame in r["results"]["A"].get("frames", []):
            names = [f["name"] for f in frame["schema"]["fields"]]
            columns = dict(zip(names, frame["data"]["values"], strict=False))
            for i in range(len(columns.get("Title", []))):
                out.append(
                    {k: str(columns[k][i]) for k in ("Title", "Permalink", "Project.Slug", "Count") if k in columns}
                )
        return out[:limit]

    def sentry_new_issues(self) -> int | None:
        query = {
            "datasource": {"type": "grafana-sentry-datasource", "uid": "sentry"},
            **sentry_issues("is:unresolved firstSeen:-24h", limit=100, projects=[]),
        }
        body = {"from": "now-24h", "to": "now", "queries": [{"refId": "A", **query}]}
        r = self._get(f"{self.grafana}/api/ds/query", body, grafana=True)
        frames = r["results"]["A"].get("frames", [])
        if not frames:
            return 0
        values = frames[0]["data"]["values"]
        return len(values[0]) if values else 0


PROXY_FS = 'mountpoint="/"'


def collect(src: Sources, saas: bool, last: Snapshot | None) -> Snapshot:
    s = Snapshot()

    def attempt(name: str, fn):
        try:
            return fn()
        except Exception as exc:  # one source down must not blank the rest
            log.warning("%s: %s", name, exc)
            return None

    s.services = attempt("services", lambda: {k: v >= 1 for k, v in src.by("max by (slug) (probe_success)").items()})
    s.alerts = attempt("alerts", src.alerts)
    s.cpu = attempt("cpu", lambda: src.scalar('100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[1m])))'))
    s.mem = attempt(
        "mem", lambda: src.scalar("100 * (1 - node_memory_MemAvailable_bytes / node_memory_MemTotal_bytes)")
    )
    s.disk = attempt(
        "disk",
        lambda: src.scalar(
            f"100 * (1 - node_filesystem_avail_bytes{{{PROXY_FS}}} / node_filesystem_size_bytes{{{PROXY_FS}}})"
        ),
    )
    s.net_in = attempt("net", lambda: src.scalar('sum(rate(node_network_receive_bytes_total{device=~"e.*"}[1m])) * 8'))
    s.net_out = attempt(
        "net", lambda: src.scalar('sum(rate(node_network_transmit_bytes_total{device=~"e.*"}[1m])) * 8')
    )
    s.projects = attempt(
        "projects",
        lambda: src.by(
            'sum by (slug) (container_memory_working_set_bytes{name!=""})'
            ' / sum by (slug) (container_spec_memory_limit_bytes{name!=""} > 0) * 100'
        ),
    )
    s.backup_age = attempt("backup", lambda: src.scalar("time() - max(stats_backup_last_success_timestamp_seconds)"))
    s.tls_days = attempt("tls", lambda: src.scalar("min((probe_ssl_earliest_cert_expiry - time()) / 86400)"))
    pg = attempt("pg", lambda: src.scalar("min(pg_up)"))
    s.pg_up = None if pg is None else pg >= 1
    s.pg_conn = attempt(
        "pg", lambda: src.scalar("sum(pg_stat_database_numbackends) / max(pg_settings_max_connections) * 100")
    )
    # Every SAAS_EVERY minutes, and every minute while a number is missing (Grafana starting).
    missing = last is None or None in (last.online, last.users_today, last.views_today, last.new_errors)
    if saas or missing:
        s.online = attempt("ga realtime", lambda: src.ga("activeUsers", mode="realtime", since="now-30m"))
        s.users_today = attempt("ga users", lambda: src.ga("activeUsers"))
        s.views_today = attempt("ga views", lambda: src.ga("screenPageViews"))
        s.users_by_site = attempt("ga sites", lambda: src.ga_by_site("activeUsers"))
        s.new_errors = attempt("sentry", src.sentry_new_issues)
    else:
        s.online, s.users_today, s.views_today = last.online, last.users_today, last.views_today
        s.users_by_site = last.users_by_site
        s.new_errors = last.new_errors
    return s


# --- Telegram -------------------------------------------------------------------------------------


class TelegramError(Exception):
    def __init__(self, description: str, retry_after: int = 0) -> None:
        super().__init__(description)
        self.description = description
        self.retry_after = retry_after


class Telegram:
    def __init__(self, token: str, chat_id: int) -> None:
        self.base = f"https://api.telegram.org/bot{token}/"
        self.chat_id = chat_id

    def call(self, method: str, **params: Any) -> Any:
        req = urllib.request.Request(
            self.base + method,
            data=json.dumps({"chat_id": self.chat_id, **params}, ensure_ascii=False).encode(),
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)["result"]
        except urllib.error.HTTPError as exc:
            body = json.load(exc)
            raise TelegramError(
                body.get("description", str(exc)), body.get("parameters", {}).get("retry_after", 0)
            ) from None

    def send(self, text: str) -> int:
        msg = self.call(
            "sendMessage", text=text, parse_mode="HTML", reply_markup=KEYBOARD, disable_notification=True,
            link_preview_options={"is_disabled": True},
        )  # fmt: skip
        return msg["message_id"]

    def notify(self, text: str) -> int:
        """An alert: with sound (Grafana's night quiet hours already held warnings back)."""
        msg = self.call("sendMessage", text=text, parse_mode="HTML", link_preview_options={"is_disabled": True})
        return msg["message_id"]

    def edit(self, message_id: int, text: str) -> None:
        try:
            self.call(
                "editMessageText", message_id=message_id, text=text, parse_mode="HTML", reply_markup=KEYBOARD,
                link_preview_options={"is_disabled": True},
            )  # fmt: skip
        except TelegramError as exc:
            if "message is not modified" not in exc.description:
                raise

    def pin(self, message_id: int) -> None:
        self.call("pinChatMessage", message_id=message_id, disable_notification=True)

    def delete(self, message_id: int) -> None:
        try:
            self.call("deleteMessage", message_id=message_id)
        except TelegramError as exc:  # already gone, or older than 48 h: unpin at least
            log.info("delete %s: %s", message_id, exc.description)
            with contextlib.suppress(TelegramError):
                self.call("unpinChatMessage", message_id=message_id)


# --- Alerts: Grafana's webhook → one message per alert, deleted once it resolves ------------------

REMIND_AFTER = 3.5 * 3600  # Grafana repeats a firing alert every 4 h: then the message is re-sent


def alert_text(alert: dict[str, Any], issues: list[dict[str, str]] | None = None) -> str:
    labels, notes = alert.get("labels", {}), alert.get("annotations", {})
    rule = labels.get("rulename") or labels.get("alertname", "")
    summary = notes.get("summary") or f"{rule}: немає даних або запит не вдався"
    dot = "🔴" if labels.get("severity") == "critical" else "🟠"
    link = notes.get("link")
    text = f"{dot} {html.escape(summary, quote=False)}"
    text += f' · <a href="{html.escape(link)}">панель</a>' if link else ""
    if labels.get("source") == "sentry":
        for issue in issues or []:
            title = html.escape(issue.get("Title", "")[:120], quote=False)
            url = issue.get("Permalink", "")
            name = f'<a href="{html.escape(url)}">{title}</a>' if url.startswith("https://") else title
            where = html.escape(issue.get("Project.Slug", ""), quote=False)
            text += f"\n• {name} · {where} · {issue.get('Count', '?')} раз"
        text += f'\n<a href="{SENTRY_ISSUES}?statsPeriod=24h">усі в Sentry</a>'
    return text


class Alerts:
    """Remembers which message tells about which alert (Grafana's fingerprint), in /state."""

    def __init__(self, tg: Telegram, path: Path, sentry: Callable[[], list[dict[str, str]]] | None = None) -> None:
        self.tg, self.path, self.sentry = tg, path, sentry
        self.lock = threading.Lock()
        self.sent: dict[str, dict[str, float]] = load(path)

    def handle(self, payload: dict[str, Any], now: float | None = None) -> None:
        now = time.time() if now is None else now
        with self.lock:
            for alert in payload.get("alerts", []):
                fp = alert.get("fingerprint") or json.dumps(alert.get("labels", {}), sort_keys=True)
                known = self.sent.get(fp)
                if alert.get("status") == "resolved":
                    if known is None:
                        continue
                    del self.sent[fp]
                    # Sentry's alert passes with its 15-minute window: what broke stays readable.
                    if alert.get("labels", {}).get("resolve") != "silent":
                        self.tg.delete(int(known["id"]))
                    continue
                if known and now - known["at"] < REMIND_AFTER:
                    continue  # the group got a new member: this one is already in the chat
                issues = None
                if alert.get("labels", {}).get("source") == "sentry" and self.sentry:
                    try:
                        issues = self.sentry()
                    except Exception as exc:  # the alert goes out anyway, with the link to Sentry
                        log.warning("sentry issues: %s", exc)
                message_id = self.tg.notify(alert_text(alert, issues))
                if known:
                    self.tg.delete(int(known["id"]))  # the reminder replaces the old message
                self.sent[fp] = {"id": message_id, "at": now}
            save(self.path, self.sent)


def serve(alerts: Alerts, wake: threading.Event, port: int = 8080) -> ThreadingHTTPServer:
    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802
            if self.path != "/grafana":
                self.send_error(404)
                return
            try:
                payload = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
                alerts.handle(payload)
                wake.set()  # the pinned status shows the change right away
                self.send_response(200)
            except TelegramError as exc:
                log.warning("alert to telegram: %s", exc.description)
                self.send_response(502)  # Grafana retries
            except Exception:
                log.exception("alert webhook")
                self.send_response(500)
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200 if self.path == "/healthz" else 404)
            self.end_headers()

        def log_message(self, *args: Any) -> None:
            pass

    server = ThreadingHTTPServer(("0.0.0.0", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# --- The loop -------------------------------------------------------------------------------------


def day_start(now: dt.datetime) -> dt.datetime:
    """The current «day» of the board: since the last 05:00 in Kyiv."""
    start = now.replace(hour=NEW_DAY_HOUR, minute=0, second=0, microsecond=0)
    return start if now >= start else start - dt.timedelta(days=1)


def load(path: Path) -> dict[str, Any]:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def save(path: Path, state: dict[str, Any]) -> None:
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state), encoding="utf-8")
    tmp.replace(path)


def tick(tg: Telegram, text: str, now: dt.datetime, state: dict[str, Any]) -> dict[str, Any]:
    """Edit today's message, or start a new day: send, pin, delete yesterday's."""
    current = state.get("message_id")
    fresh = current is None or state.get("sent_at", 0) < day_start(now).timestamp()
    if not fresh:
        try:
            tg.edit(current, text)
            return state
        except TelegramError as exc:
            if "not found" not in exc.description and "can't be edited" not in exc.description:
                raise
            log.info("message %s is gone (%s): a new one", current, exc.description)
    message_id = tg.send(text)
    tg.pin(message_id)
    if current is not None:
        tg.delete(current)
    return {"message_id": message_id, "sent_at": now.timestamp()}


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="stats-board: %(message)s")
    token = os.environ["STATS_TELEGRAM_BOT_TOKEN"]
    chat_id = int(os.environ["STATS_TELEGRAM_CHAT_ID"])
    tg = Telegram(token, chat_id)
    src = Sources(
        os.environ.get("STATS_VM_URL", "http://stats-vm:8428"),
        os.environ.get("STATS_GRAFANA_URL", "http://stats-grafana:3000"),
        "admin:" + os.environ["STATS_GRAFANA_ADMIN_PASSWORD"],
    )
    path = Path(os.environ.get("STATS_BOARD_STATE", "/state/board.json"))
    state = load(path)
    wake = threading.Event()
    serve(Alerts(tg, path.with_name("alerts.json"), src.sentry_recent), wake)
    last: Snapshot | None = None
    minute = 0
    while True:
        started = time.time()
        now = dt.datetime.now(KYIV)
        try:
            snap = collect(src, saas=minute % SAAS_EVERY == 0, last=last)
            state = tick(tg, render(snap, now), now, state)
            save(path, state)
            last = snap
        except TelegramError as exc:
            log.warning("telegram: %s", exc.description)
            if exc.retry_after:
                time.sleep(exc.retry_after)
        except Exception:  # never a crash loop: log it and try again next minute
            log.exception("tick failed")
        minute += 1
        # On the minute (the clock in the message turns over), or at once when an alert arrives.
        wake.wait(max(1.0, 60 - (time.time() % 60)) if time.time() - started < 59 else 1.0)
        wake.clear()


if __name__ == "__main__":
    main()
