# План stats.voronin.app

Погоджено власником 2026-11-30. Закрита панель власника voronin.app: аналітика сайтів, помилки сервісів, ресурси VPS у реальному часі (крок 5 с) і споживання кожного проєкту, в одному місці за входом через id.voronin.app.

## Сервер (виміряно 2026-11-30, лише читання)

| | Факт |
| --- | --- |
| CPU | 2 vCPU, Xeon E5-2683 v4 (KVM); в середньому за добу ~14 % |
| RAM | 2468 MB; зайнято 1030 (контейнери ~560, ОС і Docker ~470); доступно ~1440 |
| Swap | 3.3 GB, зайнято 22 MB |
| Диск | 29 GB, вільно 19 GB |
| Ліміти `mem_limit` | 1984 MB з 4.1 GB (правило платформи: RAM + половина swap) |
| Edge Caddy 2.11 | без метрик і журналу запитів (додає vps-infra) |
| Бекапи Postgres | вимкнені власником до завершення всіх проєктів |

## Стек і пам'ять (MB: реально / ліміт)

| Контейнер | Для чого | MB |
| --- | --- | --- |
| `stats-grafana` (наш образ) | панель, вхід через ZITADEL, сповіщення в Telegram | 200 / 320 |
| `stats-vm` VictoriaMetrics | метрики з кроком 5 с, 30 днів | 90 / 256 |
| `stats-cadvisor` | кожен контейнер: CPU, пам'ять, мережа, IO | 80 / 160 |
| `stats-node` node_exporter | VPS; textfile від janitor і бекапів | 15 / 48 |
| `stats-pgexp` postgres_exporter | бази, з'єднання, стан Postgres | 20 / 48 |
| `stats-blackbox` | чи живий кожен домен, TLS | 15 / 32 |
| `stats-janitor` (наш образ) | `du /opt/<slug>`, healthcheck, перезапуски | 5 / 32 |
| **Етап 2 разом** | | **~310 / 896** (виміряно 2026-11-30: реально ~310 MB) |
| `stats-umami` (етап 3) | аналітика без cookies, рік | 180 / 320 |
| `stats-glitchtip` (етап 4) | помилки, Sentry SDK, 90 днів | 250 / 384 |
| `stats-gate` oauth2-proxy (етапи 3–4) | вхід через id перед UI Umami й GlitchTip | 20 / 48 |
| **Повний стек** | | **~760 / 1648** |
| логи, якщо вистачить (VictoriaLogs + Fluent Bit) | пошук по логах, 14 днів | +70 / +192 |

Ліміти платформи після повного стеку: 1984 + 1648 ≈ 3.6 GB з 4.1. Реально лишиться ~600 MB, а після lol і homebrew ~300 MB: логи вмикаємо, лише якщо після етапу 4 доступно понад 700 MB. Наступний крок для сервера — більший тариф.

CPU: моніторинг ~5 % сервера (найбільше cAdvisor із кроком 5 с). Диск: метрики 2–3 GB, Umami й GlitchTip до 1 GB.

## Адреси й вхід

- `stats.voronin.app` → Grafana, вхід лише через id.voronin.app (Generic OAuth, роль `admin` проєкту ZITADEL; без ролі — відмова). Форма входу вимкнена.
- Публічні лише точки збору (етапи 3–4): `/script.js`, `/api/send` (Umami), `/api/<id>/envelope/`, `/api/<id>/store/` (GlitchTip).
- UI Umami й GlitchTip не працюють з підшляху: `analytics.stats.voronin.app`, `errors.stats.voronin.app` за oauth2-proxy з тим самим входом.
- Усюди `X-Robots-Tag: noindex, nofollow`, `robots.txt` з `Disallow: /`.
- Порти назовні не публікуються. node_exporter у host network слухає лише шлюз мережі `stats` (172.30.0.1:9100), ufw пускає туди тільки міст `br-stats`.

## Зберігання

| Дані | Скільки | Як видаляється |
| --- | --- | --- |
| метрики (крок 5 с) | 30 днів | `-retentionPeriod=30d` |
| аналітика | рік | щоденний `DELETE` старших за 365 днів (Umami сам не видаляє) |
| помилки | 90 днів | `GLITCHTIP_MAX_EVENT_LIFE_DAYS=90` |
| логи | 14 днів | `-retentionPeriod=14d` |

Grafana тримає SQLite на своєму томі (користувачі, сесії, стан сповіщень): дашборди, джерела даних і правила сповіщень — у коді, тож бекап не потрібен. Бази Umami й GlitchTip — схеми в базі `stats` спільного Postgres, тобто входять у його бекапи.

## Етапи

1. ✅ Розвідка й план.
2. Метрики й «реальний час»: репозиторій, VPS 5 с, проєкти, Caddy, Postgres; дашборди «Огляд», «VPS», «Проєкти».
3. Аналітика: Umami, «сайти» для voronin.app, dnd, homebrew, lol (лише головна); дашборд «Аналітика».
4. Помилки: GlitchTip, DSN для кожного сервісу.
5. Сповіщення в Telegram (групування, тиша, повтор не частіше раз на 4 год) і дашборд «Бекапи й платформа».
6. Документація: як додати проєкт, як відновити; логи, якщо вистачить пам'яті.

## Хто що робить

| Хто | Що |
| --- | --- |
| vps-infra owner | `projects/stats.toml`, DNS, база `stats` і ролі, `GRANT pg_monitor TO stats_app`, ліміт з'єднань `stats` ~20, метрики edge Caddy, правило ufw для `br-stats`, бекапи з textfile |
| id.voronin.app owner | проєкт і роль `admin`, OIDC-клієнти Grafana й oauth2-proxy, `/metrics` з лічильниками входів |
| voronin.app.brand owner | правки `analytics.md` (Umami — схема в базі `stats`) |
| власники dnd, homebrew, lol | скрипт аналітики і Sentry SDK у своїх сервісах за інструкцією звідси |
