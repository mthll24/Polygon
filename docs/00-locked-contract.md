# Замороженный контракт платформы DUMP

Дата фиксации: 2026-12-01. Пространство Loom: `col-dump-platform`.

Этот файл — граница для этапов реализации. Этап уточняет модули, последовательности и критерии приёмки внутри контракта и не меняет имена, коды и запреты ниже. Противоречие с контрактом выносится в раздел «Противоречия контракту», а не молча переписывается.

## 1. Продукт

Платформа принимает готовый образ Docker со всеми зависимостями, хранит его в приватном registry и запускает один контейнер на приложение. Пользователь входит через Active Directory, загружает образ, задаёт имя страницы и запускает контейнер. Адрес приложения: `https://<slug>.<APPS_DOMAIN>` при `TLS_MODE=on` и `http://<slug>.<APPS_DOMAIN>` при `TLS_MODE=off`.

Сборки из Dockerfile нет. Открытой регистрации нет.

## 2. Контракт образа

- Архитектура `linux/amd64`.
- Файл загрузки — результат `docker save`, tar или tar.gz.
- Процесс слушает `0.0.0.0` на порту карточки приложения.
- Логи пишутся в stdout и stderr.
- Постоянные файлы лежат только в `data_path`.
- Платформа не внедряет переменную `PORT` и не переписывает команду образа.

## 3. Роли

- Пользователь группы `AD_USERS_GROUP` работает со своими образами и приложениями и видит свою квоту.
- Администратор группы `AD_ADMINS_GROUP` управляет профилями квот, видит всех пользователей, все приложения и образы, журнал, принудительно останавливает и удаляет чужое приложение и чужой образ. Запускать чужое приложение администратор не может.
- Один человек может состоять в обеих группах.
- Аварийная локальная учётная запись администратора выключена, пока `BREAK_GLASS_ENABLED` не равен `true`. Она не ходит в AD.

Опубликованное приложение по своему адресу доступно без входа через AD.

## 4. Стек и процессы

- Кабинет и админка: React, TypeScript, Vite, один интерфейс.
- API: Python 3.12, FastAPI, Pydantic, Uvicorn.
- Воркер: отдельный процесс того же проекта. Сокет Docker смонтирован только в воркер.
- Данные: PostgreSQL, SQLAlchemy 2, Alembic. Время в базе — `timestamptz` UTC. Идентификаторы — UUID v4.
- AD: `ldap3` по LDAPS.
- Образы: registry `distribution`, публикация через `skopeo`.
- Запуск: Docker Engine.
- Прокси: nginx.
- Очередь: таблица `jobs` в PostgreSQL, захват `FOR UPDATE SKIP LOCKED`.

API не вызывает Docker и не перезагружает nginx. Он создаёт задачу.

## 5. Каталоги репозитория

```
docker-compose.yml
.env.example
nginx/nginx.conf
nginx/cabinet.conf.template
nginx/app.conf.template
nginx/stopped.html
backend/pyproject.toml
backend/app/
backend/migrations/
backend/tests/
frontend/
docs/platform-implementation-plan.md
```

Пакет API называется `app`. Команда воркера: `python -m app.worker`.

## 6. Конфигурация

Имена переменных окружения платформы фиксированы:

`DATABASE_URL`, `SESSION_SECRET`, `SESSION_TTL_SECONDS`, `AD_URL`, `AD_BASE_DN`, `AD_BIND_DN`, `AD_BIND_PASSWORD`, `AD_USERS_GROUP`, `AD_ADMINS_GROUP`, `AD_USER_FILTER`, `BREAK_GLASS_ENABLED`, `BREAK_GLASS_USERNAME`, `BREAK_GLASS_PASSWORD_HASH`, `REGISTRY_URL`, `REGISTRY_NAMESPACE`, `SKOPEO_BIN`, `DOCKER_HOST`, `PLATFORM_NETWORK`, `VOLUMES_ROOT`, `UPLOADS_ROOT`, `NGINX_APPS_DIR`, `NGINX_CONTAINER_NAME`, `APPS_DOMAIN`, `CABINET_DOMAIN`, `TLS_CERT_PATH`, `TLS_KEY_PATH`, `TLS_MODE`, `DEFAULT_DATA_PATH`, `TARGET_ARCH`, `QUOTA_ENFORCEMENT`, `WORKER_POLL_SECONDS`, `RESTART_MAX_FAILURES`, `RESTART_WINDOW_SECONDS`.

