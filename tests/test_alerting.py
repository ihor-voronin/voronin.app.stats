"""The alerting builds, every rule reads one of our sources and says what's wrong in Ukrainian,
secrets come only from the environment, and the policy keeps the quiet hours and the 4-hour repeat."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("alerting", ROOT / "grafana" / "alerting.py")
alerting = importlib.util.module_from_spec(spec)
sys.modules["alerting"] = alerting
spec.loader.exec_module(alerting)


@pytest.fixture(scope="module")
def config(tmp_path_factory) -> dict:
    path = alerting.build(tmp_path_factory.mktemp("alerting"))
    text = path.read_text(encoding="utf-8")
    assert yaml.safe_load(text) == json.loads(text)  # what Grafana's YAML reader gets
    return json.loads(text)


def rules(config: dict) -> list[dict]:
    return [r for group in config["groups"] for r in group["rules"]]


def test_rules(config):
    found = rules(config)
    uids = [r["uid"] for r in found]
    assert len(uids) == len(set(uids))
    assert {"site-down", "http-5xx", "disk", "container-memory", "backup-stale", "sentry-errors"} <= set(uids)
    for rule in found:
        assert rule["labels"]["severity"] in {"critical", "warning"}, rule["uid"]
        assert rule["annotations"]["summary"].strip(), rule["uid"]
        assert rule["annotations"]["link"].startswith("https://stats.voronin.app/d/"), rule["uid"]
        refs = {d["refId"] for d in rule["data"]}
        assert rule["condition"] in refs
        for data in rule["data"]:
            assert data["datasourceUid"] in {"vm", "sentry", "__expr__"}, rule["uid"]
            expr = data["model"].get("expr", "")
            for open_, close in ("()", "{}", "[]"):
                assert expr.count(open_) == expr.count(close), expr


def test_only_the_secrets_come_from_the_environment(config):
    text = json.dumps(config, ensure_ascii=False)
    assert sorted(set(re.findall(r"\$\w+", text))) == ["$STATS_TELEGRAM_BOT_TOKEN"]
    # The chat id: written in by grafana/entrypoint.sh (an expanded number would be refused).
    entrypoint = (ROOT / "grafana" / "entrypoint.sh").read_text(encoding="utf-8")
    assert alerting.CHAT_ID in text and alerting.CHAT_ID in entrypoint


def test_compose_passes_the_secrets_to_grafana():
    compose = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))
    env = compose["services"]["stats-grafana"]["environment"]
    for name in ("STATS_TELEGRAM_BOT_TOKEN", "STATS_TELEGRAM_CHAT_ID"):
        assert env[name] == f"${{{name}:?}}"


def test_policy(config):
    (policy,) = config["policies"]
    assert policy["receiver"] == "stats-board"
    assert policy["repeat_interval"] == "4h" and policy["group_by"] == ["alertname", "slug"]
    routes = {tuple(map(tuple, r["object_matchers"])): r for r in policy["routes"]}
    assert routes[(("severity", "=", "warning"),)]["mute_time_intervals"] == ["night"]
    assert routes[(("channel", "=", "direct"),)]["receiver"] == "telegram-direct"
    assert all("critical" not in str(m) for m in routes)  # critical alerts always ring
    (night,) = config["muteTimes"]
    assert night["time_intervals"][0]["location"] == "Europe/Kyiv"
    points = {p["name"]: p["receivers"][0] for p in config["contactPoints"]}
    assert points["stats-board"]["type"] == "webhook"
    assert points["stats-board"]["settings"]["url"] == "http://stats-board:8080/grafana"
    assert points["telegram-direct"]["type"] == "telegram"
    direct = [r["uid"] for r in rules(config) if r["labels"].get("channel") == "direct"]
    assert direct == ["board-down"]


def test_cadvisor_metrics_are_kept_by_the_scrape_filter(config):
    scrape = yaml.safe_load((ROOT / "deploy" / "scrape.yml").read_text(encoding="utf-8"))
    cadvisor = next(job for job in scrape["scrape_configs"] if job["job_name"] == "cadvisor")
    keep = next(rule["regex"] for rule in cadvisor["metric_relabel_configs"] if rule.get("action") == "keep")
    used = {
        m
        for r in rules(config)
        for d in r["data"]
        for m in re.findall(r"\b(container_\w+)", d["model"].get("expr", ""))
    }
    assert used and all(re.fullmatch(keep, m) for m in used), used
