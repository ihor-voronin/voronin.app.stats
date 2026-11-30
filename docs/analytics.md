# Аналітика: як підключити сервіс

Umami на stats.voronin.app рахує перегляди й події без cookies, без IP і без персональних даних. Правила (що можна міряти, які події в якого сервісу) — у [voronin.app.brand docs/guide/analytics.md](https://github.com/ihor-voronin/voronin.app.brand/blob/main/docs/guide/analytics.md). Тут — лише як під'єднатися. Дивитися дані — у Grafana, дашборд «Аналітика».

## Сайти

| Сервіс | `data-website-id` | Що підключати |
| --- | --- | --- |
| voronin.app | `21c77133-09c3-41dd-9496-38161c3b5c16` | перегляди, `project-open` |
| dnd.voronin.app | `0daa3a42-deef-4b01-ab3c-39855abe2c78` | перегляди (довідник і SPA), події майстра, PDF, поширення, пошук |
| homebrew.voronin.app | `b9191e6d-0305-4532-a5d7-817fa5d4a000` | перегляди, `entry-create`, `entry-publish`, `library-add` |
| lol.voronin.app | `0f8493d5-eead-43d3-bd2b-dfa3ff516c61` | лише головна |
| id.voronin.app, media | — | без скрипта: лише серверні лічильники (`/metrics`) |

Ідентифікатори не секретні (вони стоять у HTML кожної сторінки). Їх створює stats-janitor; новий сервіс — рядок у `STATS_UMAMI_SITES` у `deploy/compose.yml` і в цій таблиці.

## Скрипт

На сторінках, де аналітика дозволена (не на вході, акаунті й приватних сторінках):

```html
<script defer src="https://stats.voronin.app/script.js"
        data-website-id="<id з таблиці>"
        data-domains="dnd.voronin.app"
        data-do-not-track="true"
        data-exclude-search="true"></script>
```

- `data-domains` — лише прод: локально й на preview скрипт нічого не шле.
- `data-do-not-track="true"` — поважаємо Do Not Track.
- `data-exclude-search="true"` — query-рядок не відправляється (у ньому бувають ідентифікатори й тексти пошуку).
- Якщо в адресах сторінок є ідентифікатори людей чи записів (`/c/8f3a…`, `/share/…`), не покладайтеся на автоматичний перегляд: `data-auto-track="false"` і `umami.track(props => ({ ...props, url: "/c/:id" }))` з шаблоном шляху.
- **Не підключати** `recorder.js` (запис сесій і heatmap): він бачить текст на сторінці, а це заборонено правилами.

CSP сервісу: `script-src https://stats.voronin.app` і `connect-src https://stats.voronin.app`.

## Події

```js
umami.track("wizard-step", { step: "class" });
umami.track("pdf-export");
```

Або без JavaScript: `<button data-umami-event="pdf-export">`.

- Назва — `kebab-case`, англійською, з таблиці в analytics.md (нова подія — рядок у тій таблиці в тому самому PR).
- Властивості — короткі ключі з переліку значень. Ніколи: email, імена, `sub`, Telegram id, імена персонажів, назви файлів, тексти, тексти пошуку.

## SPA

Umami сам ловить `pushState`, тож перегляди SPA рахуються без коду. Якщо маршрут містить ідентифікатор — див. вище про шаблон шляху.

## Як перевірити

1. Відкрити сервіс у звичайному вікні (не з увімкненим Do Not Track).
2. У Grafana «Аналітика» → «Зараз на сайті» стає 1, у «Останні події» — ваш перегляд.
3. Подія — у таблиці «Події» і «Властивості подій».

## Як це влаштовано

- `stats-umami` (Umami 3.5) пише в схему `umami` бази `stats` спільного Postgres, як власник `stats` (міграції — на старті). Ззовні доступні лише `/script.js` і `/api/send`; UI й решта API Umami — лише всередині сервера.
- `stats-janitor` на старті й щогодини: пароль адміна з секретів замість початкового, сайти з `STATS_UMAMI_SITES`, `SELECT` для `stats_app` лише на таблиці подій (не на користувачів, ключі, 2FA). Щодоби видаляє дані, старші за рік.
- Grafana читає ці таблиці як `stats_app` (джерело `umami`).