`TLS_MODE` принимает `on` или `off`. `QUOTA_ENFORCEMENT` принимает `xfs` или `stat`. `DEFAULT_DATA_PATH` по умолчанию `/data`. `TARGET_ARCH` по умолчанию `linux/amd64`.

## 7. Идентичность

Вход: `POST /api/session` с именем и паролем. Успех — `204` и cookie `platform_session`. Cookie: `HttpOnly`, `Secure` при `TLS_MODE=on`, `SameSite=Lax`. В cookie лежит только идентификатор сессии. Пароль AD в журнал не пишется и в базе не хранится.

После успешного bind служебная учётная запись читает группы. Нет членства в группе пользователей и в группе администраторов — `403` с кодом `forbidden`, сессия не создаётся. Ошибка соединения с AD — `503` с кодом `ad_unavailable`. Неверный пароль — `401` с кодом `unauthenticated`.

Сессия хранит `is_user` и `is_admin`, снятые в момент входа. Повторная проверка групп выполняется при следующем входе. `DELETE /api/session` отзывает сессию.

Изменяющие запросы требуют заголовок `X-Requested-With: platform`. Без него — `403` с кодом `forbidden`.

При первом успешном входе создаются строка пользователя с `ad_object_guid`, назначение профиля квоты по умолчанию и пустой каталог тома. Путь тома AD-пользователя: `VOLUMES_ROOT/<ad_object_guid>`. Путь аварийной учётной записи: `VOLUMES_ROOT/<user_id>`.

`GET /api/me` возвращает имя, отображаемое имя, флаги ролей и действующую квоту вместе с занятым объёмом.

## 8. Квоты

Профиль содержит целые числа: `max_apps`, `max_running_apps`, `cpu_millicores_per_app`, `memory_bytes_per_app`, `cpu_millicores_total`, `memory_bytes_total`, `disk_bytes`, `max_images`, `max_image_bytes`. Ровно один профиль имеет `is_default=true`.

Начальный профиль `default`: 5 приложений, 3 запущенных, 1000 миллиядер и 1073741824 байта на приложение, 2000 миллиядер и 2147483648 байта суммарно, диск 10737418240 байт, 10 образов, один образ до 2147483648 байт.

Персональное переопределение хранит те же поля. Пустое поле означает значение профиля. Действующий предел считается на чтении, не записывается заранее.

Проверки:

- создание приложения — `max_apps`;
- запуск — `max_running_apps`, суммарные CPU и память уже запущенных плюс новое;
- инициация загрузки — `max_images` и заявленный размер не выше `max_image_bytes`;
- завершение загрузки — фактический размер не выше `max_image_bytes`;
- смена дисковой квоты ниже занятого места — `409` `quota_shrink_rejected`, прежнее значение остаётся.

При `QUOTA_ENFORCEMENT=xfs` воркер применяет project quota к каталогу пользователя. При `stat` воркер сравнивает размер каталога и не вызывает `xfs_quota`. Режим `stat` предназначен для разработки. Приёмка жёсткого предела — только для `xfs`.

Пользовательских ручек, меняющих лимиты, нет.

## 9. Образы

Состояния: `uploading`, `validating`, `publishing`, `ready`, `rejected`.

`POST /api/images` создаёт запись и сессию tus по адресу `/api/tus/`. Протокол tus 1.0.0. После завершения загрузки задача `image.publish` проверяет архив без запуска содержимого: это tar или tar.gz, внутри manifest docker save или OCI, архитектура равна `TARGET_ARCH`. Затем `skopeo copy` публикует образ в `REGISTRY_URL` под именем `REGISTRY_NAMESPACE/<image_id>`. В строке сохраняется digest. Временный файл удаляется после успешной публикации.

Временный сбой публикации повторяется до трёх раз, затем `rejected` и текст ошибки. Удаление разрешено из `ready` и `rejected`, если ни одно приложение не ссылается на образ. Иначе `409` `image_in_use`. Удаление стирает тег в registry и строку.

Чужой образ не читается и не удаляется владельцем. Администратор может удалить любой образ по тому же правилу ссылок.

## 10. Приложения

Поля карточки, которые задаёт пользователь: `image_id`, `slug`, `container_port`, `data_path`, `env`.

