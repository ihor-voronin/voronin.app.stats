"""The image: Grafana starts with our settings, provisions the data source and the three
dashboards, and keeps the login form closed. Needs Docker (pytest -m integration)."""

from __future__ import annotations

import base64
import json
import subprocess
import time
import urllib.error
import urllib.request
import uuid
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
IMAGE = "stats:local"
pytestmark = pytest.mark.integration


def docker(*args: str) -> str:
    return subprocess.run(["docker", *args], check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="module")
def grafana():
    if not docker("images", "-q", IMAGE):
        docker("build", "--target", "runtime", "-t", IMAGE, str(ROOT))
    name = f"stats-it-{uuid.uuid4().hex[:8]}"
    docker(
        "run", "-d", "--name", name, "-p", "127.0.0.1::3000",
        "-e", "GF_SECURITY_ADMIN_PASSWORD=it-admin", "-e", "GF_SECURITY_SECRET_KEY=it-secret",
        "-e", "GF_AUTH_GENERIC_OAUTH_CLIENT_ID=it-client",
        "-e", "STATS_TELEGRAM_BOT_TOKEN=123:it", "-e", "STATS_TELEGRAM_CHAT_ID=1",
        IMAGE,
    )  # fmt: skip
    port = docker("port", name, "3000/tcp").splitlines()[0].rsplit(":", 1)[1]
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(90):
            try:
                with urllib.request.urlopen(f"{base}/api/health", timeout=2) as r:
                    if json.load(r).get("database") == "ok":
                        break
            except OSError:
                pass
            time.sleep(1)
        else:
            pytest.fail(docker("logs", name))
        yield base
    finally:
        subprocess.run(["docker", "rm", "-f", name], capture_output=True)


def api(base: str, path: str):
    auth = base64.b64encode(b"admin:it-admin").decode()
    req = urllib.request.Request(base + path, headers={"Authorization": f"Basic {auth}"})
    with urllib.request.urlopen(req, timeout=5) as r:
        return json.load(r)


def test_dashboards_and_data_source_are_provisioned(grafana):
    uids = {d["uid"] for d in api(grafana, "/api/search?type=dash-db")}
    assert {"overview", "vps", "projects", "analytics", "errors", "platform"} <= uids
    sources = api(grafana, "/api/datasources")
    assert sorted((s["uid"], s["type"]) for s in sources) == [
        ("ga", "blackcowmoo-googleanalytics-datasource"),
        ("sentry", "grafana-sentry-datasource"),
        ("statsdb", "grafana-postgresql-datasource"),
        ("vm", "prometheus"),
    ]


def test_settings(grafana):
    frontend = api(grafana, "/api/frontend/settings")
    assert frontend["disableLoginForm"] is True
    assert frontend["minRefreshInterval"] == "5s"
    assert frontend["oauth"]["generic_oauth"]["name"] == "id.voronin.app"


def test_anonymous_gets_nothing(grafana):
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(f"{grafana}/api/search", timeout=5)
    assert error.value.code == 401


def test_alerting_is_provisioned(grafana):
    rules = api(grafana, "/api/v1/provisioning/alert-rules")
    assert {"site-down", "disk", "backup-stale", "sentry-errors"} <= {r["uid"] for r in rules}
    points = api(grafana, "/api/v1/provisioning/contact-points")
    assert {p["name"] for p in points} >= {"telegram", "telegram-once"}
    policy = api(grafana, "/api/v1/provisioning/policies")
    assert policy["receiver"] == "telegram" and policy["repeat_interval"] == "4h"
