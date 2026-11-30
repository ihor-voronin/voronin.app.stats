"""stats-board: the message fits Telegram, its HTML is what Telegram accepts, a day starts at
05:00 Kyiv, and a new day sends, pins and deletes yesterday's while the rest of the day edits."""

from __future__ import annotations

import datetime as dt
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "grafana"))
sys.path.insert(0, str(ROOT / "board"))
import stats_board as board  # noqa: E402

NOW = dt.datetime(2026, 11, 30, 16, 5, tzinfo=board.KYIV)
FULL = board.Snapshot(
    services={"id": True, "dndsheet": False, "home": True, "stats": True},
    alerts=[("critical", "dndsheet: сайт не відповідає <ззовні> & ще"), ("warning", "home-dtek: пам'ять 93 %")] * 4,
    cpu=12,
    mem=51,
    disk=88,
    net_in=1.2e6,
    net_out=0.4e6,
    projects={f"project{i}": i * 9 for i in range(12)},
    online=3,
    users_today=41,
    views_today=210,
    users_by_site={"dnd.voronin.app": 30, "voronin.app": 6, "homebrew.voronin.app": 5},
    new_errors=2,
    backup_age=30 * 3600,
    tls_days=12,
    pg_up=True,
    pg_conn=30,
)

# Telegram's HTML: these tags only (https://core.telegram.org/bots/api#html-style).
ALLOWED = {"b", "i", "u", "s", "a", "code", "pre", "blockquote", "tg-spoiler"}


def test_message_fits_and_uses_telegram_html():
    for snap in (FULL, board.Snapshot()):
        text = board.render(snap, NOW)
        assert len(text) <= 4096
        tags = re.findall(r"</?([a-z-]+)", text)
        assert set(tags) <= ALLOWED, set(tags) - ALLOWED
        for tag in set(tags):
            assert text.count(f"<{tag}") == text.count(f"</{tag}>"), tag
        assert "&#x27;" not in text  # apostrophes stay as they are


def test_message_says_what_matters():
    text = board.render(FULL, NOW)
    assert "Не відповідає: dndsheet" in text
    assert "&lt;ззовні&gt; &amp; ще" in text  # alert text is escaped
    assert "і ще 2" in text  # 8 alerts, 6 shown
    assert "88 %  🔴" in text  # disk over 85
    assert "/d/analytics?var-host=dnd.voronin.app" in text and ">dnd</a> 30" in text
    assert "↓ 1.2 Мбіт/с  ↑ 400 кбіт/с" in text
    assert "ще 12 дн." in text and "30 год тому  🔴" in text
    empty = board.render(board.Snapshot(), NOW)
    assert "немає даних" in empty and "Бекап: вимкнено" in empty
    assert "понеділок, 30 листопада" in empty


def test_day_starts_at_five_in_kyiv():
    assert board.day_start(NOW) == NOW.replace(hour=5, minute=0)
    early = NOW.replace(hour=4, minute=59)
    assert board.day_start(early) == (early - dt.timedelta(days=1)).replace(hour=5, minute=0)


class FakeTelegram:
    def __init__(self, missing: bool = False) -> None:
        self.calls: list[tuple[str, int]] = []
        self.texts: list[str] = []
        self.next_id = 100
        self.missing = missing

    def notify(self, text: str) -> int:
        self.next_id += 1
        self.calls.append(("notify", self.next_id))
        self.texts.append(text)
        return self.next_id

    def send(self, text: str) -> int:
        self.next_id += 1
        self.calls.append(("send", self.next_id))
        return self.next_id

    def edit(self, message_id: int, text: str) -> None:
        if self.missing:
            raise board.TelegramError("Bad Request: message to edit not found")
        self.calls.append(("edit", message_id))

    def pin(self, message_id: int) -> None:
        self.calls.append(("pin", message_id))

    def delete(self, message_id: int) -> None:
        self.calls.append(("delete", message_id))


def test_a_day_of_the_board():
    tg = FakeTelegram()
    state = board.tick(tg, "a", NOW, {})
    assert tg.calls == [("send", 101), ("pin", 101)]
    state = board.tick(tg, "b", NOW + dt.timedelta(minutes=1), state)
    assert tg.calls[-1] == ("edit", 101)
    tomorrow = (NOW + dt.timedelta(days=1)).replace(hour=5, minute=0)
    state = board.tick(tg, "c", tomorrow, state)
    assert tg.calls[-3:] == [("send", 102), ("pin", 102), ("delete", 101)]
    assert state["message_id"] == 102