- `slug`: `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`, уникален без учёта регистра, хранится в нижнем регистре. Запрещены `api`, `admin`, `www`, `apps`, `cabinet`, `registry`, `platform`, `mail`, `ftp`, `localhost`. Занятое или запрещённое имя — `409` `slug_taken` или `422` `slug_invalid`.
- `container_port`: целое 1–65535.
- `data_path`: абсолютный путь внутри контейнера, не `/`, без `..`, не внутри `/proc`, `/sys`, `/dev`, `/run`, `/var/run`.
- `env`: до 64 пар. Имя `^[A-Z_][A-Z0-9_]*$`. Значение до 8192 байт, без NUL. Значения видны владельцу и администратору. Отдельного хранилища секретов нет.

`desired_state`: `running` или `stopped`. `runtime_status`: `pending`, `starting`, `running`, `stopping`, `exited`, `failed`.

Имя контейнера: `app-<app_id>`. Каталог данных: `<том пользователя>/<app_id>`.

Переходы:

- создание записывает `desired_state=stopped`, `runtime_status=pending` и не запускает контейнер;
- start ставит `desired_state=running` и задачу `app.start`, если образ `ready` и квота запуска позволяет;
- stop ставит `desired_state=stopped` и задачу `app.stop`;
- restart при `desired_state=running` ставит задачу `app.restart`;
- замена образа требует свой образ в состоянии `ready`, сохраняет slug, адрес и каталог, ставит задачу `app.replace_image`;
- удаление ставит задачу `app.delete`: остановить контейнер, снять файл nginx, удалить подкаталог приложения, удалить строку.

Если `desired_state=running` и контейнер завершился, воркер увеличивает счётчик падений и ставит перезапуск с задержкой 1, 2, 4, … секунды, потолок 30 секунд. Счётчик сбрасывается после непрерывной работы дольше `RESTART_WINDOW_SECONDS`. Если за это окно набралось `RESTART_MAX_FAILURES` падений, `runtime_status=failed`, автоматический перезапуск прекращается до явного restart. Начальные значения: окно 300 секунд, порог 5.

Остановленное приложение остаётся в DNS и nginx и отдаёт `nginx/stopped.html` с кодом 503.

Логи: `GET /api/apps/{id}/logs?tail=`, по умолчанию 200 строк, максимум 2000, текст stdout и stderr контейнера.

## 11. Задачи воркера

Виды: `image.publish`, `app.start`, `app.stop`, `app.restart`, `app.replace_image`, `app.delete`, `image.delete`, `quota.apply`, `nginx.reload`.

Задача хранит `status`: `pending`, `running`, `succeeded`, `failed`; число попыток и текст последней ошибки. Повтор временного сбоя — до трёх попыток. Повторная постановка той же операции для того же объекта не создаёт вторую активную задачу.

`nginx.reload` выполняется по одной. Перед сигналом воркер запускает `nginx -t`. Ненулевой код оставляет прежнюю конфигурацию и помечает задачу как `failed`.

Контейнер создаётся в сети `PLATFORM_NETWORK` без публикации портов на хост. Флаги: не привилегированный, `no-new-privileges`, seccomp по умолчанию Docker, лимит процессов 256, лимиты CPU и памяти из действующей квоты, одна монтировка каталога приложения в `data_path`, переменные карточки. Корневая файловая система контейнера остаётся такой, как задал образ. Порт базы на хост не публикуется: к postgres и mysql владелец подключается туннелем из раздела 13.

## 12. nginx

Один nginx слушает кабинет на `CABINET_DOMAIN` и приложения на `*.APPS_DOMAIN`.

Зона кабинета отдаёт собранный фронтенд, проксирует `/api/` на API и разрешает тело запроса не меньше максимального размера образа. Прокси `/api/` пропускает `Upgrade`, чтобы WebSocket туннеля базы дошёл до API. Зона приложения проксирует на `http://app-<id>:<container_port>`, выставляет `Host`, `X-Forwarded-For`, `X-Forwarded-Proto`, и пропускает `Upgrade` для WebSocket. Пока приложение не в `runtime_status=running`, server-блок отдаёт страницу остановки.

Registry и сокет Docker через nginx не публикуются.

## 13. HTTP API

Префикс `/api`. Ошибка:

```json
{"error":{"code":"<code>","message":"<text>","details":{}}}
```

Коды: `unauthenticated` 401, `forbidden` 403, `not_found` 404, `slug_taken` 409, `slug_invalid` 422, `quota_exceeded` 409, `quota_shrink_rejected` 409, `image_not_ready` 409, `image_in_use` 409, `image_rejected` 409, `upload_too_large` 413, `architecture_unsupported` 422, `invalid_archive` 422, `path_invalid` 422, `env_invalid` 422, `ad_unavailable` 503, `conflict` 409.

