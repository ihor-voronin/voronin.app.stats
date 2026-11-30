# Помилки: як підключити сервіс

GlitchTip на stats.voronin.app збирає винятки бекендів і фронтендів через стандартний **Sentry SDK**, групує їх у помилки (частота, перша й остання поява, реліз) і зберігає 90 днів. Персональні дані вирізаються **до збереження** (див. нижче). Дивитися — у Grafana: дашборд «Помилки», з нього «Помилка» зі стеком; повний вигляд GlitchTip — https://stats.voronin.app/errors/.

## Проєкти й DSN

Кожна частина сервісу — свій проєкт. DSN — ключ лише для надсилання (фронтенд і так вбудовує його в JS), не секрет, але кладіть його в конфіг/env, а не в код.

| Проєкт | Для чого | DSN |
| --- | --- | --- |
| `dnd-api` | бекенд dnd-sheet (FastAPI) | `{dnd-api}` |
| `dnd-web` | фронтенд dnd (React) | `{dnd-web}` |
| `homebrew-api` | бекенд homebrew | `{homebrew-api}` |
| `homebrew-web` | фронтенд homebrew | `{homebrew-web}` |
| `lol` | lol.voronin.app | `{lol}` |
| `id-bridge` | id.voronin.app (id-bridge) | `{id-bridge}` |
| `home` | home.voronin.app («Дім») | `{home}` |

Новий проєкт — назва в `STATS_GLITCHTIP_PROJECTS` (`deploy/compose.yml`) і рядок тут; DSN з'явиться на сервері в `/opt/stats/textfile/glitchtip.prom` (метрика `stats_glitchtip_project`).

## Python (FastAPI, Django, скрипти)

```python
import sentry_sdk

sentry_sdk.init(
    dsn=os.environ["DND_SENTRY_DSN"],          # з deploy/secrets, не з коду
    release=os.environ.get("DND_RELEASE"),      # git sha або версія: групує помилки за релізами
    environment="production",
    traces_sample_rate=0,                       # лише помилки, без performance
)
```

FastAPI, Starlette, логування — інтеграції вмикаються самі. Помилки 4xx (`HTTPException`) не надсилаються; 5xx — так.

## JavaScript (React, Vite)

```js
import * as Sentry from "@sentry/react";

Sentry.init({
  dsn: import.meta.env.VITE_SENTRY_DSN,
  release: import.meta.env.VITE_RELEASE,
  environment: "production",
  sendDefaultPii: false,
  tracesSampleRate: 0,
  // Без Replay: запис сесій бачить текст на сторінці.
});
```

CSP сервісу: `connect-src https://stats.voronin.app`.

Лише прод: локально й на preview DSN не задавайте (SDK без DSN нічого не шле).

## Що не надсилати і що вирізається

У самому коді не кладіть у `set_user`, `set_context`, `set_extra`, теги й тексти помилок: email, імена, `sub` з id.voronin.app, Telegram id, імена персонажів, назви файлів, тексти людей. Ідентифікатор запису (`sheet_id=42`) — можна.

Навіть якщо щось просочиться, GlitchTip вирізає до збереження (`glitchtip/bootstrap.py`, для кожного проєкту):

- IP-адреси;
- email-адреси будь-де, зокрема в тексті винятку й повідомленнях;
- значення за ключами `password`, `token`, `secret`, `auth`, `session`, `cookie`, `api_key`, … (типові) і наші: `email`, `username`, `full_name`, `display_name`, `first_name`, `last_name`, `phone`, `telegram_id`, `tg_id`, `chat_id`, `sub`, `user_id`, `ip_address`, `character_name`, `player_name`, `riot_id`, `game_name`, `summoner_name` — у змінних кадрів стеку, `extra`, `contexts`, `request`, breadcrumbs;
- номери карток і приватні ключі.

Перевірено: `RuntimeError(f"... {user_email}")` з `olena@example.com` зберігається як `... ([Filtered])`, `telegram_id` і `character_name` у контексті — як `[Filtered]`.

## Як перевірити

```python
sentry_sdk.capture_message("stats test", level="warning")
```

За кілька секунд — у Grafana «Помилки» (і «Нові помилки за 24 год» на «Огляді»).

## Як це влаштовано

- `stats-glitchtip` (GlitchTip 7.0, один процес: веб і черга задач) у схемі `glitchtip` бази `stats`, як власник `stats` (мігрує сам). Його драйвер не бере схему з URL, тому крок деплою `stats-migrate` ставить власнику `search_path = glitchtip` у цій базі.
- Caddy: прийом (`/errors/api/<id>/envelope/`, `/store/`) публічний; решта `/errors/` — лише з сесією Grafana (а Grafana пускає тільки адмінів id.voronin.app), далі — вхід GlitchTip (`admin@stats.voronin.app`, пароль у `deploy/secrets/prod.env`, `STATS_GLITCHTIP_ADMIN_PASSWORD`).
- `stats-janitor`: `SELECT` для `stats_app` лише на таблиці помилок, проєктів і релізів (не на користувачів і ключі); DSN у textfile.
- Дані старші за 90 днів GlitchTip видаляє сам (`GLITCHTIP_RETENTION_DAYS`).
