#!/usr/bin/env python3
"""Write deploy/secrets/umami.env: what Umami (and stats-janitor) connect with.

Umami migrates its own schema on every start (Prisma), so it connects as the database owner
`stats`: the owner URL comes from deploy/secrets/migrate.env (vps-infra's
new_project_secrets.py), with Umami's schema and pool size added. APP_SECRET is generated
once and kept on reruns. Rerun after vps-infra rotates the owner password:

    python scripts/umami_env.py
"""

from __future__ import annotations

import secrets
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MIGRATE = ROOT / "deploy" / "secrets" / "migrate.env"
UMAMI = ROOT / "deploy" / "secrets" / "umami.env"
# Prisma's pool. The owner role has CONNECTION LIMIT 5 (vps-infra) and stats-janitor needs one.
POOL = 4


def env(path: Path) -> dict[str, str]:
    pairs = (line.split("=", 1) for line in path.read_text(encoding="utf-8").splitlines() if "=" in line)
    return {key.strip(): value.strip() for key, value in pairs if not key.lstrip().startswith("#")}


def main() -> None:
    owner = env(MIGRATE)["STATS_DATABASE_URL"]
    if "?" in owner:
        raise SystemExit("migrate.env's URL already has parameters; update umami_env.py")
    app_secret = env(UMAMI).get("APP_SECRET") if UMAMI.exists() else None
    UMAMI.write_text(
        "# Umami and stats-janitor (scripts/umami_env.py; don't edit by hand). The owner role:\n"
        "# Umami migrates its schema `umami` on start.\n"
        f"DATABASE_URL={owner}?schema=umami&connection_limit={POOL}\n"
        f"APP_SECRET={app_secret or secrets.token_urlsafe(32)}\n",
        encoding="utf-8",
        newline="\n",
    )
    print(UMAMI.relative_to(ROOT))


if __name__ == "__main__":
    main()
