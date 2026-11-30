# Сповіщення

Grafana на stats.voronin.app сама перевіряє правила й пише в Telegram власнику через бота [@voronin_stats_bot](https://t.me/voronin_stats_bot). Правила, контакт, шаблон і розклад тиші — у коді, [`grafana/alerting.py`](../grafana/alerting.py). Образ провіжинить їх лише для читання, тож змінюються вони в PR, а не в інтерфейсі. Що горить просто зараз, видно на дашборді «Бекапи й платформа».

## Як приходять

- Одне повідомлення на правило й slug: усі сайти, що впали разом, приходять одним листом. Перше — через 30 с, нові в тій самій групі — не частіше ніж раз на 5 хв.
- Поки проблема триває, нагадування — раз на 4 год. Коли минає, приходить «✅ минуло».
- 🔴 critical дзвонить завжди. 🟠 warning з 23:00 до 08:00 за Києвом мовчить. Якщо проблема ще є, вранці повідомлення прийде.
- Біля кожного повідомлення є посилання на потрібну панель.
- Якщо джерело даних не відповідає (VictoriaMetrics упала), приходить «немає даних або запит не вдався» з назвою правила. Мовчання й поломку моніторингу видно.

## Правила

| Правило | Коли | Рівень |
| --- | --- | --- |
| Сайт не відповідає | blackbox не отримує 2xx через публічну адресу 2 хв | critical |
| Помилки 5xx | 3 хв поспіль: за 2 хв ≥ 5 відповідей 5xx і понад 5 % запитів домену (короткий 502 під час деплою не дзвонить) | critical |
| Контейнер хворий | healthcheck «unhealthy» 2 хв | critical |
| Контейнер вбито через пам'ять | OOM-kill за останні 10 хв | critical |
| Контейнер перезапускається | Docker перезапускав його за 15 хв | warning |
| Пам'ять контейнера біля ліміту | > 90 % від `mem_limit` 5 хв | warning |
| Пам'ять VPS | зайнято > 92 % 5 хв | critical |
| Диск VPS | `/` зайнятий > 85 % 10 хв | critical |
| TLS-сертифікат спливає | < 14 днів (Caddy оновлює за 30) | warning |
| PostgreSQL недоступний | `pg_up = 0` 1 хв | critical |
| З'єднання PostgreSQL | > 80 % від `max_connections` 5 хв | warning |
| Довга транзакція | відкрита > 10 хв | warning |
| Бекап баз застарів | останній вдалий > 26 год тому | critical |
| Бекап баз не вдався | остання спроба новіша за останній успіх | critical |
| Копія поза сервером застаріла | остання в R2 > 26 год тому | warning |
| Перевірка відновлення застаріла | остання вдала > 8 днів тому | warning |
| Джерело метрик не відповідає | ціль у `deploy/scrape.yml` не віддає метрики 5 хв | warning |
| stats-janitor мовчить | стан контейнерів не оновлювався > 2 хв | warning |
| Помилки в Sentry | будь-яка подія помилки за 15 хв (усі проєкти) | warning, без «минуло» |

Правило Sentry рахує всі події, зокрема ignored-помилок, тож шумну помилку треба виправити або відкинути в Sentry (Inbound Filters). Інакше вона нагадуватиме раз на 4 год.

## Бекапи: що має писати vps-infra

Поки бекапи вимкнені власником, метрик немає: правила бекапів мовчать, а плитки показують «вимкнено». Коли `postgres/backup.sh` у vps-infra запрацює, він має атомарно (запис у тимчасовий файл, потім `mv`) писати `/opt/stats/textfile/backup.prom`. stats-node читає цю теку:

```
# HELP stats_backup_last_success_timestamp_seconds When the nightly pg_dump of every database last finished.
# TYPE stats_backup_last_success_timestamp_seconds gauge
stats_backup_last_success_timestamp_seconds 1796083200
# HELP stats_backup_last_failure_timestamp_seconds When backup.sh last exited with an error.
# TYPE stats_backup_last_failure_timestamp_seconds gauge
stats_backup_last_failure_timestamp_seconds 0
# HELP stats_backup_size_bytes Size of the newest dump per database.
# TYPE stats_backup_size_bytes gauge
stats_backup_size_bytes{database="dndsheet"} 1234567
# HELP stats_backup_offsite_last_success_timestamp_seconds When the dumps were last uploaded off the server (R2).
# TYPE stats_backup_offsite_last_success_timestamp_seconds gauge
stats_backup_offsite_last_success_timestamp_seconds 1796083260
# HELP stats_backup_restore_check_last_success_timestamp_seconds When `backup.sh check` last restored every newest dump.
# TYPE stats_backup_restore_check_last_success_timestamp_seconds gauge
stats_backup_restore_check_last_success_timestamp_seconds 1795996800
```

Записуйте лише ті рядки, що змінились, а решту беріть із попереднього файлу. Невдача ставить `last_failure` на поточний час і не чіпає `last_success`.

## Як змінити

- Нове правило: `rule(...)` у `platform_rules()` у `grafana/alerting.py`. Текст `summary` пишеться українською й без `$`. Мітки: `{{ .Labels.slug }}`, значення: `value()`. Тести `tests/test_alerting.py` перевіряють джерела, мітки й секрети.
- Тиша й повтори: `NIGHT` і `REPEAT` там само.
- Бот і чат: `STATS_TELEGRAM_BOT_TOKEN` і `STATS_TELEGRAM_CHAT_ID` у `deploy/secrets/prod.env` (git-crypt). Chat id вписує `grafana/entrypoint.sh` під час старту. Через змінну середовища Grafana зробила б із нього число й відкинула б.
- Новий токен бота: `/revoke` у @BotFather, нове значення в `prod.env`, деплой.