Маршруты владельца:

- `POST /api/session`, `DELETE /api/session`, `GET /api/me`
- `POST /api/images`, `GET /api/images`, `GET /api/images/{id}`, `DELETE /api/images/{id}`
- tus на `/api/tus/`
- `POST /api/apps`, `GET /api/apps`, `GET /api/apps/{id}`
- `POST /api/apps/{id}/start`, `POST /api/apps/{id}/stop`, `POST /api/apps/{id}/restart`
- `PUT /api/apps/{id}/image`
- `DELETE /api/apps/{id}`
- `GET /api/apps/{id}/logs`
- `GET /api/apps/{id}/database`
- `POST /api/apps/{id}/database/tunnel`

`GET /api/apps/{id}/database` читает у запущенного приложения `GET /api/database`. Нет документа — `{present:false}`.

`POST /api/apps/{id}/database/tunnel` выдаёт одноразовый токен владельца, когда приложение запущено и документ описывает `postgres` или `mysql`. `WebSocket /api/apps/{id}/database/tunnel/ws?token=` склеивает байты с TCP `app-<id>:<listen_port>` через воркер. Порт базы на хост не публикуется. API в сеть приложений не входит и Docker не вызывает. Внутренний канал воркера принимает только общий секрет платформы и наружу хоста не публикуется. Остановка приложения и истечение токена закрывают туннель. Для `sqlite` туннеля нет: карточка даёт ссылку на скачивание файла.

Маршруты администратора:

- `GET /api/admin/users`, `GET /api/admin/users/{id}`, `PUT /api/admin/users/{id}/quota`
- `GET /api/admin/quota-profiles`, `POST /api/admin/quota-profiles`, `PATCH /api/admin/quota-profiles/{id}`, `POST /api/admin/quota-profiles/{id}/default`
- `GET /api/admin/apps`, `POST /api/admin/apps/{id}/stop`, `DELETE /api/admin/apps/{id}`
- `GET /api/admin/images`, `DELETE /api/admin/images/{id}`
- `GET /api/admin/audit`

Чужая сущность для владельца выглядит как `not_found`.

## 14. Журнал

Запись содержит актёра, действие, тип объекта, идентификатор объекта, JSON подробностей и время. Пароли и содержимое архива не записываются. Обязательные действия: `auth.login_succeeded`, `auth.login_failed`, `auth.logout`, `image.created`, `image.ready`, `image.rejected`, `image.deleted`, `app.created`, `app.start_requested`, `app.started`, `app.stop_requested`, `app.stopped`, `app.restart_requested`, `app.image_replaced`, `app.deleted`, `app.failed`, `quota.profile_created`, `quota.profile_updated`, `quota.assigned`, `admin.app_stopped`, `admin.app_deleted`, `admin.image_deleted`.

## 15. Экраны

- `/login`
- `/images`, `/apps`, `/apps/:id`
- `/admin/users`, `/admin/users/:id`, `/admin/quotas`, `/admin/apps`, `/admin/audit`

Раздел `/admin` без флага администратора показывает отказ, без запроса к административным данным.

## 16. Границы этапов

1. Каркас: репозиторий, compose, конфигурация, пустые процессы API и воркера, nginx кабинета, миграционный каркас, здоровье. Без AD, квот и Docker-запуска.
2. Доступ: сессии, LDAPS, аварийный вход, создание пользователя и каталога тома, `GET /api/me` без расчёта занятой квоты сверх заглушки нулей.
3. Квоты и журнал: профили, переопределения, начальный профиль, административные маршруты квот и журнал. Без запуска контейнеров.
4. Образы: tus, проверка архива, skopeo, состояния, удаление.
5. Рантайм: задачи приложений, каталоги приложений, Docker, состояния, логи, квоты запуска и диска.
6. Маршруты nginx приложений: генерация файлов, проверка, перезагрузка, страница остановки, WebSocket.
7. Кабинет: экраны владельца.
8. Админка: экраны администратора.
9. Сквозная приёмка: сценарии, которые проходят через несколько этапов, и проверки запретов.

Этап описывает реализацию только своей границы и называет файлы, функции, таблицы и проверяемые критерии. Общие имена из этого контракта не переименовываются.

## 17. Вне версии

Сборка из Dockerfile, реплики, сон без трафика, биллинг, свой домен, общий каталог между приложениями, входящие TCP и UDP помимо HTTP и WebSocket, микро-ВМ, централизованные логи, шифрование значений окружения отдельным хранилищем секретов.
