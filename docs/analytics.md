# Аналітика: як підключити сервіс

**Рішення власника (2026-11-30):** аналітика сайтів — **Google Analytics 4**, лише після згоди людини (банер бренду). Umami, що працював до цього, знято зі стеку того ж дня. Правила (що можна міряти, події кожного сервісу, приватність) — у [voronin.app.brand docs/guide/analytics.md](https://github.com/ihor-voronin/voronin.app.brand/blob/main/docs/guide/analytics.md); тут — лише як під'єднатися.

## Потоки

Один property GA4 «voronin.app», окремий web stream на сервіс. Ідентифікатори не секретні (вони в HTML кожної сторінки).

| Сервіс | Measurement ID | Що надсилати |
| --- | --- | --- |
| voronin.app | `G-LSRFLNR8EX` | перегляди, `project_open` {slug} |
| dnd.voronin.app | `G-R4FJXTZ27P` | перегляди (довідник і SPA, шаблони шляхів), `wizard_step` {step}, `character_create`, `pdf_export`, `share_create`, `kb_search` (без тексту) |
| homebrew.voronin.app | `G-GPPV5V3XB1` | перегляди (шаблони шляхів), `entry_create` {kind}, `entry_publish` {kind}, `library_add` |
| lol.voronin.app | `G-4ZB8NMPYG0` | перегляди всіх сторінок (з 2026-12-01 сторінки публічні й індексуються): `/`, `/pairs`, `/pair/<a>-<b>`, `/player/<slug>` (лише ники), `/fame`, `/match/:id` (шаблон); подій немає |
| id.voronin.app, «Дім», media | — | без клієнтської аналітики; id має серверні лічильники (`/metrics`, «Огляд») |

## Підключення: лише через банер згоди

```html
<script defer src="/static/consent.js"
        data-ga="G-…"
        data-privacy="https://id.voronin.app/privacy"></script>
```

`consent.js` — компонент бренду (`voronin.app.brand` v0.9.0+, `components/consent.js`, документація `docs/components/Consent.md`; для lol `data-voice="ty"`).

- До згоди **gtag.js не вантажиться зовсім**: Google не отримує нічого, навіть IP.
- Після «Дозволити аналітику» `consent.js` сам вантажить GA4 (`ad_*` denied, `allow_google_signals: false`, `allow_ad_personalization_signals: false`). «Лише необхідні» видаляє `_ga`/`_ga_*`.
- Відповідь — cookie `vo_consent` на `.voronin.app` на рік: одна на всі сайти. «Налаштування cookies» у футері (`[data-consent-open]`) відкриває банер знову.

## Перегляди й події

- **Enhanced measurement** (рішення власника — бачити, де люди застрягають): прокручування, кліки зовнішніх посилань, форми, завантаження файлів — так; **пошук на сайті, відео й «Page changes based on browser history events» — ні**. Тож SPA **надсилає перегляди сама**, з шаблоном шляху замість ідентифікаторів: `/character/:id`, `/e/[id]`, `/s/:token` → без токена.
- **Google tag кожного потоку** (контейнер Менеджера тегів, бренд налаштував 2026-11-30): «Ігнорувати повторювані команди конфігурації на сторінці» **знято**, `send_page_view` = `false`. Інакше тег бере налаштування лише з адмінки й шле справжню адресу, заголовок і referrer, а page_view рахується двічі. **Не повертати.**
- Query-рядок не надсилати (у ньому бувають тексти пошуку й ідентифікатори).
- Пошук сервіс шле сам: `search` з `search_term` (до 100 знаків, без email і телефонів), як у гайді бренду. Дашборд «Аналітика» показує його в «Пошук: що шукають».
- Події — `snake_case` з таблиці бренду; нова подія — рядок у тій таблиці в тому самому PR.
- Ніколи: email, імена, `sub`, Telegram id, імена персонажів, назви записів і файлів, тексти людей. Текст пошуку — лише в `search_term`, з обмеженнями вище.
- Події надсилайте лише після згоди (API `VoConsent`, подія `vo:consent`); до згоди вони просто не йдуть.

## Налаштування property (робить власник)

Google signals вимкнено; детальна геолокація й дані пристроїв вимкнені; зберігання подій 14 місяців (найближче до року з брифу); обмін даними з Google вимкнено.

## Як дивитися

Grafana, дашборд «Аналітика» (через Google Analytics Data API, сервісний акаунт лише з правом Viewer) і сам GA. Цифри нижчі, ніж були в Umami: рахуються лише ті, хто погодився.