def test_a_deleted_message_is_replaced():
    tg = FakeTelegram(missing=True)
    state = board.tick(tg, "a", NOW, {"message_id": 7, "sent_at": NOW.timestamp()})
    assert tg.calls == [("send", 101), ("pin", 101), ("delete", 7)]
    assert state["message_id"] == 101


def test_compose_runs_the_board():
    import yaml

    compose = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))
    service = compose["services"]["stats-board"]
    assert service["entrypoint"][-1] == "/usr/local/bin/stats-board"
    assert service["volumes"] == ["board:/state"]
    for name in ("STATS_TELEGRAM_BOT_TOKEN", "STATS_TELEGRAM_CHAT_ID", "STATS_GRAFANA_ADMIN_PASSWORD"):
        assert service["environment"][name] == f"${{{name}:?}}"


def alert(fp: str, status: str = "firing", **labels: str) -> dict:
    return {
        "fingerprint": fp,
        "status": status,
        "labels": {"alertname": "x", "severity": "critical", **labels},
        "annotations": {"summary": "dnd: сайт не відповідає <ззовні>", "link": "https://stats.voronin.app/d/overview"},
    }


def test_resolved_alerts_are_deleted(tmp_path):
    tg = FakeTelegram()
    alerts = board.Alerts(tg, tmp_path / "alerts.json")
    alerts.handle({"alerts": [alert("a")]}, now=0)
    assert tg.calls == [("notify", 101)]
    assert tg.texts[0].startswith("🔴 dnd: сайт не відповідає &lt;ззовні&gt; · <a href=")
    alerts.handle({"alerts": [alert("a"), alert("b", severity="warning")]}, now=300)  # the group grew
    assert tg.calls[-1] == ("notify", 102) and tg.texts[-1].startswith("🟠")
    alerts.handle({"alerts": [alert("a", "resolved"), alert("b")]}, now=600)
    assert ("delete", 101) in tg.calls and tg.calls.count(("notify", 102)) == 1
    alerts.handle({"alerts": [alert("b")]}, now=4 * 3600)  # Grafana's 4-hour reminder
    assert tg.calls[-2:] == [("notify", 103), ("delete", 102)]
    assert board.load(tmp_path / "alerts.json") == {"b": {"id": 103, "at": 4 * 3600}}


def test_sentry_alerts_stay(tmp_path):
    tg = FakeTelegram()
    alerts = board.Alerts(tg, tmp_path / "alerts.json")
    alerts.handle({"alerts": [alert("s", resolve="silent")]}, now=0)
    alerts.handle({"alerts": [alert("s", "resolved", resolve="silent")]}, now=900)
    assert tg.calls == [("notify", 101)]
    assert board.load(tmp_path / "alerts.json") == {}


def test_no_data_alert_has_a_text():
    text = board.alert_text({"labels": {"alertname": "DatasourceNoData", "rulename": "Диск VPS"}, "annotations": {}})
    assert text == "🟠 Диск VPS: немає даних або запит не вдався"


def test_sentry_alert_links_the_issues(tmp_path):
    tg = FakeTelegram()
    issues = [
        {
            "Title": "KeyError: 'sheet' <x>",
            "Permalink": "https://voronin-app.sentry.io/issues/42/",
            "Project.Slug": "dnd-api",
            "Count": "3",
        },
        {"Title": "TypeError", "Permalink": "", "Project.Slug": "dnd-web", "Count": "1"},
    ]
    alerts = board.Alerts(tg, tmp_path / "alerts.json", lambda: issues)
    alerts.handle({"alerts": [alert("s", resolve="silent", source="sentry", severity="warning")]}, now=0)
    text = tg.texts[0]
    assert (
        "• <a href=\"https://voronin-app.sentry.io/issues/42/\">KeyError: 'sheet' &lt;x&gt;</a> · dnd-api · 3 раз"
        in text
    )
    assert "• TypeError · dnd-web · 1 раз" in text
    assert text.endswith('<a href="https://voronin-app.sentry.io/issues/?statsPeriod=24h">усі в Sentry</a>')


def test_sentry_alert_goes_out_when_sentry_fails(tmp_path):
    def broken():
        raise OSError("down")

    tg = FakeTelegram()
    board.Alerts(tg, tmp_path / "alerts.json", broken).handle(
        {"alerts": [alert("s", resolve="silent", source="sentry")]}, now=0
    )
    assert tg.calls == [("notify", 101)] and "усі в Sentry" in tg.texts[0]
