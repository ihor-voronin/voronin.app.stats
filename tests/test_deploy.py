"""The deploy files keep the platform's rules (vps-infra docs/platform.md § 3, § 6): every
container has a mem_limit within this project's budget and rotated logs, images are pinned,
names follow `stats-<role>`, and nothing but Caddy's site reaches the outside."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
COMPOSE = yaml.safe_load((ROOT / "deploy" / "compose.yml").read_text(encoding="utf-8"))
SERVICES = COMPOSE["services"]

# docs/plan.md § Memory: the limits this stage asks of the platform, in MB.
BUDGET_MB = 1600


def mb(limit: str) -> int:
    number, unit = re.fullmatch(r"(\d+)([mg])", limit).groups()
    return int(number) * (1024 if unit == "g" else 1)


def test_every_service_has_a_limit_within_the_budget():
    limits = {name: mb(service["mem_limit"]) for name, service in SERVICES.items()}
    assert sum(limits.values()) <= BUDGET_MB, limits


def test_names_logs_restart():
    for name, service in SERVICES.items():
        assert name.startswith("stats-") and service["container_name"] == name
        assert service["logging"]["options"] == {"max-size": "10m", "max-file": "3"}
        assert service["restart"] == "unless-stopped"


def test_images_are_pinned():
    for name, service in SERVICES.items():
        image = service["image"]
        if image.startswith("${DEPLOY_IMAGE"):
            continue
        tag = image.rsplit(":", 1)[-1]
        assert ":" in image and tag not in {"latest", "main", "master"}, f"{name}: {image}"


def test_no_published_ports():
    for name, service in SERVICES.items():
        assert "ports" not in service, f"{name} publishes a port; only the edge Caddy may"


def test_node_exporter_listens_on_the_stats_gateway_only():
    gateway = COMPOSE["networks"]["stats"]["ipam"]["config"][0]["gateway"]
    node = SERVICES["stats-node"]
    assert f"--web.listen-address={gateway}:9100" in node["command"]


def test_project_file():
    project = tomllib.loads((ROOT / "deploy" / "project.toml").read_text(encoding="utf-8"))
    assert project["slug"] == "stats"
    assert project["container"] in SERVICES
    for source in project["files"].values():
        if not source.startswith("deploy/secrets/"):
            assert (ROOT / source).is_file(), source
    mounted = {v.split(":")[0].removeprefix("./") for s in SERVICES.values() for v in s.get("volumes", [])}
    for name in project["files"]:
        if name.endswith((".yml", ".yaml")):
            assert name in mounted, f"{name} is uploaded but no service mounts it"


def test_scrape_targets_are_our_containers():
    scrape = yaml.safe_load((ROOT / "deploy" / "scrape.yml").read_text(encoding="utf-8"))
    hosts = {
        target.split(":")[0]
        for job in scrape["scrape_configs"]
        if job["job_name"] != "blackbox"
        for group in job["static_configs"]
        for target in group["targets"]
    }
    # Our containers, plus the targets of other projects on the edge network (their own /metrics).
    known = set(SERVICES) | {"edge-caddy", "id-bridge", "localhost", "172.30.0.1"}
    assert hosts <= known, hosts - known


def test_site_is_closed_to_search_engines():
    site = (ROOT / "deploy" / "site.caddy").read_text(encoding="utf-8")
    assert 'X-Robots-Tag "noindex, nofollow"' in site
    assert "Disallow: /" in site


def test_site_uses_the_edge_status_pages():
    site = (ROOT / "deploy" / "site.caddy").read_text(encoding="utf-8")
    assert "import status stats" in site


def test_nobody_sees_grafana_before_signing_in():
    site = (ROOT / "deploy" / "site.caddy").read_text(encoding="utf-8")
    # A failed sign-in gets the brand's 403 page instead of Grafana's login page (no loop).
    assert "header_regexp login_error Cookie" in site
    assert "rewrite * /public/stats/denied.html" in site and "copy_response 403" in site
    # Health without Grafana's name and version; Grafana's own health endpoint closed.
    assert "handle /healthz" in site and "handle /api/health" in site
    project = tomllib.loads((ROOT / "deploy" / "project.toml").read_text(encoding="utf-8"))
    assert project["health_url"].endswith("/healthz")
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "grafana/brand/denied.html /usr/share/grafana/public/stats/denied.html" in dockerfile


def test_denied_page():
    page = (ROOT / "grafana" / "brand" / "denied.html").read_text(encoding="utf-8")
    assert 'href="/logout"' in page  # → id.voronin.app end_session → /login → another account
    assert 'name="robots" content="noindex' in page
    assert "Grafana" not in page
