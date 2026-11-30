# stats.voronin.app

Закрита панель власника voronin.app: ресурси VPS у реальному часі (крок 5 с), споживання кожного проєкту, а далі — аналітика сайтів, помилки сервісів і сповіщення в Telegram. Вхід лише через id.voronin.app з роллю адміністратора.

План з цифрами, бюджет пам'яті й етапи: **[docs/plan.md](docs/plan.md)**. Як підключити аналітику (GA4) в сервісі: **[docs/analytics.md](docs/analytics.md)**; помилки (Sentry): **[docs/errors.md](docs/errors.md)**; сповіщення в Telegram: **[docs/alerts.md](docs/alerts.md)**.

**Стан (2026-11-30):** працюють метрики («Огляд», «VPS», «Проєкти»). Аналітика й помилки за рішенням власника перейшли на SaaS: Google Analytics 4 («Аналітика», лише після згоди в банері бренду) і Sentry EU («Помилки»), обидва в Grafana через плагіни. Umami й GlitchTip ще працюють, доки сервіси переходять. Сповіщення йдуть у Telegram (бот @voronin_stats_bot), а стан бекапів, TLS, Postgres і самого моніторингу — на дашборді «Бекапи й платформа».

## Що де

```
Dockerfile               stats:local — Grafana + наші дашборди, джерела даних, налаштування; stats-janitor
grafana/dashboards.py    дашборди як код (збираються в образі; UI їх не змінює)
grafana/alerting.py      сповіщення як код: правила, Telegram, тиша вночі, повтор раз на 4 год
grafana/grafana.ini      вхід через id.voronin.app, без форми входу, без публічних дашбордів
grafana/provisioning/    джерело даних VictoriaMetrics (uid vm), постачальник дашбордів
janitor/stats-janitor.sh /opt/<slug>, healthcheck і перезапуски → textfile; налаштування Umami; видалення аналітики, старшої за рік
scripts/owner_envs.py    deploy/secrets/umami.env і glitchtip.env з migrate.env (власник stats) — після ротації пароля
glitchtip/               start.sh (права, init, адмін, bootstrap) і bootstrap.py (організація, проєкти, ключі, scrubbing)
janitor/stats-migrate.sh крок migrate деплою: схема glitchtip і search_path власника
deploy/compose.yml       увесь стек; кожен контейнер з mem_limit і ротацією логів
deploy/scrape.yml        що скрейпить VictoriaMetrics і як мітить slug
deploy/blackbox.yml      перевірка сервісів ззовні
deploy/site.caddy        сайт у edge Caddy: noindex, robots.txt, Grafana
deploy/project.toml      що потрібно спільному деплою vps-infra
deploy/secrets/          git-crypt: ключ деплою, server.toml, prod.env, database.env
tests/                   правила деплою, дашборди, сповіщення; -m integration — образ Grafana
```

## Як працює `slug`

Метрики кожного контейнера отримують мітку `slug`: частину назви до першого `-` (`dndsheet-app` → `dndsheet`, `id-zitadel` → `id`, `edge-caddy` → `edge`, `pg`, `kv`). Запити edge Caddy — за доменом (`<slug>.voronin.app`, `dnd.voronin.app` → `dndsheet`). Тому новий проєкт з'являється в «Проєктах» сам, щойно запуститься. У перевірку ззовні його додають рядком у `deploy/scrape.yml` (job `blackbox`).

## Вхід

- Без сесії: будь-яка адреса → `/login` → одразу id.voronin.app (Grafana лише перенаправляє, свого екрана не показує).
- Обліковий запис без ролі `admin`: Grafana повертає на `/login` з cookie `login_error`, і edge Caddy віддає замість її сторінки брендовану 403 ([grafana/brand/denied.html](grafana/brand/denied.html), з `pages/voronin/403.html` бренду: `python grafana/brand/make_denied.py ../voronin.app.brand`). «Увійти іншим обліковим записом» → `/logout` → id.voronin.app завершує сесію → `/login` → форма входу.
- `/healthz` (для деплою й перевірок) відповідає `ok` без назви й версії; `/api/health` Grafana назовні закритий.

## Команди

```bash
uv sync
uv run pytest                               # правила деплою, дашборди
docker build --target runtime -t stats:local . && uv run pytest -m integration
python grafana/dashboards.py out            # JSON дашбордів у out/, щоб подивитися
```

## Перший деплой

1. GitHub: Actions secret `GIT_CRYPT_KEY` = вміст `deploy/secrets/local/GIT_CRYPT_KEY.txt` (base64 `git-crypt export-key`; файл не в git). Вписує власник.
2. vps-infra: `projects/stats.toml`, `terraform apply`, platform deploy (база, ролі, ключ), метрики Caddy, правило ufw (docs/plan.md, «Хто що робить»).
3. id: OIDC-клієнт Grafana → `STATS_OIDC_CLIENT_ID`/`STATS_OIDC_CLIENT_SECRET` у `deploy/secrets/prod.env`.
4. Змінна репозиторію `DEPLOY_ENABLED` = `true`; далі кожен merge у main після зеленого CI деплоїться сам. Кнопка Rollback — у Actions.

## Захист

Як в інших репозиторіях voronin.app: `.github/rulesets/main.json` (лише PR, зелені `checks` і `integration`, squash) і `main-merge.json` (зливає лише власник). Імпорт: Settings → Rules → Rulesets → New ruleset → Import a ruleset.
