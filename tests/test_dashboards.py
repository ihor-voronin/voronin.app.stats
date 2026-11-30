"""The dashboards build, every panel queries VictoriaMetrics, and every cAdvisor metric they use
survives the scrape filter (deploy/scrape.yml keeps only what the dashboards need)."""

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


def exprs(board: dict) -> list[str]:
    return [t["expr"] for p in board["panels"] for t in p.get("targets", [])]


def test_the_three_dashboards(boards):
    assert set(boards) == {"overview", "vps", "projects"}
    assert boards["vps"]["refresh"] == "5s"
    for board in boards.values():
        assert board["editable"] is False
        assert "stats" in board["tags"]


def test_panels_fit_and_query_vm(boards):
    for board in boards.values():
        ids = [p["id"] for p in board["panels"]]
        assert len(ids) == len(set(ids))
        for panel in board["panels"]:
            pos = panel["gridPos"]
            assert pos["x"] >= 0 and pos["x"] + pos["w"] <= 24, panel["title"]
            if panel["type"] != "row":
                assert panel["datasource"]["uid"] == "vm"
                assert panel["targets"] and all(t["expr"].strip() for t in panel["targets"]), panel["title"]


def test_brackets_balance(boards):
    for board in boards.values():
        for expr in exprs(board):
            for open_, close in ("()", "{}", "[]"):
                assert expr.count(open_) == expr.count(close), expr


def test_cadvisor_metrics_are_kept_by_the_scrape_filter(boards):
    scrape = yaml.safe_load((ROOT / "deploy" / "scrape.yml").read_text(encoding="utf-8"))
    cadvisor = next(job for job in scrape["scrape_configs"] if job["job_name"] == "cadvisor")
    keep = next(rule["regex"] for rule in cadvisor["metric_relabel_configs"] if rule.get("action") == "keep")
    used = {m for board in boards.values() for e in exprs(board) for m in re.findall(r"\b(container_\w+)", e)}
    assert used
    missing = sorted(m for m in used if not re.fullmatch(keep, m))
    assert not missing, f"dropped by deploy/scrape.yml: {missing}"


def test_projects_row_repeats_per_slug(boards):
    rows = [p for p in boards["projects"]["panels"] if p["type"] == "row"]
    assert rows and rows[0]["repeat"] == "slug"
