# Помилки: як підключити сервіс

**Рішення власника (2026-11-30):** помилки сервісів — у **Sentry** (SaaS, регіон **EU**, організація `voronin-app`). GlitchTip, що працював до цього, знято зі стеку того ж дня: старі DSN на `stats.voronin.app/errors/` більше не приймаються. Дивитися — у Grafana, дашборд «Помилки» (назва помилки веде в Sentry: стек, події, браузер, реліз), або в самому Sentry.

## Проєкти й DSN

Кожна частина сервісу — свій проєкт. DSN — ключ лише для надсилання (фронтенд і так вбудовує його в JS), не секрет, але тримайте його в конфігурації чи env, а не в коді.

| Проєкт | Для чого | DSN |
| --- | --- | --- |
| `dnd-api` | бекенд dnd-sheet (FastAPI) | `https://1ba1cb09c4ce4f39422186e6d00a2c9b@o4512520735293440.ingest.de.sentry.io/4512520746827856` |
| `dnd-web` | фронтенд dnd (React) | `https://12339d32ce7a0df68994e31d0cf7956a@o4512520735293440.ingest.de.sentry.io/4512520747352144` |
| `homebrew-api` | бекенд homebrew | `https://bf7dc75dac5392d477c28a1ad0d8dfa0@o4512520735293440.ingest.de.sentry.io/4512520747417680` |
| `homebrew-web` | фронтенд homebrew | `https://e41dd4fd9c11c0110ca16f46587e65ba@o4512520735293440.ingest.de.sentry.io/4512520747483216` |
| `lol` | lol.voronin.app | `https://b9bf67a53dc05d4c3d476e18c7f3f058@o4512520735293440.ingest.de.sentry.io/4512520747614288` |
| `id-bridge` | id.voronin.app (id-bridge) | `https://3edf822b9dad84f70a655cf0f81dfbf5@o4512520735293440.ingest.de.sentry.io/4512520747679824` |
| `home` | home.voronin.app («Дім») | `https://8432b6f021e1355a53070ea3dd0340e8@o4512520735293440.ingest.de.sentry.io/4512520747745360` |

Новий проєкт — у Sentry (Settings → Projects → Create, команда `voronin-app`) і рядок тут.

## Python (FastAPI, Django, скрипти)

```python
import sentry_sdk

sentry_sdk.init(
    dsn=os.environ["DND_SENTRY_DSN"],  # з deploy/secrets, не з коду
    release=os.environ.get("DND_RELEASE"),  # git sha: групує помилки за релізами
    environment="production",
    traces_sample_rate=0,  # лише помилки, без performance
)
```

FastAPI, Starlette, логування — інтеграції вмикаються самі. `send_default_pii` не вмикати.

## JavaScript (React, Vite)

```js
import * as Sentry from "@sentry/react";

Sentry.init({
  dsn: import.meta.env.VITE_SENTRY_DSN,
  release: import.meta.env.VITE_RELEASE,
  environment: "production",
  tracesSampleRate: 0,
  // @sentry/react 10: sendDefaultPii: false; 11+: dataCollection з усім вимкненим.
  // Без Replay: запис сесій бачить текст на сторінці.
});
```

CSP сервісу: `connect-src https://o4512520735293440.ingest.de.sentry.io`.

Лише прод: локально й на preview DSN не задавайте (SDK без DSN нічого не шле).

## Що не надсилати і що вирізається

У самому коді не кладіть у `set_user`, `set_context`, `set_extra`, теги й тексти помилок: email, імена, `sub` з id.voronin.app, Telegram id, імена персонажів, назви файлів, тексти людей. Ідентифікатор запису (`sheet_id=42`) — можна.

Навіть якщо щось просочиться, Sentry вирізає до збереження (налаштування організації, Security & Privacy):

- IP-адреси не зберігаються;
- Data Scrubber з типовими правилами (`password`, `secret`, `token`, `auth`, cookies, …);
- додаткові поля: `email`, `e_mail`, `username`, `user_name`, `full_name`, `display_name`, `first_name`, `last_name`, `phone`, `telegram_id`, `tg_id`, `chat_id`, `sub`, `user_id`, `ip_address`, `character_name`, `player_name`, `riot_id`, `game_name`, `summoner_name`;
- правило PII: email і IP замінюються на `[Filtered]` будь-де, зокрема в тексті винятку;
- Enhanced Privacy: дані подій не потрапляють у листи-сповіщення;
- фронтенди (`*-web`): відкидаються помилки з localhost, розширень браузера й ботів.

## Ліміт безкоштовного тарифу

Developer: 5 тис. помилок на місяць на всю організацію, один користувач. Понад ліміт нові події відкидаються до кінця місяця (видно на «Помилки» → «Відкинуто»), грошей не списують. Шумну помилку краще виправити або проігнорувати в Sentry, ніж дати їй з'їсти ліміт.

## Як перевірити

```python
sentry_sdk.capture_message("stats test", level="info")
```

За кілька секунд — у Grafana «Помилки» й «Нові помилки за 24 год» на «Огляді». Потім позначте її в Sentry як вирішену.
