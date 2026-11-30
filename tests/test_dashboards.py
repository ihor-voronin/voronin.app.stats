"""The dashboards build, every panel queries one of our data sources (VictoriaMetrics, GA4, Sentry), and every cAdvisor
metric they use survives the scrape filter (deploy/scrape.yml keeps only what they need)."""

from __future__ import annotations

import importlib.util
import json
import re
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("dashboards", ROOT / "grafana" / "dashboards.py")
dashboards = importlib.util.module_from_spec(spec)
sys.modules["dashboards"] = dashboards  # dataclasses look their module up
spec.loader.exec_module(dashboards)


@pytest.fixture(scope="module")
def boards(tmp_path_factory) -> dict[str, dict]:
    out = tmp_path_factory.mktemp("dashboards")
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in dashboards.build(out)}


def queries(board: dict, key: str) -> list[str]:
    return [t[key] for p in board["panels"] for t in p.get("targets", []) if key in t]


def test_the_dashboards(boards):
    assert set(boards) == {"overview", "vps", "projects", "analytics", "errors", "platform"}
    assert boards["vps"]["refresh"] == "5s"
    for board in boards.values():
        assert board["editable"] is False
        assert board["tags"] in (["stats"], ["stats-details"])


def test_panels_fit_and_query_our_sources(boards):
    for board in boards.values():
        ids = [p["id"] for p in board["panels"]]
        assert len(ids) == len(set(ids))
        for panel in board["panels"]:
            pos = panel["gridPos"]
            assert pos["x"] >= 0 and pos["x"] + pos["w"] <= 24, panel["title"]
            if panel["type"] in {"row", "alertlist"}:  # the alert list reads Grafana itself
                continue
            uid = panel["datasource"]["uid"]
            assert uid in {"vm", "ga", "sentry"}, panel["title"]
            assert panel["targets"], panel["title"]
            for target in panel["targets"]:
                assert target["datasource"]["uid"] == uid
                if uid == "vm":
                    assert target["expr"].strip(), panel["title"]
                elif uid == "ga":
                    assert target["webPropertyId"] == "properties/566223264" and target["metrics"], panel["title"]
                    assert target["mode"] in {"table", "time series", "realtime"}, panel["title"]
                    if target["mode"] == "time series":
                        assert target["timeDimension"] and target["timeDimension"] not in target["dimensions"]
                else:
                    assert target["queryType"] in {"issues", "events", "eventsStats", "statsV2"}, panel["title"]


def test_brackets_balance(boards):
    for board in boards.values():
        for query in queries(board, "expr"):
            for open_, close in ("()", "{}", "[]"):
                assert query.count(open_) == query.count(close), query


def test_cadvisor_metrics_are_kept_by_the_scrape_filter(boards):
    scrape = yaml.safe_load((ROOT / "deploy" / "scrape.yml").read_text(encoding="utf-8"))
    cadvisor = next(job for job in scrape["scrape_configs"] if job["job_name"] == "cadvisor")
    keep = next(rule["regex"] for rule in cadvisor["metric_relabel_configs"] if rule.get("action") == "keep")
    used = {m for board in boards.values() for e in queries(board, "expr") for m in re.findall(r"\b(container_\w+)", e)}
    assert used
    missing = sorted(m for m in used if not re.fullmatch(keep, m))
    assert not missing, f"dropped by deploy/scrape.yml: {missing}"


def test_projects_row_repeats_per_slug(boards):
    rows = [p for p in boards["projects"]["panels"] if p["type"] == "row"]
    assert rows and rows[0]["repeat"] == "slug"


def test_analytics_keeps_to_the_chosen_sites(boards):
    for panel in boards["analytics"]["panels"]:
        for target in panel.get("targets", []):
            if target.get("mode") in {"table", "time series"}:
                assert "$host" in str(target["dimensionFilter"]), panel["title"]


def test_errors_keep_to_the_chosen_projects(boards):
    for panel in boards["errors"]["panels"]:
        for target in panel.get("targets", []):
            assert target["projectIds"] == ["${project}"], panel["title"]
