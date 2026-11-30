#!/usr/bin/env python3
"""Write the env files of the apps that connect as the database owner `stats`.

Umami and GlitchTip migrate their own schemas on every start, so they connect as the owner:
its URL comes from deploy/secrets/migrate.env (vps-infra's new_project_secrets.py).

    deploy/secrets/umami.env      DATABASE_URL (schema umami, Prisma pool), APP_SECRET
    deploy/secrets/glitchtip.env  DATABASE_URL (its schema comes from the role's search_path,
                                  set by stats-migrate: GlitchTip's driver ignores URL options)

Generated secrets (APP_SECRET) are kept on reruns. Rerun after vps-infra rotates the owner
password, commit, deploy:

    python scripts/owner_envs.py
"""

from __future__ import annotations

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SECRETS = ROOT / "deploy" / "secrets"
MIGRATE = SECRETS / "migrate.env"
# Connection pools. The owner role's CONNECTION LIMIT (vps-infra) covers both, stats-janitor's
# one connection and the deploy's migrate step: docs/plan.md.
UMAMI_POOL = 4


def env(path: Path) -> dict[str, str]:
    if not path.exists():
        return {}
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs if not key.lstrip().startswith("#")}


def write(name: str, header: str, values: dict[str, str]) -> None:
    path = SECRETS / name
    body = "".join(f"{key}={value}\n" for key, value in values.items())
    path.write_text(f"# {header} (scripts/owner_envs.py; don't edit by hand).\n{body}", encoding="utf-8", newline="\n")
    print(path.relative_to(ROOT))


def main() -> None:
    owner = env(MIGRATE)["STATS_DATABASE_URL"]
    if "?" in owner:
        raise SystemExit("migrate.env's URL already has parameters; update owner_envs.py")
    umami = env(SECRETS / "umami.env")
    write(
        "umami.env",
        "Umami and stats-janitor, as the owner role: Umami migrates its schema `umami` on start",
        {
            "DATABASE_URL": f"{owner}?schema=umami&connection_limit={UMAMI_POOL}",
            "APP_SECRET": umami.get("APP_SECRET") or secrets.token_urlsafe(32),
        },
    )
    write(
        "glitchtip.env",
        "GlitchTip, as the owner role: it migrates its schema `glitchtip` on start",
        {"DATABASE_URL": owner},
    )


if __name__ == "__main__":
    main()
