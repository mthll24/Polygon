# План реализации платформы DUMP

Дата: 2026-12-01. Пространство Loom: `col-dump-platform`.

Документ задаёт функциональность каждого элемента и критерии приёмки. Этапы выполняются по номерам. Имена маршрутов, кодов, полей и переменных окружения из этого документа не заменяются на синонимы.

Разделы «Противоречия контракту» внутри этапов сохраняют историю сверки. Если формулировка там спорит с правилами ниже, верны правила этого раздела.

## Итог ревью

- Имя контейнера и хост upstream в файле маршрута (`set $dump_upstream`) — `app-<uuid>` с дефисами канонического UUID. Файл маршрута — `NGINX_APPS_DIR/<32 hex>.conf`.
- `GET /api/me` возвращает `username`, `display_name`, `is_user`, `is_admin` и `quota`. Ключа `name` нет. Занятое лежит в `quota.used` и содержит `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`.
- `PUT /api/admin/users/{id}/quota` требует `profile_id` и все девять ключей `overrides`. `null` означает значение профиля. Пропущенный ключ — `422` `validation_error`.
- Отказ `quota_shrink_rejected` кладёт в `details` только `disk_bytes_used` и `disk_bytes_requested`.
- Код `validation_error` с HTTP `422` входит в каталог ошибок вместе с кодами контракта.
- Архив с `manifest.json` публикуется источником `docker-archive`. Архив только с `index.json` публикуется источником `oci-archive`. Тег `imported` допустим. Запуск идёт по digest.
- Таблицу `audit_events` создаёт этап 2. Таблицу `jobs` создаёт этап 3. Сокет Docker есть только у воркера. API читает логи через внутренний сокет воркера.

Итог ревью оптимальности (второй проход). Эти правила заменяют противоречащий текст этапов 1–9:

- Очередь `jobs` определена один раз, в этапе 3: столбцы `id`, `kind`, `status`, `attempts`, `last_error`, `object_id`, `payload`, `run_after`, `created_at`, `updated_at`, `started_at`, `finished_at`; индексы `jobs_one_active` и `jobs_claim_idx`. Этапы 4–6 таблицу не создают. Столбцов `app_id`, `image_id`, `actor_id`, `audit_action` нет: объект задачи в `object_id`, остальное в `payload`.
- Сетей две: `platform` (управляющая) и `apps` (имя в Docker — `PLATFORM_NETWORK`; в ней только nginx, worker и контейнеры приложений). У postgres, registry и api интерфейса в `apps` нет. Registry публикует порт только на `127.0.0.1`, `REGISTRY_URL=registry:5000`, хост резолвит `registry` в loopback (этап 1).
- API порт маршрутов nginx не вызывает. Файлы маршрутов строит проход сверки воркера из таблицы `apps` раз в 5 секунд (этап 6). Upstream в файле задан переменной (`set $dump_upstream`) с `resolver 127.0.0.11`; прямого `proxy_pass` на имя контейнера нет. После неудавшегося reload сверка повторяет постановку не чаще раза в 60 секунд.
- Образ загружается чанками по 16 МиБ (клиент) с пределом 64 МиБ на `PATCH` (API). Большой `client_max_body_size` стоит только в `location /api/tus/` (`proxy_request_buffering off`); остальной `/api/` — `1m`.
- Воркер — единственный экземпляр из трёх потоков: `general`, `heavy`, `logs`. Захват — `claim_next_job(kinds)` по набору видов потока (этап 5).
- Каталог приложения `0777`, каталог пользователя `0700`. Контейнер получает `log_config` `json-file` 10m×3, `storage_opt` 1 ГиБ при `xfs`, удаляется `remove(force=True, v=True)`; локальная копия образа удаляется. При `starting` воркер ждёт открытия TCP-порта приложения до `PROBE_TIMEOUT_SECONDS` (по умолчанию 120 секунд).
- Вход AD: `ldap3.Tls(validate=CERT_REQUIRED)`; пустые `username` и `password` — `invalid_body`; 5 неуспешных входов с `invalid_credentials` за 300 секунд закрывают вход под этим именем (`reason=throttled`, тот же 401).
- Проверка архива: распакованный размер tar.gz не больше 8 × размер файла и 16 ГиБ; платформа OCI берётся из блоба конфигурации, если дескриптор `index.json` её не несёт; каталоги и ссылки `docker save` допустимы, ничего не извлекается. Временные файлы skopeo — в `UPLOADS_ROOT/.tmp`.
- Уборщик воркера раз в 60 секунд: `uploading` без байт 24 часа и `validating`/`publishing` без задачи 1 час переходят в `rejected` (после этого образ удаляется обычным `DELETE`); удаляются старые `sessions` (7 суток) и `jobs` (30 суток).
- Формы ответов администратора: списки — `{"items": [...]}`; `GET /api/admin/audit` принимает `limit` (1–200, по умолчанию 50) и `offset`, элемент несёт `actor_username`; `GET /api/admin/apps` и `GET /api/admin/images` добавляют `owner_username`; `disk_bytes_used` есть в списке и в карточке пользователя. Владелец читает `GET /api/images` и `GET /api/apps` массивами.
- Первое назначение профиля при входе пишет `quota.assigned` (`details.automatic=true`). Колонки `users.is_user` и `users.is_admin` создаёт этап 2, не этап 3. Номер проекта XFS — `users.xfs_project_id` из последовательности, не хэш UUID.
- Требования к хосту и эксплуатации (одинаковый путь томов, registry для демона, сборка мусора registry, XFS на `VOLUMES_ROOT` и корне Docker, ротация журналов, резервные копии, разные домены кабинета и приложений) собраны в этапе 1.
- Аварийная учётная запись (`users.ad_object_guid` NULL, в сессии `is_user` false и `is_admin` true) создаёт свои образы через `POST /api/images` и запускает свои приложения через `POST /api/apps` и `POST /api/apps/{id}/start`. Флаг `is_user` у неё остаётся false. Сессия AD без `is_user` (objectGUID задан) на `POST /api/images` по-прежнему получает `403`. Маршрута `POST /api/admin/apps/{id}/start` нет: чужое приложение она не запускает.

## Состав

1. Каркас.
2. Доступ через Active Directory.
3. Квоты и журнал.
4. Образы.
5. Рантайм контейнеров.
6. Маршруты nginx.
7. Кабинет.
8. Админка.
9. Сквозная приёмка.

Ниже каждый этап приведён целиком: элементы, реализация, критерии приёмки и образ результата.



# Этап 1. Каркас

## Назначение

Этап поднимает пустую платформу: репозиторий, четыре процесса, две сети, конфигурацию и проверку жизни. После него можно открыть кабинет-заглушку и убедиться, что API видит PostgreSQL. Учётных записей, квот, образов и контейнеров приложений ещё нет.

## Что этап не делает

- Не проверяет пароль AD и не создаёт сессию.
- Не создаёт таблицы пользователей, квот, образов, приложений и задач.
- Не принимает загрузку и не вызывает Docker SDK и skopeo.
- Не публикует registry через nginx и не монтирует сокет Docker в API.

## Элементы и их функциональность

| Элемент | Функция |
|---|---|
| `docker-compose.yml` | Поднимает postgres, registry, api, worker, nginx в двух сетях: управляющей `platform` и сети приложений `apps` |
| `backend/Dockerfile` | Один образ для API и воркера |
| `backend/app/config.py` | Читает окружение один раз и отвергает пустое обязательное имя или значение вне множества |
| `backend/app/main.py` | FastAPI. На этом этапе жив только `GET /api/health` |
| `backend/app/worker.py` | Подключается к базе и спит. Очередь не читает |
| `backend/migrations/` | Alembic. Первая ревизия не создаёт бизнес-таблиц |
| `frontend/` | Vite, React, TypeScript. Одна страница с текстом «Платформа» |
| `nginx/nginx.conf` | Кабинет: статика `frontend/dist`, прокси `/api/` на API, неизвестный путь отдаёт `index.html` |
| `.env.example` | Все имена раздела 6 контракта |

Образы compose: `postgres:16`, `registry:2`, `nginx:1.27`. API и воркер собираются из `backend/Dockerfile`. Команда API: `uvicorn app.main:app --host 0.0.0.0 --port 8000`. Команда воркера: `python -m app.worker`. В том же образе на `PATH` стоит `skopeo`: значение `SKOPEO_BIN` по умолчанию — это имя.

Registry запускается с `REGISTRY_STORAGE_DELETE_ENABLED=true`: без этого удаление тега образа невозможно. Сервис `worker` запускается в единственном экземпляре: без `deploy.replicas` и без `--scale`.

Сетей две.

- `platform` — управляющая: postgres, registry, api, worker, nginx. Контейнеры приложений в ней не появляются.
- `apps` — сеть приложений. Её имя в Docker задаёт `PLATFORM_NETWORK` (в compose `name: ${PLATFORM_NETWORK}`, пример `dump-apps`). В ней состоят nginx, worker и контейнеры приложений. У postgres, registry и api в сети `apps` интерфейса нет: приложение пользователя не достаёт до базы, registry и API ни по имени, ни по адресу.

Registry публикует порт только на loopback хоста: `127.0.0.1:5000:5000`. Причина: контейнер приложения запускает демон Docker хоста, а он не видит DNS-имена compose. Другого проброса у registry нет, через nginx он не открыт. Сокет Docker смонтирован только в сервис `worker`. Nginx публикует порт кабинета.

## Реализация

Обязательные переменные API и воркера на этом этапе: `DATABASE_URL`, `SESSION_SECRET`, `TLS_MODE`. `TLS_MODE` принимает только `on` и `off`. `QUOTA_ENFORCEMENT`, если задан, принимает только `xfs` и `stat`. Пустое обязательное имя или чужое значение завершает процесс ненулевым кодом до приёма соединений. Остальные имена контракта читаются, но пустое значение на этапе 1 процесс не валит.

`.env.example` содержит каждое имя раздела 6 контракта. Примеры: `SESSION_TTL_SECONDS=28800`, `WORKER_POLL_SECONDS=1`, `PROBE_TIMEOUT_SECONDS=120`, `RESTART_MAX_FAILURES=5`, `RESTART_WINDOW_SECONDS=300`, `DEFAULT_DATA_PATH=/data`, `TARGET_ARCH=linux/amd64`, `TLS_MODE=off`, `QUOTA_ENFORCEMENT=stat`, `PLATFORM_NETWORK=dump-apps`, `REGISTRY_URL=registry:5000`, `REGISTRY_NAMESPACE=dump`. Секреты в примере пустые.

`GET /api/health` не смотрит сессию и не требует `X-Requested-With`. Если `SELECT 1` к PostgreSQL успешен, ответ `200` и `{"status":"ok"}`. Иначе `503` и `{"status":"unavailable"}`.

Воркер после успешного `SELECT 1` входит в цикл сна длиной `WORKER_POLL_SECONDS`. Задач он не берёт. Если база недоступна при старте, процесс завершается ненулевым кодом.

Первая миграция Alembic называется `0001_empty`. Она не создаёт таблиц. В базе после неё есть только `alembic_version`.

Nginx кабинета: `root` указывает на собранный `frontend/dist`; `location /api/` проксирует на сервис `api:8000` и несёт `client_max_body_size 1m` (больший предел получает только `location /api/tus/` этапа 6); `location /` пробует файл и иначе отдаёт `/index.html`. В конфигурации нет `proxy_pass` на registry и нет сокета Docker.

Команда старта из каталога репозитория: `docker compose up --build`. Сборка фронтенда выполняется в образе nginx отдельным этапом `npm ci && npm run build`.

## Требования к хосту и эксплуатации

Этап их не автоматизирует, но развёртывание без них неработоспособно или небезопасно. Этап 9 проверяет часть из них.

- **Путь томов.** `VOLUMES_ROOT` монтируется в `api` и `worker` по тому же абсолютному пути, что и на хосте (`${VOLUMES_ROOT}:${VOLUMES_ROOT}`). Контейнеры приложений создаёт демон хоста и разрешает путь монтирования на хосте, а не в контейнере воркера. То же правило у `NGINX_APPS_DIR` и `UPLOADS_ROOT`.
- **Registry для демона.** В `/etc/hosts` хоста есть строка `127.0.0.1 registry`. Docker считает небезопасным registry, чьё имя разрешается в loopback, и тянет образ по HTTP. При другой схеме адрес registry вносится в `insecure-registries` файла `daemon.json`.
- **Сборка мусора registry.** Удаление тега стирает только манифест, слои остаются. Раз в неделю в окно обслуживания: остановить сервис `registry`, выполнить в одноразовом контейнере с тем же томом `registry garbage-collect --delete-untagged /etc/docker/registry/config.yml`, запустить сервис.
- **XFS.** При `QUOTA_ENFORCEMENT=xfs` `VOLUMES_ROOT` лежит на XFS, смонтированной с `prjquota`. Корень Docker (`/var/lib/docker`) тоже на XFS с `prjquota`: иначе демон отвергнет создание контейнера с `storage_opt` (этап 5). Файлы `/etc/projects` и `/etc/projid` хоста монтируются в `worker` на запись, чтобы соответствия проектов переживали пересоздание контейнера. Если `xfs_quota` из контейнера требует `CAP_SYS_ADMIN`, сервису `worker` выдаётся `cap_add: [SYS_ADMIN]`.
- **Журналы Docker.** Контейнеры приложений получают ротацию журнала при создании (этап 5). У сервисов compose задан `logging` с `max-size: 10m` и `max-file: 3`.
- **Резервные копии.** В одно окно копируются: дамп PostgreSQL (`pg_dump`, ежедневно), каталог `VOLUMES_ROOT` (снимок XFS или `rsync`) и том registry. Восстановление базы без каталога томов и registry даёт строки без данных.
- **Здоровье сервисов.** У `postgres`, `registry`, `api` и `nginx` в compose задан `healthcheck`. `api` и `worker` стартуют после здоровья `postgres`, `worker` — ещё и после здоровья `registry`.
- **Домены.** `CABINET_DOMAIN` и `APPS_DOMAIN` принадлежат разным зарегистрируемым доменам (например, `cabinet.corp.example` и `*.apps-corp.example`). Приложения пользователей — произвольные веб-страницы; на общем родительском домене они могли бы подбросить кабинету cookie `platform_session`.

## Уточнения внутри контракта

1. На этапе 1 обязательны только `DATABASE_URL`, `SESSION_SECRET` и `TLS_MODE`. Остальные имена присутствуют в примере и станут обязательными на своём этапе.
2. Воркер монтирует сокет Docker уже сейчас, но не вызывает его.
3. Ответ health — объект `{"status":"ok"}` или `{"status":"unavailable"}`, не конверт `error`.
4. Сетей две, а не одна. Приложение пользователя — чужой код. В одной сети с postgres, registry (без аутентификации) и API оно могло бы читать и стирать чужие образы и ходить в базу. Контракт (§11) требует только создавать контейнеры в `PLATFORM_NETWORK` без публикации портов на хост; состав и имя сети он не фиксирует.
5. Registry слушает loopback хоста, потому что `docker pull` выполняет демон хоста. Контракт (§12) запрещает открывать registry через nginx и не запрещает привязку к `127.0.0.1`.
6. Воркер работает в единственном экземпляре. При старте процесса все его задачи в `running` считаются осиротевшими (этап 5).

## Критерии приёмки

- E1-01. В `.env.example` есть каждое имя раздела 6 контракта, включая `SESSION_TTL_SECONDS=28800` и `QUOTA_ENFORCEMENT=stat`. Проверка: чтение файла.
- E1-02. Пустой `DATABASE_URL` не даёт процессу API открыть порт. Код выхода ненулевой, в stderr есть имя переменной. Проверка: модульный тест `config.py`.
- E1-03. `TLS_MODE=maybe` отвергается так же. `TLS_MODE=off` принимается.
- E1-04. `GET /api/health` без cookie возвращает `200` и `{"status":"ok"}`, когда `SELECT 1` успешен. Проверка: pytest с PostgreSQL.
- E1-05. При недоступной базе тот же путь возвращает `503` и `{"status":"unavailable"}`.
- E1-06. После `alembic upgrade head` в базе есть `alembic_version` и нет таблиц `users`, `sessions`, `images`, `apps`, `jobs`.
- E1-07. `docker compose config` показывает сети `platform` и `apps` (имя `apps` в Docker равно `PLATFORM_NETWORK`). В сети `apps` состоят только `nginx` и `worker`: у `postgres`, `registry` и `api` её нет. Порт registry привязан только к `127.0.0.1`, остальные порты на хост публикует только `nginx`. Сокет Docker смонтирован только у `worker`. У `worker` одна реплика.
- E1-08. Запрос кабинета на `/` отдаёт HTML со словом «Платформа». Запрос `/api/health` через nginx доходит до API. В конфигурации nginx нет имени registry.
- E1-09. Воркер при живой базе не завершается сам в течение двух интервалов `WORKER_POLL_SECONDS` и не создаёт строк в базе.
- E1-10. В `docker-compose.yml` у registry есть `REGISTRY_STORAGE_DELETE_ENABLED=true`, а `VOLUMES_ROOT` смонтирован в `api` и `worker` по тому же пути, что и на хосте. Проверка: чтение файла.

## Образ результата

`docker compose up --build` поднимает пять сервисов. Браузер на домене кабинета показывает «Платформа». `GET /api/health` отвечает `{"status":"ok"}`. База содержит только служебную таблицу Alembic.

## Противоречия контракту

Нет.


# Этап 2. Доступ

Дата: 2026-12-01. Контракт: `docs/00-locked-contract.md`, разделы 3, 6, 7, 13, 14 и граница §16 пункт 2. Пространство Loom: `col-dump-platform`. Имена, коды и запреты контракта этот документ не меняет.

Граница этапа: сессии, LDAPS, аварийный вход, создание пользователя и каталога тома, `GET /api/me`. Занятая квота и лимиты профиля в этом ответе — нули. Журнал аутентификации пишет функция `audit.record`; таблица `audit_events` создаётся здесь.

## Назначение

Этап даёт вход в API платформы.

Каждый, чей пароль принят каталогом AD, получает сессию пользователя: группы AD не читаются и на вход не влияют. Роль администратора пользователю AD назначает администратор кабинета, и она применяется при следующем входе. Сессия хранит оба флага, снятые в момент входа. Аварийная локальная учётная запись администратора входит без AD, только когда `BREAK_GLASS_ENABLED` равен `true`.

Первый успешный вход создаёт строку пользователя и пустой каталог тома. Повторный вход того же человека обновляет ту же строку. `GET /api/me` возвращает имя, отображаемое имя, флаги сессии и объект квоты из нулей.

События `auth.login_succeeded`, `auth.login_failed` и `auth.logout` сохраняются сразу: их нельзя отложить до этапа журнала.

## Что этап не делает

- Профили квот, начальный профиль `default` и назначение профиля создаёт этап 3.
- Числа лимитов из §8 и расчёт занятого места подставляет этап 3. Здесь `limits` и `used` равны нулю.
- `GET /api/admin/audit` и события квот остаются этапу 3. Таблицу `audit_events` этап 3 заново не создаёт.
- Образы, приложения, очередь `jobs`, Docker, registry, skopeo и nginx этот этап не вызывает.
- Экран `/login` относится к этапу 7. Здесь только HTTP API.
- `SESSION_SECRET` не входит в значение cookie и не проверяется при чтении сессии.
- Группы AD не читаются: `memberOf` не запрашивается, членство на вход и на роль не влияет.
- Новый вход не отзывает уже выданные сессии.
- `GET /api/me` не продлевает `expires_at`.
- Каталог `VOLUMES_ROOT` этот этап не создаёт: он уже есть и доступен на запись процессу API.
- Пароль AD, пароль аварийной учётки, `AD_BIND_PASSWORD` и текст фильтра не попадают в базу, журнал, логи процесса и тело ответа.
- Проверка пароля AD — простой bind. NTLM и SASL не используются.
- Заголовки CORS не добавляются: кабинет ходит в API тем же источником через nginx.

## Элементы и их функциональность

### Маршруты

| Маршрут | Успех | Функция |
| --- | --- | --- |
| `POST /api/session` | 204, пустое тело, cookie `platform_session` | Вход |
| `DELETE /api/session` | 204, пустое тело, cookie погашена | Отзыв сессии |
| `GET /api/me` | 200, JSON учётной записи | Текущая сессия |

Тело входа — JSON-объект. Рабочие поля: `username` (непустая строка) и `password` (непустая строка). Лишние поля игнорируются. Пробелы по краям не обрезаются.

`POST /api/session` объявлен в `backend/app/api/sessions.py` функцией `post_session`. `DELETE /api/session` — `delete_session`. `GET /api/me` — `get_me`. Маршрутизатор подключается к приложению FastAPI, которое поднял каркас. Имя точки входа каркаса этот этап не меняет.

### Заголовок изменяющих запросов

`PlatformHeaderMiddleware` из `app.auth.csrf` стоит на приложении раньше разбора маршрута. Для методов `POST`, `PUT`, `PATCH` и `DELETE` значение заголовка `X-Requested-With` сравнивается со строкой `platform` без обрезки пробелов и без смены регистра. Иное значение, пустое значение и отсутствие заголовка дают 403 до каталога, до базы и до разбора тела. `GET` этот заголовок не проверяет.

### Таблица `users`

Одна строка — один человек на платформе.

| Колонка | Тип | Ограничение | Смысл |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, NOT NULL | UUID v4 платформы |
| `ad_object_guid` | `uuid` | NULL | objectGUID пользователя AD. У аварийной строки всегда NULL |
| `username` | `text` | NOT NULL | Имя, с которым выполнен последний успешный вход |
| `display_name` | `text` | NOT NULL | Отображаемое имя |
| `is_user` | `boolean` | NOT NULL | true у каждого вошедшего через AD и у локальной записи; false у аварийной строки |
| `is_admin` | `boolean` | NOT NULL | Назначенная администратором роль (`ad_admin_override`) на последнем успешном входе. У аварийной строки true |
| `volume_path` | `text` | NOT NULL | Абсолютный POSIX-путь каталога тома |
| `created_at` | `timestamptz` | NOT NULL | Время первой вставки, UTC |
| `last_login_at` | `timestamptz` | NOT NULL | Время последнего успешного входа, UTC |

Колонки пароля нет.

Индексы:

- `users_ad_object_guid_key`: уникальный по `ad_object_guid` при `ad_object_guid IS NOT NULL`.
- `users_break_glass_key`: уникальный по константе при `ad_object_guid IS NULL`. Аварийная строка одна.

Путь тома пользователя AD: `{VOLUMES_ROOT}/{ad_object_guid}`. Путь аварийной строки: `{VOLUMES_ROOT}/{id}`. UUID в пути — каноническая строка в нижнем регистре. Завершающий слэш `VOLUMES_ROOT` не удваивается. Повторный вход `volume_path` не меняет.

### Таблица `sessions`

Одна строка — один вход. Старые строки при новом входе остаются.

| Колонка | Тип | Ограничение | Смысл |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, NOT NULL | UUID v4. Это значение cookie |
| `user_id` | `uuid` | NOT NULL, FK → `users.id`, ON DELETE RESTRICT | Владелец |
| `is_user` | `boolean` | NOT NULL | Флаг на момент этого входа |
| `is_admin` | `boolean` | NOT NULL | Флаг на момент этого входа |
| `created_at` | `timestamptz` | NOT NULL | Начало срока, UTC |
| `expires_at` | `timestamptz` | NOT NULL | `created_at + SESSION_TTL_SECONDS` |
| `revoked_at` | `timestamptz` | NULL | Момент `DELETE /api/session`. Пусто, пока сессия не отозвана |

Индекс `sessions_user_id_idx` по `user_id` неуникальный.

Строки с истёкшим `expires_at` или заполненным `revoked_at` старше 7 суток удаляет уборщик воркера (этап 5). Действующую сессию уборщик не трогает.

Сессия действующая, когда строка есть, `revoked_at` пуст и `expires_at > now()` в базе. Равенство `expires_at` и `now()` уже недействительно.

`GET /api/me` берёт `username` и `display_name` из `users`, а `is_user` и `is_admin` из `sessions`. Каталог AD на `GET /api/me` не вызывается.

### Таблица `audit_events`

| Колонка | Тип | Ограничение | Смысл |
| --- | --- | --- | --- |
| `id` | `uuid` | PK, NOT NULL | UUID v4 |
| `actor_id` | `uuid` | NULL, FK → `users.id`, ON DELETE RESTRICT | Кто выполнил действие. У неуспешного входа NULL |
| `action` | `text` | NOT NULL | Имя действия из §14 |
| `object_type` | `text` | NOT NULL | `user` или `session` |
| `object_id` | `uuid` | NULL | Идентификатор объекта. У неуспешного входа NULL |
| `details` | `jsonb` | NOT NULL | Подробности без секретов |
| `created_at` | `timestamptz` | NOT NULL | Время записи, UTC |

Индекс `audit_events_created_at_idx` по `created_at`.

Индекс `audit_events_login_failed_idx` по (`lower(details->>'username')`, `created_at`) при `action = 'auth.login_failed'` обслуживает ограничение перебора.

На этом этапе пишутся только три действия:

| Действие | `actor_id` | `object_type` | `object_id` | Ключи `details` |
| --- | --- | --- | --- | --- |
| `auth.login_succeeded` | `users.id` | `session` | `sessions.id` | `username`, `is_user`, `is_admin` |
| `auth.login_failed` | NULL | `user` | NULL | `reason`, `username` |
| `auth.logout` | `users.id` | `session` | `sessions.id` | `username` |

`reason` неуспешного входа — одно из значений: `invalid_body`, `invalid_credentials`, `break_glass_disabled`, `ad_unavailable`, `ambiguous_directory`, `throttled`.

У `invalid_body` поле `username` — пустая строка, если в теле не было строкового `username`. В остальных неуспешных записях `username` — отправленная строка. Других ключей в `details` этих трёх действий нет.

### Пакет `app.auth` и функция `audit.record`

Импорты стоят в начале модуля.

| Функция | Файл | Поведение |
| --- | --- | --- |
| `audit.record(db, *, actor_id, action, object_type, object_id, details) -> UUID` | `backend/app/audit.py` | Вставляет строку `audit_events` в переданную сессию SQLAlchemy и возвращает `id`. Транзакцию не фиксирует. Если среди ключей верхнего уровня `details` есть `password`, `filter` или `bind_password`, строку не вставляет и возбуждает ошибку |
| `directory.authenticate(username, password) -> DirectoryUser` | `backend/app/auth/directory.py` | Полный сценарий AD ниже. `DirectoryUser`: `dn`, `object_guid`, `display_name`. Исключения: `DirectoryUnavailable`, `AmbiguousDirectory`, `InvalidCredentials` |
| `break_glass.matches(username) -> bool` | `backend/app/auth/break_glass.py` | Истина только когда `BREAK_GLASS_USERNAME` непустой и `username` равен ему посимвольно |
| `break_glass.authenticate(password) -> None` | `backend/app/auth/break_glass.py` | Проверяет аварийный пароль. `BreakGlassDisabled` или `InvalidCredentials` |
| `volumes.ensure_volume(path) -> None` | `backend/app/auth/volumes.py` | Создаёт каталог тома и выставляет режим `0700` |
| `users.upsert_ad_user(...) -> User` | `backend/app/auth/users.py` | Вставка или обновление по `ad_object_guid` |
| `users.upsert_break_glass_user(username) -> User` | `backend/app/auth/users.py` | Одна строка с `ad_object_guid` NULL |
| `sessions.issue(user_id, is_user, is_admin) -> Session` | `backend/app/auth/sessions.py` | Новая строка сессии |
| `sessions.resolve(session_id) -> Session \| None` | `backend/app/auth/sessions.py` | Действующая сессия или `None` |
| `sessions.revoke(session_id) -> Session \| None` | `backend/app/auth/sessions.py` | Ставит `revoked_at` у действующей сессии. Иначе `None` |
| `cookies.set_session(response, session_id) -> None` | `backend/app/auth/cookies.py` | Ставит cookie |
| `cookies.clear_session(response) -> None` | `backend/app/auth/cookies.py` | Гасит cookie |
| `csrf.require_platform_header(request) -> None` | `backend/app/auth/csrf.py` | Правило заголовка. Иначе `HeaderRejected` |
| `throttle.is_throttled(db, username) -> bool` | `backend/app/auth/throttle.py` | Истина, когда за последние 300 секунд в `audit_events` 5 или больше строк `auth.login_failed` с `reason=invalid_credentials` и тем же именем без учёта регистра |
| `service.login(username, password) -> Session` | `backend/app/auth/service.py` | Сборка входа |
| `service.logout(session_id) -> None` | `backend/app/auth/service.py` | Отзыв и `auth.logout` |
| `service.me(session_id) -> dict` | `backend/app/auth/service.py` | Тело `GET /api/me`. Каталог не вызывает. Квоту заполняет нулями |

Модели `User` и `Session` лежат в `backend/app/auth/models.py`. Модель `AuditEvent` лежит в `backend/app/audit.py`. Сессию SQLAlchemy этап берёт у каркаса и второй двигатель базы не создаёт.

Три действия входа вызывают `audit.record`. Модули `app.auth` не вставляют строку в `audit_events` своим SQL.

### Cookie `platform_session`

- Имя: `platform_session`.
- Значение: канонический UUID `sessions.id` в нижнем регистре, без подписи и без `SESSION_SECRET`.
- `HttpOnly`.
- `SameSite=Lax`.
- `Path=/`.
- Атрибута `Domain` нет.
- `Max-Age` равен целому `SESSION_TTL_SECONDS`.
- `Secure` есть только при `TLS_MODE=on`. При `TLS_MODE=off` атрибута `Secure` нет.

Успешный `DELETE /api/session` отправляет тот же набор атрибутов с пустым значением и `Max-Age=0`. Флаг `Secure` на гашении тоже зависит только от `TLS_MODE=on`.

### Тело `GET /api/me`

Ключи верхнего уровня ровно: `username`, `display_name`, `is_user`, `is_admin`, `quota`.

`quota` состоит из `limits` и `used`.

`limits`, каждое число `0`:

- `max_apps`
- `max_running_apps`
- `cpu_millicores_per_app`
- `memory_bytes_per_app`
- `cpu_millicores_total`
- `memory_bytes_total`
- `disk_bytes`
- `max_images`
- `max_image_bytes`

`used`, каждое число `0`:

- `apps`
- `running_apps`
- `cpu_millicores`
- `memory_bytes`
- `disk_bytes`
- `images`
- `image_bytes`

Имена `limits` совпадают с полями профиля §8. Семь полей `used` — занятость по тем же величинам: приложения, запущенные приложения, CPU, память, диск, число образов, байты образов. Этап 3 заполняет эти ключи и не переименовывает их. `profile_id` на этом этапе нет.

### Коды ответов

Тело ошибки — ровно один объект:

```json
{"error":{"code":"<code>","message":"<text>","details":{}}}
```

`details` на этом этапе всегда `{}`. Других верхних ключей нет.

| Ситуация | HTTP | `code` | `message` |
| --- | --- | --- | --- |
| Нет верного `X-Requested-With` на `POST`, `PUT`, `PATCH`, `DELETE` | 403 | `forbidden` | `Требуется заголовок X-Requested-With.` |
| Тело `POST /api/session` не является JSON-объектом со строковыми непустыми `username` и `password` | 401 | `unauthenticated` | `Неверное имя или пароль.` |
| Неверный пароль AD, ноль записей фильтра, неверный аварийный пароль, хеш не `argon2id`, аварийный вход выключен, предел перебора достигнут | 401 | `unauthenticated` | `Неверное имя или пароль.` |
| Нет cookie, cookie не UUID сессии, сессия отозвана или срок вышел | 401 | `unauthenticated` | `Требуется сессия.` |
| Каталог недоступен, в фильтре не ровно один `{username}`, найдено больше одной записи | 503 | `ad_unavailable` | `Каталог Active Directory недоступен.` |
| Успешный вход и успешный выход | 204 | — | пустое тело |
| Действующая сессия на `GET /api/me` | 200 | — | объект выше |

Коды и статусы взяты из §13. Новых кодов нет.

## Реализация

### Последовательность входа

`POST /api/session` выполняет шаги по порядку. Первый отказ заканчивает запрос.

1. `require_platform_header`. Отказ — 403 `forbidden`, сообщение о заголовке. Журнал не пишется, каталог не вызывается.
2. Разобрать тело. Нужен JSON-объект и две непустые строки `username` и `password`. Иначе, в том числе при пустом пароле, зафиксировать `auth.login_failed` с `reason=invalid_body` и вернуть 401 `unauthenticated`, сообщение о неверном пароле. Каталог не вызывается. Пустой пароль отсекается здесь, потому что простой bind с DN и пустым паролем многие каталоги принимают как анонимный.
   Затем проверить ограничение перебора (раздел ниже). Предел достигнут — 401 `unauthenticated`, `auth.login_failed` с `reason=throttled`, `break_glass` и каталог не вызываются.
3. Имя совпало с непустым `BREAK_GLASS_USERNAME`. Вызвать `break_glass.authenticate` и не вызывать `directory.authenticate`. `BreakGlassDisabled` — 401 и `reason=break_glass_disabled`. `InvalidCredentials` — 401 и `reason=invalid_credentials`. Успех даёт локального администратора (`is_user` false, `is_admin` true). Дальше шаг 5.
4. Имя не совпало. Проверить каталог и при отказе остановиться:
   - в `AD_USER_FILTER` не ровно одно `{username}` — 503, `reason=ad_unavailable`, соединение с `AD_URL` не открывать;
   - `DirectoryUnavailable` — 503, `reason=ad_unavailable`;
   - `AmbiguousDirectory` — 503, `reason=ambiguous_directory`, тело ответа совпадает с телом недоступного каталога;
   - `InvalidCredentials` — 401, `reason=invalid_credentials`;
   Успех даёт `DirectoryUser`. Дальше шаг 5.
5. В одной транзакции: записать пользователя, создать каталог тома, вставить сессию, вызвать `audit.record` с `auth.login_succeeded`, зафиксировать транзакцию.
6. После фиксации поставить cookie и вернуть 204.

Неуспешный журнал коммитится своей короткой транзакцией до отправки ответа с ошибкой. Успешный журнал коммитится вместе с пользователем и сессией. Cookie ставится только после этого коммита.

Ошибка `ensure_volume` откатывает транзакцию успеха: нет новой сессии и нет cookie. Отдельный код контракта для этого отказа не вводится, приёмка его не проверяет. `VOLUMES_ROOT` в приёмке существует и доступен на запись.

### Ограничение перебора

Платформа не должна служить оракулом для перебора паролей и средством блокировки учётных записей AD. После разбора тела и до обращения к `break_glass` и к каталогу `service.login` вызывает `throttle.is_throttled`.

- Окно — 300 секунд, предел — 5 строк. Числа — константы модуля `app.auth.throttle`, переменных окружения для них нет.
- В счёт идут строки `auth.login_failed` с `details.reason=invalid_credentials` и тем же `details.username` без учёта регистра. Строки с другими причинами, в том числе с `reason=throttled`, в счёт не входят: поэтому окно скользит и непрерывные попытки не продлевают блокировку.
- Предел достигнут — ответ тот же, что на неверный пароль: HTTP 401, `unauthenticated`, сообщение о неверном пароле. Нового кода нет. Соединение с `AD_URL` не открывается, пароль не проверяется даже верный.
- Счёт идёт по имени, а не по адресу клиента: перебор с многих адресов упирается в тот же предел. Платформа блокирует только свой вход под этим именем, учётная запись AD служебными попытками не блокируется. Цена — тот, кто знает имя, может на 5 минут закрыть чужой платформенный вход; это принято.
- Аварийная учётная запись подчиняется тому же правилу.

### Каталог LDAPS

Библиотека `ldap3`. Оба соединения идут на `AD_URL`. Понижения до `ldap://` и StartTLS нет. Оба соединения создаются с `ldap3.Tls(validate=ssl.CERT_REQUIRED)`: цепочка сертификата сервера проверяется по хранилищу доверия образа `backend`, имя хоста из `AD_URL` сверяется с сертификатом. Значение `ldap3` по умолчанию, `CERT_NONE`, не допускается: при нём пароль пользователя отдаётся любому, кто подменил каталог. Корпоративный центр сертификации попадает в контейнер `api` через `AD_CA_FILE` в `.env`: путь на хосте к файлу PEM, compose монтирует его в `/certs/ad-ca.pem` и задаёт стандартную переменную OpenSSL `SSL_CERT_FILE`. Без `AD_CA_FILE` остаётся хранилище доверия образа. Переменную читает только compose, приложение её не получает. Сертификат, не прошедший проверку, — `DirectoryUnavailable`. Таймаут соединения и таймаут операции — 5 секунд. Ошибка сети, TLS, таймаута и служебного bind — `DirectoryUnavailable`.

Порядок внутри `directory.authenticate`:

1. Bind служебной учётной записи: пользователь `AD_BIND_DN`, пароль `AD_BIND_PASSWORD`, простой bind.
2. Поиск записи. База `AD_BASE_DN`, область subtree, предел размера 2. Атрибуты: `distinguishedName`, `objectGUID`, `displayName`. Фильтр — `AD_USER_FILTER`, где единственное `{username}` заменено на `ldap3.utils.conv.escape_filter_chars(username)`. Экранирование выполняется до подстановки, подстановка однократная.
3. Ноль записей — `InvalidCredentials`. Bind с паролем пользователя не выполняется. DN из имени пользователя не собирается.
4. Две записи или отказ каталога из-за предела выборки — `AmbiguousDirectory`. Bind с паролем пользователя не выполняется.
5. Одна запись — простой bind на `AD_URL` с DN этой записи и паролем запроса. Неуспешный bind — `InvalidCredentials`. Группы не читаются: после bind каталог больше не нужен.
6. `object_guid` считается так: сырые 16 байт `entry['objectGUID'].raw_values[0]`, затем `uuid.UUID(bytes_le=...)`. В строке и в пути тома — `str(uuid)` в нижнем регистре.
7. `display_name` — строка атрибута `displayName`. Если ldap3 отдал список, берётся первый элемент. Если атрибута нет или строка пустая, `display_name` равен `username`.

### Аварийный вход

Ветка начинается только из `break_glass.matches`. Соединения с `AD_URL` нет.

`BREAK_GLASS_ENABLED` включён только при точном значении `true`. `TRUE`, `True`, `1` и `false` выключены. При выключенном флаге `authenticate` возбуждает `BreakGlassDisabled` и хеш не проверяет. Верный пароль в этом состоянии даёт тот же HTTP 401, что и неверный пароль.

При включённом флаге библиотека `argon2-cffi` проверяет PHC-строку. Импорт модуля — `argon2`. Проверка: строка `BREAK_GLASS_PASSWORD_HASH` начинается с `$argon2id$`, затем `argon2.PasswordHasher().verify(hash, password)`. Любой другой тип PHC, в том числе `argon2i` и `argon2d`, — `InvalidCredentials` до вызова `verify`. Исключение библиотеки при неверном пароле — тоже `InvalidCredentials`.

Успех даёт локального администратора: `is_user` false, `is_admin` true, `ad_object_guid` NULL, `display_name` равен `username`.

### Пользователь, каталог тома, сессия

Пользователь AD записывается так: `INSERT` по `ad_object_guid`, при конфликте индекса `users_ad_object_guid_key` обновляются `username`, `display_name`, `is_user`, `is_admin`, `last_login_at`. Не обновляются `id`, `ad_object_guid`, `volume_path`, `created_at`. После записи применяется назначенная роль: непустой `ad_admin_override` даёт `is_user=true` и `is_admin`, равный этому значению.

Аварийная строка: в транзакции выбрать строку `ad_object_guid IS NULL` с `FOR UPDATE`. Если она есть, обновить `username`, `display_name`, `last_login_at`, `is_user=false`, `is_admin=true` и сохранить `id`, `volume_path`, `created_at`. Если её нет, вставить строку с новым UUID v4. Конфликт `users_break_glass_key` обрабатывается одним повтором выбора и обновления.

`volumes.ensure_volume` делает каталог по `volume_path`, если его ещё нет, и вызывает `chmod 0700`. Режим задаётся явно, маска процесса на итог не влияет. Существующий каталог не удаляется. Родительский `VOLUMES_ROOT` не создаётся. Повторный вход оставляет тот же путь: у AD он зависит от objectGUID, у аварийной строки — от её `id`.

`sessions.issue` пишет новую строку. `expires_at = created_at + SESSION_TTL_SECONDS` секунд, оба времени — `now()` одной транзакции базы. Флаги сессии копируются из результата входа и дальше из каталога не перечитываются.

### Выход

`DELETE /api/session` сначала проверяет заголовок. Затем `sessions.resolve`. Нет действующей сессии — 401 с сообщением `Требуется сессия.` Есть — `revoke`, `audit.record` с `auth.logout`, коммит, `clear_session`, 204.

### Файлы этапа

- `backend/pyproject.toml` — зависимости `ldap3` и `argon2-cffi`.
- `backend/app/audit.py` — модель `AuditEvent` и `record`.
- `backend/app/auth/models.py` — `User`, `Session`.
- `backend/app/auth/directory.py` — LDAPS.
- `backend/app/auth/break_glass.py` — argon2id.
- `backend/app/auth/volumes.py` — каталог `0700`.
- `backend/app/auth/users.py` — запись пользователя.
- `backend/app/auth/sessions.py` — выпуск, чтение, отзыв.
- `backend/app/auth/cookies.py` — `Set-Cookie`.
- `backend/app/auth/csrf.py` — заголовок и middleware.
- `backend/app/auth/throttle.py` — ограничение перебора.
- `backend/app/auth/service.py` — последовательность входа, выход, `me`.
- `backend/app/api/sessions.py` — три маршрута.
- `backend/migrations/versions/<rev>_access.py` — ревизия Alembic поверх головы каркаса. `upgrade` создаёт три таблицы, индексы и внешние ключи. `downgrade` удаляет `audit_events`, затем `sessions`, затем `users`.
- `backend/tests/test_access.py` — наблюдения критериев.

Каркасные файлы этапа 1 не переименовываются. Контракт не редактируется.

## Уточнения внутри контракта

1. **Журнал на этапе 2 и фраза «журнал на этапе 3».** §14 требует `auth.login_succeeded`, `auth.login_failed` и `auth.logout` в момент входа. §16 пункт 3 относит к этапу 3 профили и журнал. Таблица `audit_events` создаётся миграцией этапа 2, потому что события входа нельзя отложить. Этап 2 пишет только три действия `auth.*` через `audit.record`. Этап 3 добавляет в ту же таблицу события квот и открывает `GET /api/admin/audit`. Повторно таблицу не создаёт.
2. **Назначение профиля при первом входе.** §7 включает назначение профиля по умолчанию в итог первого входа. §16 отдаёт профили этапу 3, а начальный профиль описан в §8. Этап 2 создаёт строку `users` и пустой каталог и не создаёт таблицы профиля и строку назначения. После этапа 3 у уже созданных пользователей и у следующих входов назначение выполняет этап 3. До этого `GET /api/me` отдаёт действующую квоту заглушкой.
3. **Нули в `/api/me`.** §16 разрешает заглушку нулей вместо расчёта занятой квоты. Лимиты профиля на этом этапе тоже не считаются и не подменяются числами §8. Оба объекта, `limits` и `used`, заполнены числом 0. Имена полей `limits` остаются именами §8.
4. **objectGUID.** Идентификаторы платформы — UUID v4. `ad_object_guid` — это GUID Active Directory, сохранённый как UUID через `bytes_le`, чтобы строка совпала с обычной записью objectGUID и путь тома пережил смену `username`.
5. **Без групп.** Каталог только проверяет пароль. Членство в группах AD не запрашивается: групп платформы в контуре не заведено, а роль администратора назначает администратор кабинета.
6. **Один ответ на разные отказы пароля.** Неразобранное тело, неверный пароль, неизвестное имя, выключенная аварийная учётка и чужой тип PHC возвращают один и тот же 401 `unauthenticated`. Различие остаётся в `audit_events.details.reason`. Новый код для кривого тела не вводится.
7. **Несколько записей фильтра.** Больше одной записи даёт уже существующий 503 `ad_unavailable`. В журнале при этом `reason=ambiguous_directory`. Ноль записей даёт 401 и не проверяет пароль bind-ом пользователя.
8. **Фильтр.** В `AD_USER_FILTER` требуется ровно одна подстрока `{username}`. Иначе 503 до сетевого вызова.
9. **Аварийный флаг и имя.** Включено только точное `true`. Совпадение имени посимвольное. Пустой `BREAK_GLASS_USERNAME` не включает аварийную ветку ни для какого имени.
10. **Аварийная строка.** `is_user=false`, `is_admin=true`, `ad_object_guid` NULL, том в `VOLUMES_ROOT/<user_id>`. Это локальный администратор.
11. **Cookie и срок.** В cookie лежит только UUID сессии. `SESSION_SECRET` на этом этапе в сессию не входит. Срок абсолютный, от `created_at`, без продления.
12. **Повторный вход.** Вторая строка `users` не создаётся. Обновляются `username`, `display_name`, `last_login_at` и флаги строки пользователя. Прежние сессии сохраняют свои флаги до срока или отзыва. После смены имени старая сессия видит новое имя, потому что имя читается из `users`, а флаги — из `sessions`.
13. **Пустой `displayName`.** Подставляется `username`.
14. **Каталог тома.** Режим ровно `0700`, выставляется `chmod`. `VOLUMES_ROOT` уже существует.
15. **Черновик `d.md`.** Стек и коды этого этапа берутся из контракта и из решения Loom `platform/decision/auth-ad`: прямой bind по LDAPS, затем своя сессия в PostgreSQL, пароль AD не хранится. Черновик со стеком Go этап не задаёт.
16. **Простой bind.** Пароль AD проверяется простым bind ldap3 по DN найденной записи. Служебный bind только ищет запись.
17. **Проверка сертификата LDAPS.** `ldap3.Tls(validate=ssl.CERT_REQUIRED)`, имя хоста сверяется. Контракт требует LDAPS и не называет проверку; без неё LDAPS не защищает пароль.
18. **Пустые поля.** Пустые `username` и `password` — `invalid_body`, каталог не вызывается. Новый код ошибки не вводится.
19. **Ограничение перебора.** 5 неуспешных входов с `invalid_credentials` за 300 секунд закрывают вход под этим именем. Ответ — существующий 401 `unauthenticated`. В `reason` появляется значение `throttled`: это поле `details`, а не код контракта.

## Критерии приёмки

Каждый критерий — одно наблюдение: код ответа, тело, строка таблицы, каталог или файл. У критерия один итог. Проверка идёт в Linux-процессе API. Перед критерием таблицы этапа пусты, а `VOLUMES_ROOT` существует и пуст, если сам текст критерия не описывает предшествующий успешный вход. Режим каталога: `(st_mode & 0o777) == 0o700`. Соединения считаются на порту `AD_URL`.

E2-01. В `upgrade()` ревизии доступа создаётся таблица `users` с колонками `id` (`uuid`), `ad_object_guid` (`uuid`, NULL), `username` (`text`, NOT NULL), `display_name` (`text`, NOT NULL), `is_user` (`boolean`, NOT NULL), `is_admin` (`boolean`, NOT NULL), `volume_path` (`text`, NOT NULL), `created_at` (`timestamptz`, NOT NULL), `last_login_at` (`timestamptz`, NOT NULL). Колонки пароля в этой таблице нет.

E2-02. Тот же `upgrade()` создаёт таблицу `sessions` с колонками `id` (`uuid`), `user_id` (`uuid`, NOT NULL, внешний ключ на `users.id`), `is_user` (`boolean`, NOT NULL), `is_admin` (`boolean`, NOT NULL), `created_at` (`timestamptz`, NOT NULL), `expires_at` (`timestamptz`, NOT NULL), `revoked_at` (`timestamptz`, NULL).

E2-03. Тот же `upgrade()` создаёт таблицу `audit_events` с колонками `id` (`uuid`), `actor_id` (`uuid`, NULL, внешний ключ на `users.id`), `action` (`text`, NOT NULL), `object_type` (`text`, NOT NULL), `object_id` (`uuid`, NULL), `details` (`jsonb`, NOT NULL), `created_at` (`timestamptz`, NOT NULL).

E2-04. Тот же `upgrade()` создаёт таблицы только с именами `users`, `sessions` и `audit_events`.

E2-05. После миграции в `pg_indexes` у `users` есть уникальный индекс с условием `ad_object_guid IS NOT NULL` и уникальный индекс с условием `ad_object_guid IS NULL`.

E2-06. `backend/pyproject.toml` содержит зависимости `ldap3` и `argon2-cffi`.

E2-07. `backend/app/auth/directory.py` импортирует `ldap3` в начале файла и содержит `bytes_le`.

E2-08. `backend/app/auth/break_glass.py` импортирует `argon2` в начале файла.

E2-09. `backend/app/audit.py` определяет `record`. Вызовы `auth.login_succeeded`, `auth.login_failed` и `auth.logout` в коде этапа идут в `audit.record`.

E2-10. Вызов `audit.record` с верхним ключом `password` в `details` не добавляет строку в `audit_events`.

E2-11. В репозитории есть файлы `backend/app/audit.py`, `backend/app/auth/models.py`, `backend/app/auth/directory.py`, `backend/app/auth/break_glass.py`, `backend/app/auth/volumes.py`, `backend/app/auth/users.py`, `backend/app/auth/sessions.py`, `backend/app/auth/cookies.py`, `backend/app/auth/csrf.py`, `backend/app/auth/throttle.py`, `backend/app/auth/service.py`, `backend/app/api/sessions.py`, `backend/tests/test_access.py`.

E2-12. `POST /api/session` без `X-Requested-With`, с телом `{}` и закрытым портом `AD_URL` возвращает HTTP 403, `error.code` = `forbidden`, `error.message` = `Требуется заголовок X-Requested-With.`, `error.details` = `{}`. Принятых соединений на порту нет.

E2-13. `POST /api/session` с `X-Requested-With: Platform` и JSON-телом из двух строк возвращает HTTP 403, то же сообщение о заголовке и `error.details` = `{}`.

E2-14. `POST /api/session` с `X-Requested-With: platform ` (пробел в конце) возвращает HTTP 403 и сообщение о заголовке.

E2-15. `POST /api/session` с `X-Requested-With: platform`, телом `{}` и закрытым портом возвращает HTTP 401, `error.code` = `unauthenticated`, `error.message` = `Неверное имя или пароль.`, `error.details` = `{}`. Принятых соединений нет. В журнале `details` состоит из `reason` = `invalid_body` и `username` = `""`.

E2-16. `POST /api/session` с верным заголовком, телом `text/plain` `no` и закрытым портом возвращает HTTP 401, код `unauthenticated` и сообщение о неверном пароле. Принятых соединений нет.

E2-17. Верный заголовок и пароль, который bind пользователя отклоняет: HTTP 401, код `unauthenticated`, сообщение о неверном пароле, `error.details` = `{}`. Таблица `users` пуста. Cookie `platform_session` нет. Журнал: `action` = `auth.login_failed`, `actor_id` NULL, `object_type` = `user`, `object_id` NULL, `details.reason` = `invalid_credentials`, `details.username` равен отправленному имени. Текст `details` не содержит пароль запроса, не содержит `AD_BIND_PASSWORD` и не содержит значение `AD_USER_FILTER`.

E2-18. Имя не равно `BREAK_GLASS_USERNAME`, порт `AD_URL` закрыт, заголовок верный, обе поля тела — строки: HTTP 503, `error.code` = `ad_unavailable`, `error.message` = `Каталог Active Directory недоступен.`, `error.details` = `{}`. Cookie нет. В журнале `details.reason` = `ad_unavailable`.

E2-19. Каталог возвращает ноль записей: HTTP 401 и сообщение о неверном пароле. На тестовом сервере нет bind с паролем запроса. В журнале `details.reason` = `invalid_credentials`.

E2-20. Каталог возвращает две записи: HTTP 503 и сообщение о недоступном каталоге. Строки `sessions` нет. В журнале `details.reason` = `ambiguous_directory`. Bind с паролем запроса на тестовом сервере нет.

E2-21. Заголовок `X-Requested-With: platform`, JSON-тело из двух строк, `AD_USER_FILTER` равен `(sAMAccountName=alice)`, порт закрыт: HTTP 503 и код `ad_unavailable`. Принятых соединений нет. В журнале `details.reason` = `ad_unavailable`.

E2-22. Заголовок `X-Requested-With: platform`, JSON-тело из двух строк, `AD_USER_FILTER` равен `(&(sAMAccountName={username})(cn={username}))`, порт закрыт: HTTP 503 и код `ad_unavailable`. Принятых соединений нет.

E2-23. Имя `a)(objectClass=*` при фильтре с одним `{username}`: фильтр, принятый тестовым сервером, не содержит подстроку `(objectClass=*`.

E2-27. Успешный вход через AD при `TLS_MODE=off`: HTTP 204, тело пустое. `Set-Cookie` содержит имя `platform_session`, значение, равное каноническому нижнему регистру `sessions.id`, `HttpOnly`, `Path=/`, `SameSite=Lax`, `Max-Age`, равный десятичной записи `SESSION_TTL_SECONDS`. В этом заголовке нет `Secure` и нет `Domain`.

E2-28. Успешный вход при `TLS_MODE=on`: `Set-Cookie` содержит `Secure`.

E2-29. После успешного входа через AD разность `sessions.expires_at` и `sessions.created_at` равна `SESSION_TTL_SECONDS` секунд.

E2-30. После входа пользователя AD строка `users` одна. `ad_object_guid` равен нижнему регистру `str(uuid.UUID(bytes_le=<16 сырых байт objectGUID>))`. `volume_path` равен `{VOLUMES_ROOT}/{ad_object_guid}`. Каталог существует, пуст, режим `0700`.

E2-31. В записи каталога `displayName` = `Алиса`: `users.display_name` = `Алиса`.

E2-32. В записи каталога атрибута `displayName` нет: `users.display_name` равен отправленному `username`.

E2-33. `GET /api/me` с cookie входа через AD и без заголовка `X-Requested-With` возвращает HTTP 200. `is_user` = true, `is_admin` = false. `quota.limits` состоит из `max_apps`, `max_running_apps`, `cpu_millicores_per_app`, `memory_bytes_per_app`, `cpu_millicores_total`, `memory_bytes_total`, `disk_bytes`, `max_images`, `max_image_bytes`, каждое равно числу 0. `quota.used` состоит из `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`, каждое равно числу 0. Верхние ключи тела: `username`, `display_name`, `is_user`, `is_admin`, `quota`. У `quota` ключи `limits` и `used`.

E2-34. Администратор назначил вошедшему пользователю AD роль администратора. Следующий вход: `GET /api/me` возвращает `is_user` = true и `is_admin` = true.

E2-36. `GET /api/me` без cookie возвращает HTTP 401, `error.code` = `unauthenticated`, `error.message` = `Требуется сессия.`, `error.details` = `{}`.

E2-37. Cookie действующей сессии, у которой `expires_at` уже меньше `now()` базы: `GET /api/me` возвращает HTTP 401 и сообщение `Требуется сессия.`

E2-38. `GET /api/me` с действующей cookie и заголовком `X-Requested-With: no` возвращает HTTP 200.

E2-39. После успешного входа тестовый сервер каталога остановлен. `GET /api/me` с cookie этого входа возвращает HTTP 200.

E2-40. `DELETE /api/session` без заголовка при живой сессии возвращает HTTP 403 и сообщение о заголовке. `revoked_at` остаётся NULL.

E2-41. `DELETE /api/session` без заголовка и без cookie возвращает HTTP 403 и сообщение о заголовке.

E2-42. `DELETE /api/session` с `X-Requested-With: platform` и живой cookie возвращает HTTP 204 и пустое тело. `Set-Cookie` содержит `platform_session` и `Max-Age=0`. `revoked_at` заполнен. Журнал: `action` = `auth.logout`, `actor_id` = `users.id`, `object_type` = `session`, `object_id` = `sessions.id`, `details` состоит из ключа `username` со значением имени пользователя. Следующий `GET /api/me` с этим UUID возвращает HTTP 401 и сообщение `Требуется сессия.`

E2-43. `DELETE /api/session` с верным заголовком и без cookie возвращает HTTP 401 и сообщение `Требуется сессия.`

E2-44. `PUT /api/session` без заголовка возвращает HTTP 403 и сообщение о заголовке.

E2-45. `PUT /api/session` с `X-Requested-With: platform` возвращает HTTP 405.

E2-46. `BREAK_GLASS_ENABLED=false`, имя равно `BREAK_GLASS_USERNAME`, пароль совпадает с хешем `$argon2id$`, порт `AD_URL` закрыт: HTTP 401 и сообщение о неверном пароле. Строки `users` нет. Принятых соединений нет. Журнал: `details.reason` = `break_glass_disabled`, текст `details` не содержит пароль.

E2-47. `BREAK_GLASS_ENABLED=TRUE`, имя аварийной учётки и верный пароль, порт закрыт: HTTP 401 и сообщение о неверном пароле. Принятых соединений нет.

E2-48. `BREAK_GLASS_ENABLED=true`, имя равно `BREAK_GLASS_USERNAME`, хеш начинается с `$argon2id$` и подходит к паролю, порт закрыт: HTTP 204. Принятых соединений нет. `users.ad_object_guid` NULL, `is_user` = false, `is_admin` = true, `display_name` равен имени, `volume_path` = `{VOLUMES_ROOT}/{users.id}`, каталог пуст, режим `0700`.

E2-49. После успешного аварийного входа при `BREAK_GLASS_ENABLED=true` `GET /api/me` возвращает `is_user` = false и `is_admin` = true. Все девять чисел `quota.limits` и все семь чисел `quota.used` равны 0.

E2-50. `BREAK_GLASS_ENABLED=true` и неверный пароль аварийной учётки: HTTP 401, сообщение о неверном пароле, принятых соединений нет, строки `users` нет, `details.reason` = `invalid_credentials`.

E2-51. `BREAK_GLASS_ENABLED=true`, PHC-хеш типа `argon2i`, пароль от этого хеша: HTTP 401, сообщение о неверном пароле, принятых соединений нет.

E2-52. Второй успешный аварийный вход оставляет одну строку `users` с `ad_object_guid` NULL, тем же `id` и тем же `volume_path`.

E2-53. Имя отличается от `BREAK_GLASS_USERNAME` только регистром одной буквы, флаг равен `true`, порт закрыт: HTTP 503 и код `ad_unavailable`.

E2-56. Второй вход AD с тем же objectGUID, именем `alice2` и `displayName` `Алиса 2`: строка `users` одна, `id` прежний, `created_at` прежний, `volume_path` прежний, `username` = `alice2`, `display_name` = `Алиса 2`, `last_login_at` позже первого входа, строк `sessions` две.

E2-57. Первый вход под именем `alice`. Второй вход того же objectGUID идёт под именем `alice2`. `GET /api/me` со старой cookie возвращает `username` = `alice2`, `is_user` = true, `is_admin` = false.

E2-58. Первый вход дал `is_admin` = false. Администратор назначил роль администратора. Повторный вход того же objectGUID: строка `users` одна, у неё `is_user` = true и `is_admin` = true. `GET /api/me` новой cookie возвращает `is_admin` = true, со старой cookie — `is_admin` = false.

E2-59. Успешный вход пишет одну строку `auth.login_succeeded`: `actor_id` = `users.id`, `object_type` = `session`, `object_id` = `sessions.id`. Ключи `details` ровно `username`, `is_user`, `is_admin`. Текст `details` не содержит пароль запроса и не содержит значение `AD_USER_FILTER`.

E2-60. После успешного входа с паролем `pw-success-7f3a` и после неуспешного входа с паролем `pw-fail-7f3a` текстовое представление строк `users`, `sessions` и `audit_events` не содержит эти пароли и не содержит `AD_BIND_PASSWORD`.

E2-61. Успешный вход на тестовом сервере LDAPS оставляет такой порядок: простой bind `AD_BIND_DN` с `AD_BIND_PASSWORD` на `AD_URL`; поиск в базе `AD_BASE_DN` с областью subtree и фильтром, где единственный `{username}` заменён экранированным именем; простой bind DN найденной записи с паролем запроса на `AD_URL`. Поиска групп нет: `memberOf` не запрашивается.

E2-62. `GET /api/admin/audit` возвращает HTTP 404.

E2-63. В `information_schema.tables` нет отношения `quota_profiles`.

E2-64. `backend/app/auth/directory.py` содержит `CERT_REQUIRED` и не содержит `CERT_NONE`. Тестовый сервер LDAPS с сертификатом, которого нет в хранилище доверия, даёт HTTP 503, `error.code` = `ad_unavailable`, `details.reason` = `ad_unavailable`. Bind пользователя на нём не выполнялся.

E2-65. Верный заголовок, `username` непустой, `password` равен `""`, порт `AD_URL` закрыт: HTTP 401, сообщение о неверном пароле, принятых соединений нет. Журнал: `details.reason` = `invalid_body`, `details.username` равен отправленному имени. Тело с пустым `username` и непустым `password` даёт тот же ответ и `details.username` = `""`.

E2-66. Пять неуспешных входов с `invalid_credentials` и тем же `username` за последние 300 секунд, затем шестой вход с верным паролем: HTTP 401, сообщение о неверном пароле, принятых соединений на порту `AD_URL` нет, `sessions` не пополнилась. Журнал шестой попытки: `details.reason` = `throttled`. Вход под другим `username` в тот же момент проходит.

E2-67. Пять строк `invalid_credentials` и десять строк `throttled` для одного `username`, самая поздняя строка `invalid_credentials` старше 300 секунд: вход с верным паролем проходит, HTTP 204. Строки `throttled` окно не продлили.

E2-68. Аварийное имя: пять неуспешных входов с `invalid_credentials` и шестой с верным паролем при `BREAK_GLASS_ENABLED=true` дают HTTP 401 и `details.reason` = `throttled`.

E2-69. После миграции в `pg_indexes` есть `audit_events_login_failed_idx` с условием `action = 'auth.login_failed'`.

E2-70. В каталоге у записи нет `memberOf`. `authenticate` возвращает `DirectoryUser` с `dn`, `object_guid` и `display_name` записи. На порту `AD_URL` три шага: bind служебной учётной записи, поиск, bind пользователя. Поиска групп нет. В трассе нет пароля запроса, `AD_BIND_PASSWORD` и значения `AD_USER_FILTER`.

E2-71. В `memberOf` записи есть DN прежних групп платформы, в том числе группы администраторов, и DN вложенной группы. `authenticate` возвращает того же пользователя. Единственный поиск не запрашивает `memberOf`.

E2-72. Успешный вход через AD без всяких групп: HTTP 204. `GET /api/me` возвращает `is_user` = true, `is_admin` = false. В журнале одна строка `auth.login_succeeded` с `details` из `username`, `is_user: true`, `is_admin: false`.

@@STAGE2_RESULT@@

Ревизия Alembic применена. В базе есть `users`, `sessions` и `audit_events`. Таблиц профиля квот нет. Процесс API принимает три маршрута доступа. В `pyproject.toml` стоят `ldap3` и `argon2-cffi`.

Пользователь AD с именем `alice`, отображаемым именем `Алиса` и objectGUID `7c9e6679-7425-40de-944b-e07fc1f90ae7` входит через `POST /api/session` с заголовком `X-Requested-With: platform`. Сессия этого входа имеет `id` `3f1a0c2e-8b44-4d1a-9c55-0a6e2b7d4f18`. При `TLS_MODE=off` и `SESSION_TTL_SECONDS=3600` ответ 204, тело пустое, заголовок:

```text
Set-Cookie: platform_session=3f1a0c2e-8b44-4d1a-9c55-0a6e2b7d4f18; HttpOnly; Path=/; SameSite=Lax; Max-Age=3600
```

В cookie лежит `sessions.id`. Каталог тома называется objectGUID: `{VOLUMES_ROOT}/7c9e6679-7425-40de-944b-e07fc1f90ae7`, он пуст, режим `0700`. В журнале одна строка `auth.login_succeeded`.

`GET /api/me` без заголовка `X-Requested-With` возвращает:

```json
{
  "username": "alice",
  "display_name": "Алиса",
  "is_user": true,
  "is_admin": false,
  "quota": {
    "limits": {
      "max_apps": 0,
      "max_running_apps": 0,
      "cpu_millicores_per_app": 0,
      "memory_bytes_per_app": 0,
      "cpu_millicores_total": 0,
      "memory_bytes_total": 0,
      "disk_bytes": 0,
      "max_images": 0,
      "max_image_bytes": 0
    },
    "used": {
      "apps": 0,
      "running_apps": 0,
      "cpu_millicores": 0,
      "memory_bytes": 0,
      "disk_bytes": 0,
      "images": 0,
      "image_bytes": 0
    }
  }
}
```

Повторный вход с тем же objectGUID и новым именем обновляет `username`, `display_name` и `last_login_at`, сохраняет `id` и `volume_path` и добавляет вторую сессию. Старая cookie до срока продолжает открывать `GET /api/me` со старыми флагами.

Аварийный вход при `BREAK_GLASS_ENABLED=true` и верном хеше `$argon2id$` возвращает 204, не открывая `AD_URL`. Строка одна, `ad_object_guid` пуст, `is_admin` истинен, каталог — `{VOLUMES_ROOT}/{users.id}` с режимом `0700`. При `BREAK_GLASS_ENABLED=false` тот же пароль даёт 401 `unauthenticated`.

`DELETE /api/session` с заголовком ставит `revoked_at`, пишет `auth.logout` и гасит cookie. Следующий `GET /api/me` с этим UUID — 401.

## Противоречия контракту

Нет. Напряжение §7 (назначение профиля при первом входе) с §16 (профили на этапе 3) и фразы «журнал на этапе 3» с событиями входа закрыты уточнениями 1–3. Имена, коды и запреты контракта не изменены.


# Этап 3. Квоты и журнал

Документ фиксирует реализацию границы этапа 3 из раздела 16 контракта. Имена, коды и запреты файла `docs/00-locked-contract.md` не меняются. Пространство Loom `col-dump-platform` по числам профиля `default` и коду `quota_shrink_rejected` с этим файлом совпадает.

## Назначение

Этап даёт администратору профили квот, персональные переопределения и журнал событий квот. Действующий предел считается при чтении. Пользователь в `GET /api/me` видит реальные пределы и фактический размер своего каталога.

Начальный профиль один: `default`, `is_default=true`, числа раздела 8:

| Поле | Значение |
| --- | ---: |
| `max_apps` | 5 |
| `max_running_apps` | 3 |
| `cpu_millicores_per_app` | 1000 |
| `memory_bytes_per_app` | 1073741824 |
| `cpu_millicores_total` | 2000 |
| `memory_bytes_total` | 2147483648 |
| `disk_bytes` | 10737418240 |
| `max_images` | 10 |
| `max_image_bytes` | 2147483648 |

## Что этап не делает

- Не запускает контейнеры и не загружает образы.
- Не вызывает `xfs_quota`. Обработчик задачи `quota.apply` описывает этап 5. Здесь задача только появляется в таблице `jobs` и остаётся `pending`.
- Не создаёт таблицу `audit_events`. Её создаёт этап 2. События `quota.*` пишутся вызовом `audit.record`.
- Не проверяет `max_apps`, `max_running_apps`, суммарные CPU и память, `max_images` и `max_image_bytes` на создании приложений и загрузке образов. Эти проверки остаются этапам 4 и 5. Они вызывают `effective_limits`.
- Не регистрирует маршруты `/api/admin/apps`, `/api/admin/images` и пользовательские маршруты, меняющие лимиты.
- Не рисует экраны кабинета и админки.
- Не разбирает очередь в `app.worker`. Воркер этапа 1 по-прежнему только ждёт остановки процесса.

## Элементы и их функциональность

### Профиль `quota_profiles`

Одна строка — один профиль. Ровно одна строка имеет `is_default=true`. Начальная строка называется `default`.

| Колонка | Смысл |
| --- | --- |
| `id` | UUID v4, первичный ключ |
| `name` | Уникальное имя, 1–64 символа, шаблон `^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$` |
| `is_default` | Булево. Истина ровно у одной строки |
| девять числовых полей раздела 8 | `BIGINT NOT NULL`, каждое больше 0 |
| `created_at`, `updated_at` | `timestamptz` UTC |

Частичный уникальный индекс `quota_profiles_one_default` по `is_default` при условии `is_default`. Вторая истина в базу не записывается.

Маршрута удаления профиля нет. Удалить единственный профиль нельзя, потому что удаление не зарегистрировано.

### Переопределение `user_quota_overrides`

Одна строка на пользователя. Первичный ключ `user_id` ссылается на `users.id`. Все девять числовых полей имеют тип `BIGINT` и допускают `NULL`. `NULL` означает «взять из профиля». Значение не `NULL` хранится только если оно целое и больше 0.

Отсутствующая строка равнозначна строке, в которой все девять полей равны `NULL`.

### Назначение профиля

Колонка `users.quota_profile_id` — `UUID NOT NULL`, внешний ключ на `quota_profiles.id` с `ON DELETE RESTRICT`. Пользователь всегда указывает на один профиль. Вычисленный предел в отдельную таблицу и в отдельные колонки не пишется.

Колонка `users.xfs_project_id` — `INTEGER NOT NULL UNIQUE`, значение берётся из последовательности `users_xfs_project_id_seq` (старт 1000) при вставке строки. Это номер проекта XFS для этапа 5. Он выдаётся один раз и не меняется. Хэш из UUID для этого не годится: у двух пользователей он может совпасть, и их квоты молча склеились бы. В API колонка не отдаётся.

`assign_default_profile(db, user_id, *, audit)` записывает в `quota_profile_id` идентификатор профиля с `is_default=true` и ставит задачу `quota.apply` с `disk_bytes` этого профиля. При `audit=True` она пишет событие `quota.assigned` (раздел «Журнал»). Вход вызывает её с `audit=True`, миграция этапа — с `audit=False`: назначение уже существующим пользователям не действие человека. Сравнение с размером каталога здесь не выполняется: первое назначение требует контракт, каталог в этот момент пустой.

Колонки `users.is_user` и `users.is_admin` созданы этапом 2 и хранят роли на момент последнего успешного входа. Их читает карточка администратора. Допуск к `/api/admin` читает флаги текущей сессии, а не эти колонки.

### `effective_limits(user)`

Функция в `app.quotas.effective`. Аргумент — строка `users`. Результат — девять целых чисел. Для каждого имени поле переопределения даёт число, если строка переопределения есть и поле не `NULL`. Иначе число берётся из назначенного профиля. Функция ничего не записывает. Следующее чтение видит уже изменённые колонки профиля или переопределения.

### Размер каталога

`volume_path(user)` строит путь раздела 7. Если `ad_object_guid` задан, путь `VOLUMES_ROOT/<uuid в каноническом виде: шестнадцатеричные цифры в нижнем регистре и дефисы>`. Если `ad_object_guid` пуст, путь `VOLUMES_ROOT/<user.id в том же виде>`. Это путь аварийной учётной записи.

`directory_size(path)` возвращает целое число байт:

1. Нет пути, путь не каталог — результат 0.
2. Обход идёт без следования по символическим ссылкам.
3. В сумму входят только обычные файлы, размер берётся через `lstat`.
4. Каталоги, символические ссылки и файлы вне этого дерева в сумму не входят.

Функция не читает `QUOTA_ENFORCEMENT` и не вызывает `xfs_quota`. Режимы `stat` и `xfs` на этом этапе дают один и тот же размер.

Известные границы. `directory_size` считает логический размер файлов, а XFS считает занятые блоки: у sparse-файлов и у каталогов из множества мелких файлов числа расходятся. Для режима `stat` (разработка) это допустимо; для `xfs` администратор задаёт диск с запасом. Блочный учёт и кэш занятого объёма в эту версию не входят. Обход каталога синхронный: обработчики, которые его вызывают (`GET /api/me`, `GET /api/admin/users`, `GET /api/admin/users/{id}`, `PUT` квоты), исполняются в пуле потоков и не блокируют цикл событий API.

### `GET /api/me`

Ответ сохраняет имя, отображаемое имя и флаги ролей и отдаёт действующую квоту:

```json
{
  "username": "<users.username>",
  "display_name": "<users.display_name>",
  "is_user": true,
  "is_admin": false,
  "quota": {
    "limits": {
      "max_apps": 5,
      "max_running_apps": 3,
      "cpu_millicores_per_app": 1000,
      "memory_bytes_per_app": 1073741824,
      "cpu_millicores_total": 2000,
      "memory_bytes_total": 2147483648,
      "disk_bytes": 10737418240,
      "max_images": 10,
      "max_image_bytes": 2147483648
    },
    "used": {
      "apps": 0,
      "running_apps": 0,
      "cpu_millicores": 0,
      "memory_bytes": 0,
      "disk_bytes": 0,
      "images": 0,
      "image_bytes": 0
    }
  }
}
```

`quota.limits` — результат `effective_limits(user)`. В `quota.used` ровно семь ключей: `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`. На этом этапе `disk_bytes` равен `directory_size(volume_path(user))`, остальные шесть равны 0: запрос к ещё не созданным таблицам образов и приложений не выполняется. Этап 4 заполняет `images` и `image_bytes`. Этап 5 заполняет `apps`, `running_apps`, `cpu_millicores` и `memory_bytes`.

Верхний ключ ответа — `username`, он равен колонке `username`. Ключа `name` в теле нет. Рядом стоят `display_name`, `is_user` и `is_admin`. Флаги берутся из текущей сессии. Занятый объём лежит в `quota.used`.

### Административные маршруты квот

Все пути под `/api/admin` проходят один слой `admin_gate` до выбора обработчика:

1. Нет пригодной сессии этапа 2 — `401` `unauthenticated`.
2. У сессии `is_admin` ложно — `403` `forbidden`. Это любой путь под `/api/admin`, включая ещё не реализованные.
3. Метод `POST`, `PUT`, `PATCH` или `DELETE`, а заголовок `X-Requested-With` не равен строке `platform` — `403` `forbidden`.
4. Дальше работает зарегистрированный обработчик. Совпадения нет — `404` `not_found` в конверте ошибки.

`GET` заголовок `X-Requested-With` не требует.

| Метод и путь | Успех | Что делает |
| --- | --- | --- |
| `GET /api/admin/quota-profiles` | 200 | Список профилей по `name`, затем `id` |
| `POST /api/admin/quota-profiles` | 201 | Создаёт профиль с `is_default=false` |
| `PATCH /api/admin/quota-profiles/{id}` | 200 | Меняет присланные `name` и числа |
| `POST /api/admin/quota-profiles/{id}/default` | 200 | Делает этот профиль единственным профилем по умолчанию |
| `GET /api/admin/users` | 200 | Все пользователи по `username`, затем `id` |
| `GET /api/admin/users/{id}` | 200 | Профиль, переопределения, пределы, занятый диск |
| `PUT /api/admin/users/{id}/quota` | 200 | `profile_id` и `overrides` со всеми девятью ключами |
| `GET /api/admin/audit` | 200 | Журнал, новее сверху, по `limit` строк (по умолчанию 50) |

`GET /api/admin/users` и `GET /api/admin/users/{id}` отдают `username`. Ключа `name` в этих телах нет.

Формы ответов. Они общие для всех этапов: экраны этапа 8 читают именно их. Списки отвечают объектом `{"items": [...]}`.

- Профиль (список `GET /api/admin/quota-profiles`; один объект в ответах `POST`, `PATCH` и `.../default`): `id`, `name`, `is_default` и девять чисел профиля. Других ключей нет.
- Пользователь в списке `GET /api/admin/users`: `id`, `username`, `display_name`, `is_user`, `is_admin`, `profile_id`, `profile_name`, `overrides` (девять ключей, `null` допустим), `disk_bytes_used`.
- Карточка `GET /api/admin/users/{id}`: те же ключи плюс `limits` (девять действующих чисел) и `used` с единственным ключом `disk_bytes`. `disk_bytes_used` и `used.disk_bytes` — одно число, размер каталога пользователя.
- Журнал `GET /api/admin/audit`: `{"items": [...], "total": <целое>}`; элемент описан ниже.

Тело `PUT /api/admin/users/{id}/quota`:

```json
{
  "profile_id": "<uuid>",
  "overrides": {
    "max_apps": 8,
    "max_running_apps": null,
    "cpu_millicores_per_app": null,
    "memory_bytes_per_app": null,
    "cpu_millicores_total": null,
    "memory_bytes_total": null,
    "disk_bytes": null,
    "max_images": null,
    "max_image_bytes": null
  }
}
```

Тело обязано содержать `profile_id` и объект `overrides` со всеми девятью ключами. JSON `null` записывает `NULL` и означает «взять из профиля». Пропущенный `profile_id`, пропущенный `overrides` или пропущенный ключ внутри `overrides` даёт `422` `validation_error`, колонки не меняются. Чужой ключ отвергается.

Новый `disk_bytes` для проверки сжатия — действующий предел после применения всего тела. Он меньше размера каталога — ответ `409` `quota_shrink_rejected`, прежние `quota_profile_id` и все девять колонок переопределения остаются, журнал назначения и задача не пишутся.

Успешная смена действующего `disk_bytes` этого пользователя ставит задачу `quota.apply`.

Правка `disk_bytes` самого профиля применяет ту же проверку к каждому пользователю, который наследует диск профиля: назначен этот профиль и переопределение `disk_bytes` равно `NULL` или строки переопределения нет. Хотя бы один такой каталог больше нового числа — весь `PATCH` отвечает `409`, строка профиля остаётся прежней. Проверка проходит и число реально изменилось — задача ставится каждому такому пользователю. Пользователь со своим непустым `disk_bytes` от этой правки задачу не получает.

В `details` отказа `quota_shrink_rejected` лежат целые `disk_bytes_used` и `disk_bytes_requested`. Ключей `used_bytes` и `disk_bytes` в `details` нет. Если каталогов больше нового предела несколько, `disk_bytes_used` равен размеру каталога пользователя с наименьшим `id` в лексикографическом порядке канонической строки UUID. Ни один из этих пользователей не обновляется.

### Таблица `jobs`

Единственное определение очереди контракта для всех этапов. Таблицу создаёт миграция этого этапа. Этапы 4–6 пользуются ею и свои таблицы очереди не создают. Соседний текст этапов 4–6 о составе столбцов этим разделом заменён.

| Колонка | Тип | Смысл |
| --- | --- | --- |
| `id` | `uuid` | PK, UUID v4 |
| `kind` | `text` NOT NULL | Один из девяти видов контракта: `image.publish`, `app.start`, `app.stop`, `app.restart`, `app.replace_image`, `app.delete`, `image.delete`, `quota.apply`, `nginx.reload`. CHECK удерживает список |
| `status` | `text` NOT NULL | `pending`, `running`, `succeeded`, `failed`. CHECK удерживает список |
| `attempts` | `integer` NOT NULL, по умолчанию 0 | Число захватов |
| `last_error` | `text` NULL | Текст последней ошибки, до 4000 символов |
| `object_id` | `uuid` NULL | Объект задачи: приложение у `app.*`, образ у `image.*`, пользователь у `quota.apply`. У `nginx.reload` NULL: объект один на платформу |
| `payload` | `jsonb` NOT NULL, по умолчанию `{}` | Параметры. `quota.apply`: ровно `user_id` и `disk_bytes`. `app.*`: `actor_id` и `via` (`owner`, `admin`, `supervisor`). `image.*`: `actor_id` и `audit_action` |
| `run_after` | `timestamptz` NULL | Захват не берёт задачу раньше этого момента |
| `created_at`, `updated_at`, `started_at`, `finished_at` | `timestamptz` | UTC; `started_at` и `finished_at` — NULL до события |

Колонок `app_id`, `image_id`, `actor_id` и `audit_action` нет: объект любой задачи лежит в `object_id`, остальное — в `payload`.

Индексы:

- `jobs_one_active` — уникальный по (`kind`, `object_id`) среди строк `pending` и `running` при `object_id IS NOT NULL`;
- `jobs_claim_idx` — по (`created_at`, `id`) при `status = 'pending'`: под запрос захвата этапа 5.

Индекс «одна активная `nginx.reload`» создаёт этап 6: у этой задачи `object_id` пуст, а NULL уникальный индекс различает.

Строки `succeeded` и `failed` старше 30 суток удаляет уборщик воркера (этап 5).

### Задача `quota.apply`

Этот этап вставляет строку `quota.apply`. Обработчик строку не исполняет.

| Колонка | Значение при постановке |
| --- | --- |
| `id` | UUID v4 |
| `kind` | `quota.apply` |
| `object_id` | `user_id` пользователя |
| `status` | `pending` |
| `attempts` | 0 |
| `last_error` | `NULL` |
| `payload` | JSON-объект ровно с ключами `user_id` и `disk_bytes` |
| `run_after` | `NULL` |
| `created_at`, `updated_at` | `timestamptz` UTC |

`payload.user_id` — каноническая строка UUID. `payload.disk_bytes` — целое число действующего предела. Других ключей в объекте нет. Колонка `status` принимает только `pending`, `running`, `succeeded`, `failed`.

Активная задача — строка со статусом `pending` или `running`. Индекс `jobs_one_active` уникален по паре (`kind`, `object_id`) среди активных строк. Повторная постановка тому же пользователю вторую активную строку не создаёт: у существующей активной строки заменяется `payload`, статус и `attempts` остаются. Строки `succeeded` и `failed` активными не являются и новую `pending` не блокируют.

`enqueue_quota_apply(user_id, disk_bytes)` — единственное место записи этой задачи.

### Журнал

`audit.record(db, *, actor_id, action, object_type, object_id, details)` этапа 2 пишет строку в уже существующую `audit_events`. Время проставляет функция записи. Пароль и содержимое архива в `details` не кладутся. У событий квот ключа `password` нет.

| Событие | Когда | `object_type` | `object_id` |
| --- | --- | --- | --- |
| `quota.profile_created` | успешный `POST` профиля | `quota_profile` | id нового профиля |
| `quota.profile_updated` | успешный `PATCH`; каждый профиль, у которого в смене умолчания изменился `is_default` | `quota_profile` | id этого профиля |
| `quota.assigned` | каждый успешный `PUT` квоты пользователя; первое назначение профиля по умолчанию при создании строки `users` | `user` | id пользователя |

`actor_id` — id администратора текущей сессии. `details` созданного и изменённого профиля содержит `name`, `is_default` и девять чисел. `details` назначения содержит `profile_id`, `overrides` (девять ключей, `null` допустим) и `limits` (девять действующих чисел). У первого назначения при входе `actor_id` — id самого пользователя, все девять ключей `overrides` равны `null` и есть ключ `automatic=true`. У `PUT` ключа `automatic` нет.

Смена умолчания, которая не двигает флаги, новую строку журнала не пишет. Отказы `409`, `422`, `403` и `404` события квот не пишут.

`GET /api/admin/audit` принимает параметры `offset` и `limit`. Пропущенный `offset` равен 0, пропущенный `limit` равен 50. `offset` меньше 0 или не целое даёт `422` `validation_error` и `details.fields.offset=invalid`. `limit` не целое или вне 1–200 даёт `422` и `details.fields.limit=invalid`. Любой другой параметр запроса даёт `422` и `details.fields.<имя>=unexpected`. Порядок — `created_at` по убыванию, затем `id` по убыванию. Ответ:

```json
{
  "items": [
    {
      "id": "<uuid>",
      "created_at": "2026-12-01T00:00:00Z",
      "actor_id": "<uuid>",
      "actor_username": "<username>",
      "action": "quota.profile_created",
      "object_type": "quota_profile",
      "object_id": "<uuid>",
      "details": {}
    }
  ],
  "total": 1
}
```

`created_at` сериализуется в UTC с точностью до секунды и суффиксом `Z`. У событий квот `actor_id` и `object_id` заполнены. Пустой `actor_id` бывает только у строки, которую этап 2 записал без актёра. `actor_username` — `users.username` актёра, у такой строки `null`.

## Реализация

Файлы этапа:

- `backend/app/quotas/models.py` — `QuotaProfile`, `UserQuotaOverride`, `Job`
- `backend/app/quotas/effective.py` — `effective_limits(user)`
- `backend/app/quotas/directory_size.py` — `directory_size(path)`
- `backend/app/quotas/paths.py` — `volume_path(user)`
- `backend/app/quotas/jobs.py` — `enqueue_quota_apply(user_id, disk_bytes)`
- `backend/app/quotas/service.py` — `default_profile`, `assign_default_profile`, `create_profile`, `update_profile`, `set_default_profile`, `set_user_quota`, `quota_view`
- `backend/app/quotas/schemas.py` — тела и ответы, лишние поля запрещены
- `backend/app/api/admin_gate.py` — слой `/api/admin`
- `backend/app/api/admin_quotas.py` — обработчики таблицы маршрутов
- `backend/migrations/versions/03_quotas.py` — ревизия после ревизии этапа 2
- `backend/tests/test_quotas.py` — критерии ниже

`app.audit.record` и таблица `audit_events` остаются определением этапа 2. Обработчик `GET /api/me` остаётся у этапа 2 и подставляет `quota_view(user)` вместо нулевого объекта той же формы.

Миграция `03_quotas` в одной транзакции:

1. Создаёт `quota_profiles`, `user_quota_overrides`, `jobs` (схема выше) и последовательность `users_xfs_project_id_seq` со стартом 1000. `CREATE TABLE audit_events` в ней нет.
2. Вставляет профиль `default` с `is_default=true` и числами таблицы выше.
3. Добавляет `users.quota_profile_id` (сначала допускает пустое значение) и `users.xfs_project_id` (`INTEGER`, `DEFAULT nextval('users_xfs_project_id_seq')`, `UNIQUE`, `NOT NULL`: существующие строки получают значения из последовательности). Колонки `users.is_user` и `users.is_admin` уже созданы ревизией этапа 2 и здесь не добавляются.
4. Для каждой уже существующей строки `users` вызывает `assign_default_profile(..., audit=False)`.
5. Ставит `users.quota_profile_id` в `NOT NULL`.

Успешный вход этапа 2 уже записывает `users.is_user` и `users.is_admin` из флагов сессии. Создание новой строки `users` в той же транзакции вызывает `assign_default_profile(..., audit=True)` после вставки. Вставка передаёт `quota_profile_id` профиля по умолчанию, чтобы ограничение `NOT NULL` выполнялось; `xfs_project_id` вставка получает из значения по умолчанию.

### Создание профиля

`POST` принимает `name` и все девять чисел. Поля `is_default` в теле нет. Профиль сохраняется с `is_default=false`. Повтор `name` — `409` `conflict`, новая строка не появляется.

### Смена профиля по умолчанию

Одна транзакция:

1. `SELECT` всех `quota_profiles` с блокировкой строк.
2. Нет строки с этим `id` — откат и `404` `not_found`.
3. Эта строка уже единственная с `is_default=true` — фиксация без изменений и без журнала, ответ `200`.
4. Иначе один оператор `UPDATE` выставляет `is_default` истинным только у целевого `id`. Прежняя истина становится ложью в том же операторе.
5. `audit.record` для профиля, который потерял флаг, и для профиля, который его получил.
6. Фиксация транзакции.

После фиксации истинный флаг ровно один, и это целевой профиль.

### `PUT` квоты пользователя

Одна транзакция, строка пользователя и его переопределение заблокированы:

1. Нет пользователя — `404` `not_found`.
2. Присланный `profile_id` не найден — `404` `not_found`.
3. Собрать новый `profile_id` и новые девять колонок переопределения.
4. Посчитать прежний и новый действующий `disk_bytes` тем же правилом, что `effective_limits`.
5. `used = directory_size(volume_path(user))`.
6. Новый `disk_bytes` меньше `used` — откат. Ответ `409`. Тело:

```json
{
  "error": {
    "code": "quota_shrink_rejected",
    "message": "Новый дисковый предел меньше занятого места",
    "details": {
      "disk_bytes_used": 100,
      "disk_bytes_requested": 99
    }
  }
}
```

7. Иначе записать профиль и переопределения, вызвать `audit.record` с действием `quota.assigned`.
8. Если новый действующий `disk_bytes` не равен прежнему — `enqueue_quota_apply(user_id, новый disk_bytes)`.
9. Зафиксировать транзакцию и вернуть `200` с `profile_id`, `overrides` и `limits`.

Равенство нового предела и занятого размера сжатием не является: запрос выполняется.

### Правка профиля

`PATCH` без единого поля — `422`. `is_default` в теле — `422`, строка не меняется. Неизвестный `id` — `404`. Смена `disk_bytes` проверяет наследников диска, как описано выше, до записи. Отказ оставляет прежние числа профиля. Успех пишет один `quota.profile_updated`. Задачи наследникам ставятся в той же транзакции, только если действующий диск наследника изменился.

### Числа

Проверяются до записи. Невыполненное условие даёт `422` и код `validation_error`. В базу частичный набор полей при ошибке не попадает.

| Условие | `details.fields.<имя>` |
| --- | --- |
| Нет обязательного поля при создании | `required` |
| Число не целое | `must_be_integer` |
| Целое меньше или равно 0 | `must_be_positive` |
| Целое больше 9223372036854775807 | `out_of_range` |
| Прислан `is_default` или неизвестный ключ | `unexpected` |
| Пустое тело `PATCH` | `empty` |
| В `PUT` нет `profile_id` или нет ключа в `overrides` | `required` |
| `name` не подходит шаблону, `profile_id` равен `null` | `invalid` |

Конверт тот же, что в разделе 13:

```json
{
  "error": {
    "code": "validation_error",
    "message": "Проверьте поля квоты",
    "details": {
      "fields": {
        "max_apps": "must_be_positive"
      }
    }
  }
}
```

Остальные сообщения этого этапа:

| Код | HTTP | `message` |
| --- | ---: | --- |
| `unauthenticated` | 401 | `Требуется вход` |
| `forbidden` | 403 | `Недостаточно прав` |
| `not_found` | 404 | `Не найдено` |
| `conflict` | 409 | `Имя профиля уже занято` |
| `quota_shrink_rejected` | 409 | `Новый дисковый предел меньше занятого места` |
| `validation_error` | 422 | `Проверьте поля квоты` |

У `401`, `403`, `404` и `409 conflict` объект `details` пустой. У отказа сжатия в `details` ровно два целых: `disk_bytes_used` и `disk_bytes_requested`. Ключей `used_bytes` и `disk_bytes` там нет.

## Уточнения внутри контракта

Контракт не называет JSON-ключи, колонку имени профиля, таблицу очереди по этапам и код ошибки проверки полей. Ниже эти пробелы закрыты. Список кодов раздела 13 этим документом не переписывается.

1. Кода `validation_error` в разделе 13 нет. Этап использует его для чисел и формы тела. HTTP `422`. Конверт тот же: `error.code`, `error.message`, `error.details`. В файл контракта код не добавляется.
2. Девять чисел профиля и любое непустое переопределение — целые больше 0. Ноль и отрицательное число не означают «взять из профиля»: это делает только `NULL`.
3. Тело `PUT /api/admin/users/{id}/quota` обязано содержать `profile_id` и `overrides` со всеми девятью ключами. `null` в ключе означает «взять из профиля». Пропущенный ключ даёт `422` `validation_error`, колонки не меняются.
4. Сравниваемый новый `disk_bytes` — действующий предел после применения запроса. Отказ откатывает весь запрос: и профиль, и переопределения.
5. Та же проверка сжатия выполняется при смене `disk_bytes` профиля для пользователей, наследующих диск этого профиля.
6. `quota.apply` ставится при первом `assign_default_profile` и при каждой зафиксированной смене действующего `disk_bytes` пользователя. `payload` содержит ровно `user_id` и `disk_bytes`. Вызов `xfs_quota` в этот этап не входит.
7. Таблицу `jobs` создаёт миграция этапа 3. Этап 1 бизнес-таблиц не создаёт, а постановка задачи начинается здесь. Вторая таблица `jobs` не создаётся. Пара активной задачи — `kind` и `object_id`. Для `quota.apply` объект — пользователь, не приложение.
8. `GET /api/me` содержит `username`, `display_name`, `is_user`, `is_admin` и объект `quota` с `limits` и `used`. Ключа `name` в этом теле нет. В `used` ровно семь ключей: `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`. Предел одного образа остаётся `limits.max_image_bytes`.
9. На этапе 3 `used.disk_bytes` считает `directory_size` в обоих значениях `QUOTA_ENFORCEMENT`. Остальные шесть ключей `used` равны 0. Этап 4 заполняет `images` и `image_bytes`, этап 5 — `apps`, `running_apps`, `cpu_millicores` и `memory_bytes`.
10. У профиля есть уникальное `name`. Начальное значение — `default`. Повтор имени — `409` `conflict`, этот код в разделе 13 уже есть.
11. Удаление профиля не регистрируется. Администратор, отправивший `DELETE`, получает `404` `not_found`. Строка остаётся.
12. Смена умолчания пишет `quota.profile_updated` на каждый профиль, чей `is_default` изменился. Отдельного действия для флага контракт не задаёт.
13. `GET /api/admin/audit` отдаёт страницы: `limit` (1–200, по умолчанию 50) и `offset`. Фильтра действия нет. Экран этапа 8 всегда просит `limit=50`.
14. В `details` отказа сжатия лежат целые `disk_bytes_used` и `disk_bytes_requested`. Ключей `used_bytes` и `disk_bytes` в `details` нет.
15. Роли на карточке администратора читаются из `users.is_user` и `users.is_admin`, записанных при последнем успешном входе. Допуск читает `is_admin` сессии.
16. Сессия с `is_admin=false` получает `403` `forbidden` на любом пути под `/api/admin`.
17. Очередь `jobs` определена один раз, здесь. Этапы 4–6 ссылаются на это определение; `object_id` заменяет `app_id` и `image_id`, `payload` хранит `actor_id`, `audit_action`, `via`. Так миграции четырёх этапов не создают таблицу четыре раза.
18. Колонки `users.is_user` и `users.is_admin` созданы этапом 2, миграция этого этапа их не добавляет.
19. Первое назначение профиля при входе пишет `quota.assigned` (актёр — сам пользователь, `details.automatic=true`). Так сквозная приёмка S-01 видит назначение в журнале. Назначение существующим пользователям в миграции журнал не пишет.
20. Номер проекта XFS — столбец из последовательности, а не функция от UUID.
21. Формы ответов администратора (`{"items": [...]}`, `actor_username`, `disk_bytes_used`, `limit`) заданы здесь, потому что их читает этап 8; раньше этапы расходились в именах.

## Критерии приёмки

Каждый критерий имеет один наблюдаемый исход. Проверка — тест `backend/tests/test_quotas.py` на базе и каталоге тома. Контейнер приложения не запускается, образ не загружается.

**E3-01.** После миграции этапа 3 в `quota_profiles` одна строка: `name=default`, `is_default=true`, числа равны таблице назначения. Других строк нет.

**E3-02.** На ревизии этапа 2 в `audit_events` есть строка `auth.login_succeeded`. После миграции этапа 3 эта строка на месте, её `id` прежний. Вызов `audit.record` с действием `quota.profile_created` добавляет вторую строку в ту же таблицу.

**E3-03.** В `information_schema` все девять числовых колонок `user_quota_overrides` допускают `NULL`. У пользователя на профиле `default` колонка `max_apps` переопределения равна 9, остальные восемь колонок равны `NULL`. `effective_limits` возвращает `max_apps=9` и `disk_bytes=10737418240`. После присвоения этой колонке `NULL` следующее чтение возвращает `max_apps=5`. Затем `max_apps` профиля меняется с 5 на 6 при том же `NULL` в переопределении, и следующее чтение возвращает 6.

**E3-04.** `QUOTA_ENFORCEMENT=stat`. В каталоге AD-пользователя лежат обычные файлы `nested/a` на 40 байт и `nested/b` на 60 байт, символическая ссылка на файл в 1000 байт и соседний файл вне каталога на 500 байт. `GET /api/me` этого пользователя возвращает `200`. В теле есть `username`, ключа `name` нет, рядом есть `display_name`, `is_user`, `is_admin`. `quota.limits` совпадает с профилем `default`. `quota.used.apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `images` и `image_bytes` равны 0. `quota.used.disk_bytes` равен 100. `used.image_bytes` равен 0.

**E3-05.** У пользователя `ad_object_guid` пуст. Файл в 50 байт лежит в `VOLUMES_ROOT/<user.id>/f.bin`. `GET /api/me` возвращает `quota.used.disk_bytes=50`.

**E3-06.** Каталога `volume_path` нет. `GET /api/me` возвращает `quota.used.disk_bytes=0` и `200`.

**E3-07.** Сессия с `is_admin=false` получает `403` и тело `{"error":{"code":"forbidden","message":"Недостаточно прав","details":{}}}` на `GET /api/admin/quota-profiles`, `GET /api/admin/apps`, `GET /api/admin/audit`, `GET /api/admin/missing` и `DELETE /api/admin/quota-profiles/{id}`.

**E3-08.** Запрос без сессии на `GET /api/admin/quota-profiles` получает `401` и тело `{"error":{"code":"unauthenticated","message":"Требуется вход","details":{}}}`.

**E3-09.** Администратор дважды вызывает `PUT /api/admin/users/{id}/quota` с телом, которое меняет `max_apps`. Первый запрос без заголовка `X-Requested-With`. Второй с значением `Platform`. Оба ответа — `403` `forbidden`. `max_apps` переопределения остаётся прежним.

**E3-10.** `POST /api/admin/quota-profiles` с `max_apps=0` и остальными числами профиля `default` получает `422` и тело с `error.code=validation_error`, `error.message=Проверьте поля квоты`, `details.fields.max_apps=must_be_positive`. Новая строка профиля не появляется.

**E3-11.** `PATCH` профиля `default` с `disk_bytes=-1` получает `422`, `details.fields.disk_bytes=must_be_positive`. В базе `disk_bytes` остаётся `10737418240`.

**E3-12.** `POST` профиля с `max_apps=1.5` получает `422`, `details.fields.max_apps=must_be_integer`. Новая строка не появляется.

**E3-13.** `POST` профиля `wide` с девятью положительными числами получает `201`. У новой строки `is_default=false`. Истинный `is_default` по-прежнему один, у `default`. В журнале одна новая строка: `action=quota.profile_created`, `object_type=quota_profile`, `object_id` новой строки, `actor_id` администратора, в `details` есть `name`, `is_default` и девять чисел, ключа `password` нет.

**E3-14.** `POST /api/admin/quota-profiles/{id}/default` для `wide` получает `200`. После ответа истинный `is_default` ровно у `wide`. У `default` флаг ложен. В журнале две новые строки `quota.profile_updated`: одна с id `default` и `details.is_default=false`, другая с id `wide` и `details.is_default=true`.

**E3-15.** Повторный `POST .../default` для уже выбранного профиля получает `200`. Истинный флаг по-прежнему один. Число строк `quota.profile_updated` не меняется.

**E3-16.** Администратор отправляет `DELETE /api/admin/quota-profiles/{id}` и получает `404` с телом `{"error":{"code":"not_found","message":"Не найдено","details":{}}}`. Число строк `quota_profiles` и значение `is_default` не меняются. Новой строки журнала нет.

**E3-17.** Прямая вставка второй строки `quota_profiles` с `is_default=true` завершается отказом уникального индекса. Прежняя истинная строка остаётся единственной.

**E3-18.** `QUOTA_ENFORCEMENT=stat`. В каталоге пользователя файл на 100 байт. Строка переопределения есть: `disk_bytes` и `max_apps` равны `NULL`, действующий диск равен `10737418240`. `PUT` содержит `profile_id` текущего профиля и `overrides` со всеми девятью ключами: `disk_bytes=99`, `max_apps=7`, остальные семь равны `null`. Ответ `409`, `error.code=quota_shrink_rejected`, `message=Новый дисковый предел меньше занятого места`, `details.disk_bytes_requested=99`, `details.disk_bytes_used=100`. Ключей `disk_bytes` и `used_bytes` в `details` нет. `quota_profile_id` прежний. Обе колонки остаются `NULL`. Новой строки `quota.assigned` нет. Число строк `jobs` с `kind=quota.apply` у этого пользователя не изменилось.

**E3-19.** Файл в каталоге пользователя занимает 100 байт, `QUOTA_ENFORCEMENT=xfs`, бинарного файла `xfs_quota` в среде теста нет. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=99`. Ответ `409`, `details.disk_bytes_used=100`. Ключей `used_bytes` и `disk_bytes` в `details` нет. Число строк `quota.apply` этого пользователя и их `payload` не меняются.

**E3-20.** Файл в каталоге занимает 100 байт. До запроса у пользователя одна активная `quota.apply` со статусом `pending`, `attempts=0` и `payload.disk_bytes=10737418240`. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=100`. Ответ `200`. Активная строка по-прежнему одна: `object_id` равен пользователю, `status=pending`, `attempts=0`, `last_error` пуст. Множество ключей `payload` равно `{user_id, disk_bytes}`. `payload.user_id` — каноническая строка id. `payload.disk_bytes` равен 100. В журнале одна новая строка `quota.assigned` с `object_type=user`.

**E3-21.** У пользователя уже есть одна строка `quota.apply` со статусом `pending`, `attempts=0` и `payload.disk_bytes=100`. Каталог занимает 100 байт. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=150`. Активная строка этого пользователя по-прежнему одна. Её `status` остаётся `pending`, `attempts` остаётся 0, `payload.disk_bytes` равен 150.

**E3-22.** У пользователя одна строка `quota.apply` со статусом `running` и `attempts=1`. Каталог занимает 100 байт, действующий диск до запроса больше 100. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=200`. Активная строка одна, `status` остаётся `running`, `attempts` остаётся 1, `payload.disk_bytes` равен 200.

**E3-23.** У пользователя одна строка `quota.apply` со статусом `succeeded`. Каталог занимает 100 байт. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=300`. Строка `succeeded` остаётся. Появляется новая строка `pending` с `payload.disk_bytes=300` и `attempts=0`. Активная строка этого пользователя одна.

**E3-24.** `PUT` содержит текущий `profile_id` и все девять ключей `overrides`. `max_apps=4`, остальные восемь ключей равны уже хранимым значениям, действующий диск не меняется. Ответ `200`, `limits.max_apps` равен 4, `limits.disk_bytes` равен прежнему. Появляется `quota.assigned`. Число строк `quota.apply` этого пользователя не меняется.

**E3-25.** В переопределении уже лежат `max_apps=4` и `disk_bytes=100`. `PUT` содержит `profile_id` и `overrides` без ключа `max_running_apps`. Ответ `422` `validation_error`, `details.fields.max_running_apps=required`. Колонки не меняются: `max_apps` остаётся 4, `disk_bytes` остаётся 100. Следующий `PUT` содержит `profile_id` и все девять ключей, среди них `max_running_apps=null`, а `max_apps=4` и `disk_bytes=100`. Колонка `max_running_apps` становится `NULL`, `effective_limits` по этому полю равен числу профиля, `max_apps` остаётся 4, `disk_bytes` остаётся 100, строка переопределения по-прежнему одна.

**E3-26.** Каталог занимает 100 байт, переопределение `disk_bytes=500`, диск профиля равен `10737418240`. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=null`. Ответ `200`. Колонка становится `NULL`. Действующий диск равен `10737418240`. Активная задача одна, её `payload.disk_bytes` равен `10737418240`.

**E3-27.** Пользователь на профиле A, переопределение `max_apps=4`, каталог 100 байт, действующий диск больше 100. Профиль B имеет `disk_bytes=50`. `PUT` содержит `profile_id` профиля B и все девять ключей `overrides`: `max_apps=7`, `disk_bytes=null`, остальные семь равны `null`. Ответ `409`. `quota_profile_id` остаётся A, `max_apps` остаётся 4.

**E3-28.** Два пользователя на одном профиле. У первого переопределение `disk_bytes` пустое и каталог на 200 байт. У второго своё `disk_bytes=10`. `PATCH` профиля ставит `disk_bytes=100`. Ответ `409`, `details.disk_bytes_requested=100`, `details.disk_bytes_used=200`. Ключей `disk_bytes` и `used_bytes` в `details` нет. `disk_bytes` профиля в базе прежний. Число строк `quota.apply` обоих пользователей не меняется.

**E3-29.** Два пользователя назначены на один профиль. У первого переопределение `disk_bytes` пустое, каталог занимает 200 байт. У второго переопределение `disk_bytes=10`. До запроса активных задач нет. `PATCH` ставит `disk_bytes=300`. Ответ `200`. У первого появляется одна активная `quota.apply` с `payload.disk_bytes=300`. У второго строка `quota.apply` не появляется. В журнале одна новая строка `quota.profile_updated`.

**E3-30.** `PUT /api/admin/users/{id}/quota` с UUID, которого нет в `users`, получает `404` и тело `{"error":{"code":"not_found","message":"Не найдено","details":{}}}`. Новая строка переопределения не появляется.

**E3-31.** `assign_default_profile(user_id)` выставляет `quota_profile_id` профиля с `is_default=true` и одну активную задачу `quota.apply` с `payload.disk_bytes`, равным `disk_bytes` этого профиля.

**E3-32.** Пользователь, вставленный на ревизии этапа 2, после миграции этапа 3 имеет `quota_profile_id` профиля `default` и одну задачу `quota.apply` с `payload.disk_bytes=10737418240`.

**E3-33.** `GET /api/admin/users/{id}` возвращает `200`. В теле есть `username`, ключа `name` нет. Рядом `profile_id` и `profile_name` назначенного профиля, девять ключей `overrides`, девять ключей `limits` как у `effective_limits`, и `used.disk_bytes` как у `directory_size`. `GET /api/admin/users` содержит этого пользователя в `items`, и у элемента есть `username`, ключа `name` нет.

**E3-34.** В журнале две строки квот с разным временем. `GET /api/admin/audit` администратором без заголовка `X-Requested-With` возвращает `200`. `items[0].id` равен id более поздней строки. `created_at` каждой строки в `items` подходит под `^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$`. Число элементов `items` не больше 50.

**E3-35.** При одной строке журнала `GET /api/admin/audit?offset=50` возвращает `200`, `items` пуст, `total` равен 1.

**E3-36.** В файлах каталога `backend/app` нет подстроки `xfs_quota`.

**E3-37.** Аутентифицированный `PUT /api/me` получает `404` `not_found`. Следующий `GET /api/me` возвращает прежние `quota.limits`.

**E3-38.** `POST` профиля с дополнительным полем `is_default=true` получает `422`, `details.fields.is_default=unexpected`. Новая строка не появляется, прежний единственный флаг на месте.

**E3-39.** Администратор получает на `GET /api/admin/apps` ответ `404` и тело `{"error":{"code":"not_found","message":"Не найдено","details":{}}}`.

**E3-40.** `GET /api/admin/quota-profiles` возвращает `200` и профиль `default` с девятью числами контракта и `is_default=true`.

**E3-41.** Пользователь назначен на профиль с `disk_bytes=50`. Переопределение `disk_bytes=500`. Каталог занимает 100 байт. `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `disk_bytes=null`. Ответ `409` `quota_shrink_rejected`, `details.disk_bytes_requested=50`, `details.disk_bytes_used=100`. Ключей `disk_bytes` и `used_bytes` в `details` нет. Колонка `disk_bytes` остаётся 500. Число строк `quota.apply` этого пользователя не меняется.

**E3-42.** `POST /api/admin/quota-profiles` с `name=default` и девятью положительными числами получает `409` и тело `{"error":{"code":"conflict","message":"Имя профиля уже занято","details":{}}}`. Строка `default` остаётся одной.

**E3-43.** `GET /api/admin/audit?offset=-1` получает `422`, `error.code=validation_error`, `details.fields.offset=invalid`.

**E3-44.** `GET /api/admin/audit?action=quota.assigned` получает `422`, `error.code=validation_error`, `details.fields.action=unexpected`.

**E3-45.** `PUT` содержит `profile_id` и все девять ключей `overrides`, среди них `max_apps=0`. Ответ `422`, `details.fields.max_apps=must_be_positive`. Прежнее значение колонки `max_apps` остаётся.

**E3-46.** Таблица `jobs` создана ревизией этапа 3 и содержит колонки `id`, `kind`, `status`, `attempts`, `last_error`, `object_id`, `payload`, `run_after`, `created_at`, `updated_at`, `started_at`, `finished_at`. Колонок `app_id`, `image_id`, `actor_id`, `audit_action` нет. Вставка строки с `kind` вне девяти видов контракта или со `status` вне четырёх значений отвергается. Есть индексы `jobs_one_active` (уникальный по `kind`, `object_id` среди `pending` и `running` при `object_id IS NOT NULL`) и `jobs_claim_idx` (по `created_at`, `id` при `status = 'pending'`).

**E3-47.** `GET /api/admin/audit?limit=1` возвращает `200` и ровно один элемент, `total` равен числу строк журнала. `limit=0`, `limit=201` и `limit=x` отвечают `422` и `details.fields.limit=invalid`. Элемент содержит `actor_username`, равный `users.username` актёра; у строки без актёра он `null`. Запрос без параметров возвращает не больше 50 элементов.

**E3-48.** Первое создание строки `users` при входе на ревизии этапа 3 пишет одну строку `quota.assigned`: `actor_id` и `object_id` равны `users.id`, `object_type=user`, `details.automatic=true`, `details.profile_id` — профиль `default`, девять ключей `details.overrides` равны `null`. Повторный вход строк `quota.assigned` не добавляет. Миграция этапа 3 для уже существующих пользователей строк `quota.assigned` не пишет.

**E3-49.** После миграции у каждой строки `users` есть `xfs_project_id`: значения уникальны и не меньше 1000. Новая строка получает следующее значение последовательности. `upgrade` проходит поверх ревизии этапа 2 и не создаёт `users.is_user` и `users.is_admin`. В ответах `GET /api/me` и `GET /api/admin/users` ключа `xfs_project_id` нет.

**E3-50.** `GET /api/admin/quota-profiles` отвечает `{"items": [...]}`; элемент состоит ровно из `id`, `name`, `is_default` и девяти чисел профиля. `GET /api/admin/users` отвечает `{"items": [...]}`; элемент содержит `id`, `username`, `display_name`, `is_user`, `is_admin`, `profile_id`, `profile_name`, `overrides`, `disk_bytes_used` и не содержит `name`. Карточка пользователя содержит `limits`, `used.disk_bytes` и `disk_bytes_used`, равное `used.disk_bytes`.

## Образ результата

После этапа в базе есть профиль `default` с числами раздела 8 и ровно одним истинным `is_default`. У каждого пользователя заполнен `quota_profile_id`. Переопределения, где они есть, хранят пустые поля как `NULL`.

`GET /api/me` показывает `username` и `quota.limits` из `effective_limits`. `quota.used.disk_bytes` берётся из `directory_size`. Ключи `used.apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `images` и `image_bytes` равны нулю.

Администратор создаёт профиль, назначает другой профиль по умолчанию и меняет квоту пользователя. Обычная сессия на любом пути `/api/admin` получает `403`. Сжатие диска ниже размера каталога получает `409`, старые значения остаются. Успешная смена дискового предела оставляет одну активную задачу `quota.apply` с `payload` из `user_id` и `disk_bytes`, статус новой задачи `pending`. В `audit_events` лежат прежние события входа и новые `quota.profile_created`, `quota.profile_updated`, `quota.assigned`.

Каталог пользователя контейнером не занимается, образ в registry не появляется, `xfs_quota` не вызывается.

## Противоречия контракту

Нет.


# Этап 4. Образы

Граница этапа — приём архива, проверка без запуска, публикация в registry, состояния образа и удаление. Контейнеры приложений этот этап не запускает.

Имена, коды и запреты взяты из `docs/00-locked-contract.md`. Пробелы закрыты ниже и не подменяют имена контракта. Файл контракта не меняется.

## Назначение

Владелец с флагом `is_user` или аварийная учётная запись (`ad_object_guid` NULL) создаёт образ, передаёт tar или tar.gz протокола tus 1.0.0 и дожидается состояния `ready` или `rejected`. Воркер читает архив, сверяет архитектуру с `TARGET_ARCH` и публикует образ в registry командой `skopeo`. В строке сохраняется digest. Удаление стирает тег в registry и строку, если на образ не ссылается приложение.

API Docker не вызывает. Публикацию и удаление тега выполняет процесс `python -m app.worker`.

## Что этап не делает

- Не запускает контейнер приложения, не создаёт сеть, не монтирует каталог данных и не пишет таблицу приложений.
- Не проверяет, что процесс образа слушает `0.0.0.0`, не читает stdout образа и не подставляет переменную `PORT`. Для этого нужен запуск, он относится к этапу 5.
- Не собирает образ из Dockerfile.
- Не реализует экраны кабинета и админки.
- Не перезагружает nginx и не меняет предел тела в зоне кабинета. Загрузка рассчитывает, что предел `location /api/tus/` уже не меньше `max_image_bytes` (этап 6), а остальной `/api/` ограничен `1m`.
- Не применяет project quota XFS и не считает занятый диск тома.
- Не ставит пакет skopeo и не правит `docker-compose.yml`, если каркас уже задаёт `SKOPEO_BIN` и `REGISTRY_URL`.
- Не вводит новых переменных окружения. Тег `imported` — константа кода.
- Не подключает внешний сервис tus. Протокол обслуживает сам API.
- Пока нет таблицы приложений, не ищет ссылки запросом к ней. Это делает функция `image_in_use`, до этапа 5 она возвращает ложь.

## Элементы и их функциональность

### Таблица `images`

Идентификатор — UUID v4, его генерирует API до вставки. Время — `timestamptz` UTC.

| Столбец | Смысл |
|---|---|
| `id` | Первичный ключ, тот же идентификатор в пути файла и в URL tus |
| `owner_id` | Владелец, внешний ключ на пользователя |
| `filename` | Имя файла для списка, не путь хранения. До 255 символов, последний сегмент пути |
| `status` | `uploading`, `validating`, `publishing`, `ready`, `rejected`, `deleting`, `delete_failed` |
| `size_bytes` | Заявленный размер, он же `Upload-Length`. После создания не меняется |
| `upload_offset` | Сколько байт уже принято, от 0 до `size_bytes` |
| `digest` | Digest манифеста `sha256:` и 64 шестнадцатеричных знака. Пусто, пока публикация не подтверждена |
| `error_code` | Пусто либо `architecture_unsupported`, `invalid_archive`, `upload_too_large` |
| `error_message` | Текст для человека. Пусто, пока образ не `rejected` |
| `created_at`, `updated_at` | Время создания и последнего изменения |

Ограничение статуса — семь значений контракта. `error_code` допускает только три кода каталога или пусто. Отклонение из-за skopeo оставляет `error_code` пустым и заполняет `error_message`.

Файл архива: `UPLOADS_ROOT/<id>`, без расширения. Каталог `UPLOADS_ROOT` создаётся при старте API, если его нет. После успешной публикации или отказа проверки воркер удаляет файл. Уборщик повторяет очистку оставшихся файлов с отказом проверки, включая старые загрузки. Запись `rejected` с непустым `error_code` хранит причину до закрытия уведомления в кабинете. Временный каталог skopeo — `UPLOADS_ROOT/.tmp`; воркер очищает его при старте.

### Переходы состояний

| Откуда | Условие | Куда |
|---|---|---|
| — | `POST /api/images` прошёл квоту и размер | `uploading`, смещение 0 |
| `uploading` | последний `PATCH` добрал смещение до `size_bytes` | `validating`, одна задача `image.publish` |
| `validating` | архив и архитектура приняты | `publishing` |
| `validating` | архив, архитектура или фактический размер не приняты | `rejected`, файл удаляется, место освобождается, skopeo copy не вызывается |
| `publishing` | copy и inspect дали digest, файл удалён | `ready` |
| `publishing` | временный сбой skopeo, попыток меньше трёх | остаётся `publishing`, задача снова `pending` |
| `publishing` | третья неудача skopeo | `rejected`, файл остаётся, digest пустой |
| `uploading` | нет принятых байт дольше 86400 секунд | `rejected`, `error_code` пустой, файл удаляется (уборщик) |
| `validating`, `publishing` | нет активной задачи `image.publish` дольше 3600 секунд | `rejected`, `error_code` пустой, файл остаётся (уборщик) |
| `uploading` | `DELETE` | файл и строка удаляются сразу, при ошибке файла очистку продолжает воркер |
| `rejected` с кодом отказа проверки | `DELETE` | удаление уведомления без обращения в registry |
| `validating`, `publishing`, `ready`, `rejected` без кода, `delete_failed` | `DELETE` без ссылок приложений | `deleting`, одна задача `image.delete` |
| `deleting` | успешная очистка или третья неудача | строка удаляется или переходит в `delete_failed` |
| Любой | `image_in_use` истинно | состояние не меняется, ответ `409` `image_in_use` |

При отмене ожидающая публикация снимается с очереди. Активная проверка архива и команды публикации периодически читают состояние образа. После отмены они прекращают работу, не меняя статус удаления. Очистка ждёт окончания публикации только для того же образа.

### Создание

`POST /api/images` требует заголовок `X-Requested-With: platform` и сессию с `is_user` либо сессию аварийной учётной записи (`ad_object_guid` NULL). Тело JSON: `filename`, `size_bytes`. `size_bytes` — заявленный размер в байтах.

Порядок отказа, строка при отказе не создаётся:

1. Нет сессии — `401` `unauthenticated`.
2. Нет заголовка или значение иное, чем `platform` — `403` `forbidden`.
3. В сессии нет `is_user` и строка пользователя не аварийная (`ad_object_guid` задан) — `403` `forbidden`. Аварийная строка проходит этот шаг при `is_user` false.
4. `size_bytes` не целое число ≥ 1 или `filename` пустой после отрезания пути — `422` `invalid_archive`, в `details.field` имя поля.
5. `size_bytes` больше действующего `max_image_bytes` — `413` `upload_too_large`. Равенство пределу допустимо.
6. Если занято `max_images` мест, сервер возвращает `409` `quota_exceeded`. Записи `rejected` с непустым `error_code` исключаются из подсчёта.

Проверка числа и вставка идут в одной транзакции. Сначала строка пользователя блокируется `FOR UPDATE`, затем считаются его образы. Два одновременных создания при одном свободном слоте занимают не больше `max_images` мест.

Успех — `201`. Тело — объект образа со статусом `uploading`. Заголовки `Upload-URL` и `Location` оба равны `/api/tus/<id>`. Создаётся пустой файл. В журнал пишется `image.created`.

`POST /api/tus/` образ не создаёт и отвечает `404` `not_found`.

### Протокол tus

Реализация своя, на уже созданном ресурсе `/api/tus/<id>`. Версия `1.0.0`. Расширения creation, checksum, concatenation и termination не объявляются: создание делает `POST /api/images`, отмена — `DELETE` образа.

`HEAD` и `PATCH` требуют сессию владельца и заголовок `Tus-Resumable: 1.0.0`. Чужой ресурс для владельца — `404` `not_found`. Без сессии — `401`. `PATCH` дополнительно требует `X-Requested-With: platform`, иначе `403` и байты не пишутся. Без `Tus-Resumable: 1.0.0` ответ `412`, заголовок `Tus-Version: 1.0.0`, файл не меняется.

`HEAD` успешен с `200`: `Upload-Offset`, `Upload-Length` равный `size_bytes`, `Cache-Control: no-store`, `Tus-Resumable: 1.0.0`, тела нет.

`PATCH` несёт `Content-Type: application/offset+octet-stream` и `Upload-Offset`. Иной тип — `415`, пустое тело, байты не пишутся. Смещение не совпало с `upload_offset` — `409`, заголовок `Upload-Offset` равен текущему, байты не пишутся, конверт JSON не используется. Чанк выходит за `size_bytes` — `413` `upload_too_large`, байты не пишутся.

Запись чанка: проверка `Content-Length` (нет заголовка — `411`, `Content-Length` больше `TUS_MAX_CHUNK_BYTES` = 67108864 — `413` `upload_too_large`; в обоих случаях тело не читается и байты не пишутся), блокировка строки, запись тела в файл с позиции смещения блоками по 1 МиБ (тело целиком в память не читается; запись идёт в пуле потоков, а не в цикле событий), `fsync`, затем фиксация нового `upload_offset` и `updated_at`. Повтор того же смещения перезаписывает те же байты. Клиент этапа 7 шлёт чанки по 16 МиБ; `TUS_MAX_CHUNK_BYTES` — константа кода, не переменная окружения.

Когда смещение впервые сравнивается с `size_bytes`, в той же транзакции статус становится `validating` и ставится одна задача `image.publish`. Повторная постановка при уже активной задаче этого `image_id` вторую строку `jobs` не создаёт. Ответ успешного `PATCH` — `204` с новым `Upload-Offset`.

`OPTIONS /api/tus/<id>` для владельца возвращает `204`, `Tus-Resumable: 1.0.0` и `Tus-Version: 1.0.0`.

### Проверка архива

Её выполняет задача `image.publish`. Содержимое не исполняется: нет `docker load`, нет запуска файлов из архива, нет `chmod`, слои в память не читаются. В память читаются только `manifest.json`, `index.json`, конфигурация образа и (для OCI) манифесты образов: каждый не больше 8 МиБ, больше — `invalid_archive`. Обычные файлы любого размера, каталоги и ссылки внутри архива допустимы (`docker save` пишет все три вида, в том числе ссылки `layer.tar` на общий слой), но воркер их не извлекает. Имя члена с сегментом `..` или абсолютным путём — `invalid_archive`.

Сжатие определяется по файлу. Магия gzip `1f 8b` — tar.gz. Иначе файл должен читаться как tar. Иное — `invalid_archive`.

Распакованный поток считается при разборе. У tar.gz распакованный размер больше 8 × размера файла или больше 17179869184 байт — `invalid_archive`; разбор прекращается, как только счётчик превысил предел. Без этого архив из сжатых нулей в килобайты весом заполнил бы диск воркера при распаковке в skopeo. У несжатого tar распакованный размер равен размеру файла. Числа 8 и 17179869184 — константы кода.

Имена `manifest.json` и `index.json` ищутся в корне архива. Префикс `./` снимается.

- Есть `manifest.json`: это docker save. JSON-массив ровно из одного объекта. Поле `Config` — относительный путь внутри архива. Конфигурация содержит строки `os` и `architecture`. Непустой `variant` дописывается третьим сегментом.
- Нет `manifest.json`, есть `index.json`: это OCI. Объект с непустым массивом `manifests`. Платформа каждого элемента берётся так: из `platform` дескриптора, если в нём есть строки `os` и `architecture`; иначе по дескриптору читается блоб архива `blobs/<алгоритм>/<hex>` — манифест образа, из него блоб конфигурации (`config`), а в нём строки `os` и `architecture`. Если дескриптор указывает на индекс (вложенный `manifests`), так же обходятся его элементы; вложенность не глубже 2. Непустой `variant` дописывается третьим сегментом. Платформа, которую ни так ни так определить нельзя, — `invalid_archive`. Поле `platform` у дескрипторов в архивах skopeo, podman и buildah обычно отсутствует: требовать его значило бы отвергать почти все такие архивы.
- Нет ни одного из двух файлов — `invalid_archive`.
- Есть оба — читается `manifest.json`.

Собранная строка платформы сравнивается с `TARGET_ARCH` посимвольно. Хотя бы одно несовпадение — `architecture_unsupported`. Совпадение всех объявленных платформ пропускает архив дальше.

Перед разбором файла воркер сравнивает фактический размер с действующим `max_image_bytes`. Файл больше предела — `rejected`, `error_code=upload_too_large`, copy не вызывается. Фактический размер, не равный `size_bytes`, — `invalid_archive`.

Постоянный отказ проверки сразу ставит `rejected`, пишет журнал `image.rejected` и завершает задачу как `succeeded`. Повтора нет. Тексты:

- `invalid_archive` — «Файл не является архивом образа»;
- `architecture_unsupported` — «Архитектура образа не совпадает с платформой»;
- `upload_too_large` — «Образ больше допустимого размера».

`GET` такого образа возвращает `200`. Код лежит в поле `error_code`, текст — в `error_message`.

### Публикация

Воркер запускает `SKOPEO_BIN` без оболочки. Временные файлы хранятся в `UPLOADS_ROOT/.tmp`. Для `copy` воркер создаёт отдельный подкаталог и удаляет его в том числе при отмене. Время ожидания `copy` ограничено 900 секундами, `inspect` и `delete` — 60 секундами. `REGISTRY_URL` и `REGISTRY_NAMESPACE` подставляются как есть.

Архив с `manifest.json`:

```text
<SKOPEO_BIN> copy --dest-tls-verify=false docker-archive:<файл> docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<image_id>:imported
```

Архив только с `index.json`:

```text
<SKOPEO_BIN> copy --dest-tls-verify=false oci-archive:<файл> docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<image_id>:imported
```

Других флагов у copy нет. Приёмник в обоих случаях один, тег `imported`.

Вывод copy не разбирается как digest: без `--digestfile` там нет digest манифеста, а флаг изменил бы команду. После нулевого кода copy воркер читает digest отдельной командой:

```text
<SKOPEO_BIN> inspect --tls-verify=false --format {{.Digest}} docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<image_id>:imported
```

Годный digest — строка `sha256:` и 64 шестнадцатеричных знака в нижнем регистре. Она записывается в `digest`. Затем файл удаляется, статус становится `ready`, в журнал пишется `image.ready`.

Ненулевой код copy, пустой или чужой вывод inspect, ошибка удаления файла — временный сбой. Задача хранит число попыток. Попытки три: после третьей неудачи образ `rejected`, `error_message` непустой (stderr skopeo, обрезанный до 4000 символов, либо «Публикация образа не удалась»), `error_code` пустой, файл остаётся, задача `failed`, журнал `image.rejected`. Перед этим воркер один раз вызывает `skopeo delete` по тому же приёмнику, чтобы не оставить тег. Отсутствие тега этому отказу не мешает. `digest` у `rejected` пустой.

Политика подписи skopeo флагом не меняется. Отказ политики выглядит как временный сбой copy.

### Чтение

`GET /api/images` — JSON-массив своих образов, новые сверху. Чужих записей в нём нет. `GET /api/images/{id}` — один объект либо `404` `not_found`. Оба ответа `200`, когда образ есть, в том числе при `rejected`.

Объект содержит `id`, `filename`, `description`, `status`, `size_bytes`, `upload_offset`, `digest`, `error_code`, `error_message`, `exposed_ports`, `used_by`, `created_at`, `updated_at`. В `used_by` перечислены `id` и `slug` всех связанных приложений, включая остановленные. Если ссылок нет, список пуст. Время указывается в UTC с суффиксом `Z`.

`GET /api/admin/images` требует `is_admin`, иначе `403` `forbidden`. Объект `{"items": [...]}`: те же объекты плюс `owner_id` и `owner_username` (`users.username` владельца) у каждого, по всем владельцам.

### Занятость в `GET /api/me`

`GET /api/me` по-прежнему собирают этапы 2 и 3. Этап 4 заполняет в `quota.used` только два числа владельца сессии. Их считает `image_usage(owner_id)`:

- `images` — число строк владельца за исключением `rejected` с непустым `error_code`;
- `image_bytes` — сумма `size_bytes` этих строк. Строк нет — сумма 0.

Остальные ключи `quota.used` этап не читает и не перезаписывает. Чужие строки в сумму не входят. Предел в строку образа по-прежнему не записывается: оба числа считаются при чтении `GET /api/me`.

### Удаление

`DELETE /api/images/{id}` — владелец. Чужой и неизвестный идентификатор — `404` `not_found`. `DELETE /api/admin/images/{id}` — администратор, чужой образ доступен. Оба маршрута требуют сессию и `X-Requested-With: platform`.

Если приложение использует образ, API возвращает `409 image_in_use`. Принятый запрос получает `202` и `{"id":"<uuid>"}`. Неполную загрузку API удаляет под той же блокировкой, что и запись фрагмента. Для фоновой очистки API записывает `deleting` и ставит одну задачу `image.delete` в общей транзакции. Повтор при активной очистке также получает `202`. До запуска публикации обращаться в registry не требуется.

Воркер выполняет:

```text
<SKOPEO_BIN> delete --tls-verify=false docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<image_id>:imported
```

Успехом считается нулевой код или сообщение об отсутствии тега (`manifest unknown`, `name unknown`, `manifest not found`, `image may not exist`, отдельное `not found`). Ошибка разрешения имени хоста считается сбоем. Воркер делает до трёх попыток. После третьей ошибки задача получает `failed`, образ — `delete_failed` и сообщение без технических подробностей. Пользователь может повторить запрос. Слои освобождает сборка мусора registry.

Успех удаления тега снимает файл, если он есть, удаляет строку и пишет журнал. Маршрут владельца пишет `image.deleted`. Маршрут администратора пишет `admin.image_deleted`, в том числе когда администратор удаляет свой образ этим маршрутом.

### Задачи и журнал

Активная задача — строка `jobs` со статусом `pending` или `running`. Таблицу и индекс `jobs_one_active` определил этап 3; объект задачи лежит в `object_id` (здесь — id образа). Повторная постановка того же `kind` и того же `object_id` при активной строке новой строки не создаёт. Это удерживает индекс `jobs_one_active` и вставка, которая при гонке возвращает уже активную строку.

Воркер забирает задачи через `FOR UPDATE SKIP LOCKED`. Поток `heavy` публикует образы, а `cleanup` удаляет их. При старте и при проверке осиротевших задач старше пяти минут воркер возвращает их в `pending`, если остались попытки. Активный обработчик удерживает блокировку задачи. Образ в `deleting` без активной задачи очистки получает `delete_failed` при проходе уборщика.

На захвате `attempts` увеличивается на 1, статус становится `running`. Временный сбой при `attempts` меньше 3 возвращает `pending`.

Журнал этапа 3 получает действия `image.created`, `image.ready`, `image.rejected`, `image.deleted`, `admin.image_deleted`. Тип объекта — `image`. В подробностях нет байтов архива и паролей. `image.created` хранит `filename` и `size_bytes`. `image.ready` хранит `digest`. `image.rejected` хранит `error_code` и `error_message`.

Действующая квота читается в момент проверки, в строку образа предел не записывается.

### Уборщик образов

Функция `expire_stale_images(db, now)` из `backend/app/images/janitor.py` выполняется воркером раз в 60 секунд. Её вызывает цикл воркера: этапа 4, а с этапа 5 — цикл общих задач.

1. Образ в `uploading`, у которого `updated_at` старше 86400 секунд, становится `rejected`: `error_code` пуст, `error_message` — «Загрузка не завершена в срок», файл `UPLOADS_ROOT/<id>` удаляется. Журнал `image.rejected`. Каждый принятый чанк обновляет `updated_at`, поэтому живая загрузка не истекает.
2. Образ в `validating` или `publishing`, у которого нет активной задачи `image.publish` и `updated_at` старше 3600 секунд, становится `rejected`: `error_code` пуст, `error_message` — «Обработка образа прервана», файл остаётся. Журнал `image.rejected`.
3. После перехода образ удаляется обычным `DELETE`.

Числа 86400 и 3600 — константы модуля, переменных окружения для них нет. Без уборщика владелец, бросивший `max_images` загрузок, терял бы слоты навсегда: удалить `uploading` не может ни он, ни администратор. Брошенные файлы при этом копились бы в `UPLOADS_ROOT`.

## Реализация

Пакет `app`. Импорты модулей — в начале файла.

- `backend/app/images/models.py` — модель `Image`.
- `backend/app/images/schemas.py` — тело создания и объект ответа.
- `backend/app/images/router.py` — `create_image`, `list_images`, `get_image`, `delete_image`.
- `backend/app/images/admin.py` — `admin_list_images`, `admin_delete_image`.
- `backend/app/images/tus.py` — `tus_head`, `tus_patch`, `tus_options`. `POST` на `/api/tus/` отвечает `404`.
- `backend/app/images/service.py` — создание строки, завершение загрузки, запрос удаления.
- `backend/app/images/archive.py` — `inspect_archive(path, target_arch)`.
- `backend/app/images/usage.py` — `image_in_use(image_id) -> bool`. Тело до этапа 5: `return False`. Таблицу приложений функция не читает. Рядом `image_usage(owner_id)` возвращает пару `images` и `image_bytes` для `quota.used`.
- `backend/app/images/skopeo.py` — `registry_destination(image_id)`, `copy_archive(path, image_id, transport)`, `read_digest(image_id)`, `delete_tag(image_id)`. `transport` равен `docker-archive` или `oci-archive`.
- `backend/app/images/worker.py` — `handle_image_publish(job)`, `handle_image_delete(job)`.
- `backend/app/images/janitor.py` — `expire_stale_images(db, now)`.
- `backend/app/jobs.py` — `enqueue_once(kind, object_id, payload)` (`payload` несёт `actor_id` и `audit_action`), `claim_next_job(kinds)`, `release_stuck_jobs(kinds)`.
- `backend/migrations/versions/*_stage4_images.py` — таблица `images`. Таблицу `jobs` и индекс `jobs_one_active` создал этап 3: этап 4 их не создаёт и не меняет. Существующие столбцы чужих таблиц не переименовываются.
- `backend/tests/test_stage4_images.py` — критерии E4. Имя теста содержит идентификатор критерия.
- `backend/tests/support/skopeo_double.py` — подмена `SKOPEO_BIN`: записывает argv, код copy задаётся тестом, inspect печатает digest в stdout.

Столбцы `jobs`, которые читает этап: `id`, `kind`, `object_id`, `status`, `attempts`, `last_error`, `payload` (`actor_id`, `audit_action`, `local_only`), `created_at`, `updated_at`, `started_at`, `finished_at`. Значения `kind`: `image.publish` и `image.delete`. Статусы задачи: `pending`, `running`, `succeeded`, `failed`.

`handle_image_publish`:

1. Статус `ready` — задача `succeeded`.
2. Файла нет — постоянный `rejected`, `invalid_archive`.
3. Фактический размер больше действующего `max_image_bytes` — постоянный `rejected`, `upload_too_large`.
4. Размер не равен `size_bytes` — постоянный `rejected`, `invalid_archive`.
5. `inspect_archive`. Ошибка кода — постоянный `rejected` с этим кодом. Copy не вызывается.
6. Статус `publishing`. Copy транспортом `docker-archive`, если в архиве был `manifest.json`, иначе `oci-archive`.
7. Ненулевой код copy — временный сбой.
8. `read_digest`. Негодная строка — временный сбой. Годная пишется в `digest`.
9. Файл удаляется. Ошибка удаления — временный сбой.
10. Статус `ready`, журнал `image.ready`, задача `succeeded`.

Временный сбой при попытке меньше 3 оставляет образ в `publishing` и задачу в `pending`. Третья неудача вызывает один `delete_tag`, очищает `digest`, ставит `rejected` с пустым `error_code` и непустым `error_message`, сохраняет файл, задачу помечает `failed` и пишет `image.rejected`.

`handle_image_delete` повторно проверяет ссылки приложений и удаляет тег, если образ мог попасть в registry. Затем он снимает локальную копию, удаляет архив и строку, пишет действие `payload.audit_action` и завершает задачу как `succeeded`.

Сессия, действующая квота и запись журнала берутся у этапов 2 и 3. Вторая таблица журнала и второй расчёт квоты не создаются. Если имя функции журнала этапа 3 уже выбрано, вызывается оно. Смысл вызова: актёр, действие, тип `image`, идентификатор образа, JSON подробностей.

Приёмка копирования идёт через `SKOPEO_BIN` на двойник. Живой registry distribution для критериев E4 не обязателен. Контейнер приложения в тестах не создаётся.

## Уточнения внутри контракта

1. Успешный `POST /api/images` возвращает объект образа с `id` и статус `uploading`. Адрес сессии лежит в заголовке `Upload-URL`. Тот же адрес повторён в `Location`, его читает кабинет этапа 7. Оба равны `/api/tus/<id>`.
2. Тело создания — `{"filename", "size_bytes"}`. В списке и в карточке поле размера называется `size_bytes`, текст отказа — `error_message`. Кабинет эти имена уже показывает. Дополнительно в теле есть `error_code`: при чужой архитектуре это `architecture_unsupported`, при невалидном архиве — `invalid_archive`.
3. `GET /api/images` возвращает JSON-массив, `GET /api/admin/images` — объект `{"items": [...]}` (так его читает экран этапа 8). Отдельного кода на чтение `rejected` нет: HTTP остаётся `200`, код каталога лежит в поле объекта. Классы `422` у `architecture_unsupported` и `invalid_archive` и класс `413` у `upload_too_large` сохраняются за этими кодами. На чтении они не становятся статусом ответа, потому что проверку делает воркер после загрузки.
4. Для синтаксически неверного тела отдельного кода в разделе 13 нет. Новый код не вводится. Такое тело получает `422` `invalid_archive` и строку не создаёт.
5. Заявленный размер строго больше `max_image_bytes` — `413`. Равенство проходит. Загрузки занимают место до удаления или отказа проверки архива.
6. Команда copy для архива с `manifest.json` дословная: источник `docker-archive`, флаг `--dest-tls-verify=false`, приёмник `docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<image_id>:imported`. Транспорт `docker-archive` не читает OCI-раскладку с `index.json`. Раздел 9 такой архив принимает, поэтому у него тот же copy и тот же приёмник, а источник — `oci-archive:<файл>`. Если в архиве есть `manifest.json`, выбирается `docker-archive`, даже когда рядом лежит `index.json`.
7. Digest манифеста берётся из stdout `skopeo inspect`, а не из журнала copy и не из строки `Copying config`. Файл digest к команде copy не добавляется.
8. После `202` кабинет опрашивает список раз в две секунды до исчезновения строки или статуса `delete_failed`. Ошибка чтения списка допускает повторное обновление.
9. `image_in_use(image_id)` до этапа 5 возвращает ложь. Этап 5 заменяет тело функции, имя и место вызова сохраняются.
10. Отсутствие тега при `skopeo delete` считается успешным стиранием. Иначе повторное удаление и отказ ещё не опубликованного образа оставляли бы строку навсегда.
11. Незавершённая загрузка занимает слот `max_images` до удаления строки. Её можно отменить в форме передачи файла или в списке.

## Критерии приёмки

- E4-01. `POST /api/images` без сессии отвечает `401` `unauthenticated` и не создаёт строку. Без `X-Requested-With: platform` или с другим значением — `403` `forbidden`, строки нет. Сессия AD без `is_user` (`ad_object_guid` задан) — `403` `forbidden`, строки нет. Аварийная сессия (`ad_object_guid` NULL, `is_user` false) создаёт строку так же, как сессия с `is_user`.
- E4-02. `size_bytes` больше `max_image_bytes` отвечает `413` `upload_too_large`, строки нет. `size_bytes`, равный пределу, при свободном слоте строку создаёт. Отсутствующий, нецелый или неположительный `size_bytes` и пустой `filename` отвечают `422` `invalid_archive`, строки нет.
- E4-03. Когда занято `max_images` мест, следующий `POST` отвечает `409` `quota_exceeded` и строку не создаёт. Два одновременных создания при одном свободном слоте занимают только одно место.
- E4-04. Успешный `POST` создаёт строку `uploading` и пустой файл `UPLOADS_ROOT/<id>`. Ответ `201` содержит `id`, `filename`, `status`, `size_bytes` и пустой `error_message`. `Upload-URL` и `Location` равны `/api/tus/<id>`. Журнал получает `image.created`. `GET /api/images` возвращает JSON-массив со своим образом и без чужого.
- E4-05. `PATCH` без сессии — `401`. `PATCH` чужого id — `404` `not_found`. `PATCH` без `X-Requested-With: platform` — `403` `forbidden`, файл не меняется. Неверный `Upload-Offset` — `409` с прежним `Upload-Offset`, файл не меняется.
- E4-06. Серия `PATCH` доводит файл до `size_bytes`, статус становится `validating`, активная задача `image.publish` этого `image_id` ровно одна. Повторное завершение вторую строку `jobs` не создаёт.
- E4-07. Невалидный архив переводит образ в `rejected` с `error_code=invalid_archive` и текстом «Файл не является архивом образа». `GET /api/images/{id}` отвечает `200`. Файл удалён, место освобождено. Процесс skopeo не запускался. Файлы из архива не исполнялись.
- E4-08. Архив с `manifest.json` и архив с `index.json`, чья платформа не равна `TARGET_ARCH`, дают `rejected`, `error_code=architecture_unsupported` и текст «Архитектура образа не совпадает с платформой». `GET` отвечает `200`. Файл удалён, место освобождено. Skopeo не запускался.
- E4-09. Если на старте `image.publish` фактический размер файла больше действующего `max_image_bytes`, образ становится `rejected` с `error_code=upload_too_large` и текстом «Образ больше допустимого размера». Copy не вызывается. Файл удалён, место освобождено.
- E4-10. Верные tar и tar.gz с `manifest.json` и архитектурой `TARGET_ARCH` публикуются argv `copy --dest-tls-verify=false docker-archive:<файл> docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<id>:imported`. Верные tar и tar.gz только с `index.json` публикуются тем же copy и тем же приёмником, источник — `oci-archive:<файл>`. В строке лежит digest из inspect. Статус `ready`, файла нет, журнал `image.ready`. Контейнер приложения не создаётся.
- E4-11. Ненулевой код copy повторяется не больше трёх раз, затем статус `rejected`, `error_code` пустой, `error_message` непустой, файл на месте.
- E4-12. `DELETE` чужого образа маршрутом владельца возвращает `404 not_found`. Владелец может отменить передачу, проверку и публикацию. Запоздалый `PATCH` и завершение публикации не восстанавливают образ.
- E4-13. `image_in_use(image_id)` без подмены возвращает ложь. Подмена истиной даёт на `DELETE` ответ `409` `image_in_use`, строка остаётся, `skopeo delete` не вызывается. Таблица приложений не создаётся, контейнер не запускается.
- E4-14. `DELETE` своего `ready` отвечает `202`. Воркер запускает `delete --tls-verify=false docker://<REGISTRY_URL>/<REGISTRY_NAMESPACE>/<id>:imported`, строка исчезает, журнал получает `image.deleted`. Повторный `DELETE` при активной `image.delete` вторую строку `jobs` не создаёт.
- E4-15. `DELETE` уведомления об отклонённом архиве удаляет запись без обращения в registry и без изменения квоты.
- E4-16. Администратор удаляет чужой образ в `ready` или `rejected` тем же правилом ссылок. Журнал получает `admin.image_deleted`. `GET /api/admin/images` показывает чужие образы. Владелец в своём списке и в `GET /api/images/{id}` чужой образ не видит: список без него, карточка `404`.
- E4-17. `POST /api/tus/` не создаёт строку и не создаёт файл, ответ `404` `not_found`. Единственное создание — `POST /api/images`.
- E4-18. `HEAD` сессии владельца возвращает `Upload-Offset` и `Upload-Length`, равный `size_bytes`. Без сессии — `401`. Чужая сессия — `404`. `HEAD` и `PATCH` без `Tus-Resumable: 1.0.0` отвечают `412` и файл не меняют.
- E4-19. После создания образа `GET /api/me` владельца возвращает `quota.used.images` и `quota.used.image_bytes`, и оба числа совпадают с таблицей: число строк владельца за исключением `rejected` с непустым `error_code` и сумма их `size_bytes`. После удаления строки те же два числа снова совпадают с таблицей. Остальные ключи `quota.used` остаются как были.

- E4-20. `PATCH` без `Content-Length` отвечает `411`, с `Content-Length` больше 67108864 — `413` `upload_too_large`; в обоих случаях файл не меняется и тело не читается. Принятый чанк обновляет `updated_at` строки.
- E4-21. tar.gz из сжатых нулей, у которого распакованный размер больше 8 × размера файла, даёт `rejected`, `error_code=invalid_archive`. Разбор прекращается, когда счётчик превысил предел, skopeo не запускался.
- E4-22. OCI-архив, у которого дескрипторы в `index.json` без `platform`, а блоб конфигурации содержит `os=linux` и `architecture=amd64`, при `TARGET_ARCH=linux/amd64` доходит до `ready`. Тот же архив с `architecture=arm64` даёт `rejected` и `architecture_unsupported`. Вложенный индекс с манифестами `amd64` и `arm64` даёт `architecture_unsupported`.
- E4-23. Архив `docker save` с каталогами и символической ссылкой `layer.tar` на слой другого каталога проходит проверку и публикуется. Член с именем `../x` или `/etc/x` даёт `invalid_archive`. Ни один член не извлекается на диск воркера.
- E4-24. Образ в `uploading`, у которого `updated_at` старше 86400 секунд, после прохода `expire_stale_images` имеет `status=rejected`, пустой `error_code`, `error_message` «Загрузка не завершена в срок», файл удалён, в журнале `image.rejected`; `DELETE` этого образа отвечает `202`. Образ в `uploading` моложе суток не тронут. Образ в `validating` без активной задачи, старше 3600 секунд, становится `rejected` с «Обработка образа прервана», файл остаётся. Образ в `publishing` с активной задачей `image.publish` не тронут.
- E4-25. Воркер очищает `UPLOADS_ROOT/.tmp` при старте и удаляет временный подкаталог `copy` после завершения или остановки процесса.
- E4-26. `GET /api/admin/images` отвечает `{"items": [...]}`; у элемента есть `owner_id` и `owner_username`. `GET /api/images` по-прежнему отвечает массивом без этих ключей.

## Образ результата

Пользователь с флагом `is_user` или аварийная учётная запись отправляет `POST /api/images` с именем и размером файла. При свободной квоте он получает идентификатор и адрес `/api/tus/<id>`, затем дописывает оборванную загрузку чанками. Список показывает `uploading`, затем `validating` и `publishing`.

Воркер либо удаляет отклонённый архив и сохраняет причину отказа, либо публикует тег `imported` в `REGISTRY_URL` и записывает digest. Готовый образ виден владельцу в `GET`. Чужой образ для владельца выглядит как отсутствие. Администратор видит все образы и удаляет любой, на который нет ссылки.

Удаление ставит задачу. После неё тега в registry нет и строки нет. Контейнер приложения из этого этапа не появляется. Пока этап 5 не заменит тело `image_in_use`, ссылка приложения удаление не блокирует.

## Противоречия контракту

Задание этапа фиксирует одну команду copy с источником `docker-archive`. Раздел 9 контракта принимает архив docker save и архив OCI. Транспорт `docker-archive` читает `manifest.json` и не читает раскладку `index.json`. Этап не сужает контракт до docker save: архив с `manifest.json` идёт дословной командой задания, архив только с `index.json` идёт тем же copy, тем же флагом и тем же приёмником, источник — `oci-archive:<файл>`. Имена, коды и запреты контракта из-за этого не меняются.


# Этап 5. Рантайм

Граница этапа — таблица `apps` (очередь `jobs` определил этап 3), каталоги приложений, Docker SDK в процессе воркера, состояния карточки, логи, квоты запуска и диска, обработчик `quota.apply`. Контракт — `docs/00-locked-contract.md` от 2026-12-01, разделы 8, 10, 11, 13 и 14. Имена, коды и запреты этого файла этап не переименовывает.

Генерацию файлов nginx выполняет этап 6. Этап 5 только вызывает порт ниже. В тестах на его место ставится памятная заглушка `MemoryRouting`.

```python
class RoutingPort:
    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None
    def remove(self, app_id: UUID) -> None
```

`apply` при `running=True` ведёт трафик на контейнер. `apply` при `running=False` отдаёт страницу остановки с кодом 503. `remove` снимает маршрут приложения. Как именно этап 6 получает эти следствия из файлов nginx, здесь не описывается. Порт вызывает только воркер: обработчики задач и проход сверки маршрутов (этап 6). API порт не вызывает: у него нет доступа к `NGINX_APPS_DIR`, а файлы маршрутов пишет только воркер.

## Назначение

Этап запускает одно приложение одним контейнером из уже опубликованного образа и проводит его через остановку, перезапуск, замену образа и удаление.

Пользователь создаёт карточку и получает каталог данных сразу. Контейнер при создании не появляется. Старт, стоп, перезапуск, замена образа и удаление записывают намерение в строку `apps` и задачу в `jobs`. Воркер забирает задачу, говорит с Docker и после смены состояния контейнера вызывает `RoutingPort`. Падение при желаемом запуске приводит к отложенному автоперезапуску, пока счётчик не упрётся в предел. Администратор может остановить и удалить чужое приложение и не получает способа его запустить. Аварийная учётная запись при этом владеет своими приложениями: `POST /api/apps` и `POST /api/apps/{id}/start` для её строк проходят при `is_user` false.

## Что этап не делает

- Не генерирует файлы nginx, не выполняет `nginx -t` и не перезагружает nginx.
- Не принимает загрузку образа, не проверяет архив и не вызывает `skopeo`. Обработчики `image.publish` и `image.delete` пишет этап 4; этот этап только оставляет им строки в общей таблице `jobs` и диспетчер.
- Не заводит профили квот, переопределения и административные маршруты квот. Действующие пределы читает функцией `effective_limits(user)` этапа 3. События `quota.*` пишет этап 3.
- Не создаёт таблицу `audit_events` и не выполняет вход в AD. События приложений пишет функцией `audit.record` этапа 2.
- Не рисует кабинет и админку.
- Не собирает образ из Dockerfile, не поднимает реплики, не усыпляет контейнер без трафика, не считает биллинг, не выдаёт свой домен, не монтирует общий каталог двум приложениям, не публикует входящие TCP и UDP мимо HTTP, не запускает микро-ВМ, не хранит централизованную копию логов и не шифрует переменные отдельным хранилищем.
- Не внедряет переменную `PORT` и не подменяет команду или entrypoint образа.
- Не регистрирует `POST /api/admin/apps/{id}/start`.
- Не удаляет каталог пользователя, строку пользователя и образ в registry.
- Не добавляет значений `desired_state` и `runtime_status` сверх списков контракта.

## Элементы и их функциональность

### Таблица `apps`

Миграция этапа зависит от головы Alembic, в которой уже есть `users` и `images`.

| Столбец | Смысл |
|---|---|
| `id` | UUID v4, первичный ключ. В JSON, в имени каталога и в имени контейнера — каноническая строка с дефисами |
| `user_id` | владелец, внешний ключ на `users`, `ON DELETE RESTRICT` |
| `image_id` | образ, внешний ключ на `images`, `ON DELETE RESTRICT` |
| `slug` | нижний регистр, уникальный |
| `container_port` | целое 1–65535 |
| `data_path` | абсолютный путь внутри контейнера |
| `env` | JSON-массив объектов `{"name", "value"}`, порядок хранится |
| `desired_state` | `running` или `stopped` |
| `runtime_status` | `pending`, `starting`, `running`, `stopping`, `exited`, `failed` |
| `restart_failures` | целое, по умолчанию 0 |
| `restart_window_started_at` | `timestamptz`, начало текущего окна падений, иначе NULL |
| `running_since` | `timestamptz`, момент перехода в `running`, иначе NULL |
| `created_at`, `updated_at` | `timestamptz` UTC |

Ограничения CHECK удерживают оба состояния в списках контракта. Индекс по `user_id`, индекс по `image_id`, уникальный индекс по `slug`.

`restart_failures`, `restart_window_started_at` и `running_since` в JSON карточки не входят.

### Таблица `jobs`

Таблицу, её столбцы и индексы определил этап 3 (раздел «Таблица `jobs`»): индексы `jobs_one_active` и `jobs_claim_idx`. Этот этап её не создаёт и не меняет. Объект задачи лежит в `object_id`: у `app.*` это id приложения, у `quota.apply` — id пользователя. Столбцов `app_id` и `image_id` нет. Внешнего ключа у `object_id` нет: удаление строки приложения не должно срывать завершение задачи.

Этап 5 исполняет шесть видов: пять `app.*` и `quota.apply`. Остальные три вида в ту же таблицу записывают этапы 4 и 6, а диспетчер воркера вызывает их зарегистрированные обработчики. `payload` задач приложения: `actor_id` и `via` (`owner`, `admin`, `supervisor`). `payload` `quota.apply`: `user_id` и `disk_bytes`, как задачу ставит этап 3. Отложенный перезапуск ставит `run_after`.

Повтор той же операции для того же объекта вторую активную строку не создаёт: пара `kind` и `object_id` уникальна среди строк `pending` и `running`. Проверка в коде идёт под блокировкой транзакции, индекс страхует гонку: `IntegrityError` означает, что активная строка уже есть, и вызывающий код оставляет её.

### Каталоги

Путь тома берётся по разделу 7 контракта, от полей пользователя этапа 2. У пользователя с `ad_object_guid` это `VOLUMES_ROOT/<ad_object_guid>`. У аварийной учётной записи без `ad_object_guid` это `VOLUMES_ROOT/<user_id>`. Этап 5 каталог пользователя не создаёт и не удаляет. `VOLUMES_ROOT` в процессах `api` и `worker` имеет тот же абсолютный путь, что на хосте (этап 1): демон Docker разрешает источник монтирования на хосте.

Каталог приложения — `<том пользователя>/<app_id>`, где `app_id` — канонический UUID с дефисами. Права каталога `0777`: `os.chmod(path, 0o777)` вызывается явно, маска процесса на итог не влияет. Процесс в контейнере работает от uid, который задал образ (root, postgres, node), и каталог `0700` с чужим владельцем не дал бы ему писать в `data_path`. Чужих людей закрывает родитель: каталог пользователя `0700` (этап 2), а контейнеру монтируется только каталог приложения. Каталог создаётся в `POST /api/apps` до ответа, в той же успешной операции, что и строка. В контейнер монтируется только он, в путь `data_path`, на запись.

Удаление приложения удаляет этот подкаталог. Перед удалением путь проверяется: родитель равен тому пользователя, имя равно `str(app_id)`. Иной путь обработчик не удаляет и помечает задачу постоянным сбоем.

### Имя контейнера

Функция `container_name(app_id)` возвращает `app-` плюс `str(app_id)`: префикс и канонический UUID с дефисами, в нижнем регистре. Пример: приложение `550e8400-e29b-41d4-a716-446655440000` получает контейнер `app-550e8400-e29b-41d4-a716-446655440000`. Docker такое имя принимает.

Это же имя — хост upstream в файле маршрута этапа 6 (`set $dump_upstream app-<uuid>:<port>`). Формулировка контракта `app-<app_id>` и хост `app-<id>` — эта строка. Файл `NGINX_APPS_DIR/<32 hex>.conf` — только имя файла nginx, не имя контейнера.

### Карточка HTTP

Тело `POST /api/apps` и объект приложения в ответах:

- вход создания: `image_id`, `slug`, `container_port`, `data_path`, `env`;
- ответ: `id`, `user_id`, `username`, `image_id`, `slug`, `container_port`, `data_path`, `env`, `desired_state`, `runtime_status`, `url`, `created_at`.

`env` — массив объектов `{ "name", "value" }`. `url` равен `https://<slug>.<APPS_DOMAIN>` при `TLS_MODE=on` и `http://<slug>.<APPS_DOMAIN>` при `TLS_MODE=off`, без порта и без завершающего слэша. `created_at` — ISO 8601 с зоной UTC. Кабинет этапа 7 читает из этого объекта `url` и не собирает адрес сам.

`GET /api/apps` возвращает JSON-массив своих приложений. `GET /api/admin/apps` возвращает объект `{"items": [...]}`: все приложения той же формы плюс `owner_username` (равен `username`). Порядок обоих списков — `created_at` по убыванию, при равенстве по `id`.

Ошибка любого отказа этого этапа:

```json
{"error": {"code": "<code>", "message": "<текст>", "details": {}}}
```

`details` — объект. Пустой объект, если уточнять нечего. Для `validation_error` в `details.field` стоит имя поля: `tail`, `container_port`, `image_id`, `body`.

Изменяющие маршруты требуют сессию и заголовок `X-Requested-With: platform`. Без сессии — `401` `unauthenticated`. Без заголовка на изменении — `403` `forbidden`. `GET` заголовок не требует. Чужое приложение и чужой образ для владельца — `404` `not_found`. Пользователь без `is_admin` на `/api/admin/*` получает `403` `forbidden`.

Коды этого этапа, которые уже есть в контракте: `not_found`, `slug_taken`, `slug_invalid`, `quota_exceeded`, `image_not_ready`, `path_invalid`, `env_invalid`, `conflict`, `forbidden`, `unauthenticated`.

### Правила полей

Проверки создания идут в одном порядке, первое нарушение отвечает и строку не пишет.

1. Тело — JSON-объект с пятью полями. Иная форма — `422` `validation_error`.
2. `image_id` — UUID существующего образа этого пользователя. Чужой или отсутствующий — `404` `not_found`. Статус образа иной, чем `ready`, — `409` `image_not_ready`.
3. `slug` приводится к нижнему регистру. Он обязан совпасть с `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`. Запрещены `api`, `admin`, `www`, `apps`, `cabinet`, `registry`, `platform`, `mail`, `ftp`, `localhost`. Нарушение шаблона или запрет — `422` `slug_invalid`. Уже занятый в нижнем регистре — `409` `slug_taken`.
4. `container_port` — целое 1–65535. Иначе `422` `validation_error`.
5. `data_path` — абсолютный путь POSIX, не `/`, без сегмента `..`, и не сам каталог и не потомок `/proc`, `/sys`, `/dev`, `/run`, `/var/run`. Сравнение по сегментам `PurePosixPath`, поэтому `/runner` допустим, а `/run/x` нет. Иначе `422` `path_invalid`.
6. `env` — массив не длиннее 64. Имя совпадает с `^[A-Z_][A-Z0-9_]*$`. Значение — строка без символа NUL, длина в байтах UTF-8 не больше 8192. Повтор имени — тоже ошибка. Иначе `422` `env_invalid`.
7. Число строк пользователя меньше `max_apps`. Иначе `409` `quota_exceeded`.

Успех создания: `201`, `desired_state=stopped`, `runtime_status=pending`, каталог уже есть, контейнера нет, задачи `app.start` нет. API порт маршрутов не вызывает: страницу остановки для нового адреса пишет проход сверки маршрутов воркера (этап 6) в течение нескольких секунд.

`PUT /api/apps/{id}/image` принимает ровно `{"image_id": "<uuid>"}`. Чужой или отсутствующий образ — `404` `not_found`. Свой образ не в `ready` — `409` `image_not_ready`. Тот же `image_id`, что уже стоит в карточке, и он `ready`: ответ `200`, задача не создаётся, контейнер не трогается.

### Переходы

`desired_state` — намерение. `runtime_status` — наблюдение воркера. Автоперезапуск возможен только при `desired_state=running`.

| Вызов | Условие допуска | Что фиксирует API | Задача |
|---|---|---|---|
| `POST /api/apps/{id}/start` | свой образ `ready`; квота запуска вмещает ещё одно приложение | `desired_state=running`, счётчик падений обнулён, если прежде было `stopped` | `app.start` |
| `POST /api/apps/{id}/stop` | своя строка | `desired_state=stopped`, даже если контейнер уже вышел | `app.stop` |
| `POST /api/apps/{id}/restart` | своя строка и `desired_state=running`, образ `ready` | счётчик падений обнулён | `app.restart` |
| `PUT /api/apps/{id}/image` | свой `ready` образ, другой `image_id` | новый `image_id`; slug, `data_path`, каталог и `url` прежние | `app.replace_image` |
| `DELETE /api/apps/{id}` | своя строка | `desired_state=stopped` | `app.delete`, `via=owner` |
| `POST /api/admin/apps/{id}/stop` | любая существующая строка, сессия с `is_admin` | `desired_state=stopped` | `app.stop`, `via=admin` |
| `DELETE /api/admin/apps/{id}` | любая существующая строка, сессия с `is_admin` | `desired_state=stopped` | `app.delete`, `via=admin` |

Успех start, stop, restart, замены и административной остановки — `200` и объект приложения в том виде, в каком строка уже записана. Воркер к этому моменту может ещё не сменить `runtime_status`. Успех удаления — `204` с пустым телом; строка исчезает в обработчике, не в запросе.

Повторный start при уже `desired_state=running` и `runtime_status` в `starting` или `running` отвечает `200`, новую задачу и новую запись `app.start_requested` не добавляет. Start при `runtime_status=failed` отвечает `409` `conflict` и счётчик не обнуляет: из `failed` выводит только явный restart. Restart при `desired_state=stopped` отвечает `409` `conflict`.

Квота запуска считается до записи `desired_state=running`. В резерв входят приложения этого пользователя с `desired_state=running`, включая уже стоящие в `starting`, `running` и `failed`. Останавливаемое приложение с `desired_state=stopped` в резерв не входит, даже если контейнер ещё жив. Новое приложение добавляется к резерву, если его самого там ещё не было. Сравниваются три предела `effective_limits`:

- число таких приложений не выше `max_running_apps`;
- это число, умноженное на `cpu_millicores_per_app`, не выше `cpu_millicores_total`;
- это число, умноженное на `memory_bytes_per_app`, не выше `memory_bytes_total`.

Любое превышение — `409` `quota_exceeded`, `desired_state` остаётся прежним, задачи нет. Дисковый предел на старте не проверяется: его держит `quota.apply` и отказ сжатия этапа 3. `max_apps` на старте повторно не проверяется.

Создание и старт берут блокировку `pg_advisory_xact_lock` на первые 8 байт UUID пользователя как знаковый int64, затем заново считают предел и пишут строку или задачу.

### Контейнер

Воркер создаёт контейнер библиотекой Docker SDK (`docker.DockerClient` из `DOCKER_HOST`). Клиент Docker есть только в процессе воркера.

Образ — ссылка по digest из внутреннего registry: `{хост}/{REGISTRY_NAMESPACE}/{image_id}@{digest}`. Хост — `REGISTRY_URL` без схемы и без завершающего слэша. Столбец `images.digest` подставляется как есть, если начинается с `sha256:`, иначе к нему добавляется префикс `sha256:`. Тег `imported`, которым образ публикует этап 4, для запуска не используется. Перед созданием контейнера воркер выполняет `images.pull` этой ссылки.

Параметры `containers.create`, все передаются явно, где это перечислено:

- `name` — `container_name(app_id)`;
- `detach=True`;
- `network` — значение `PLATFORM_NETWORK`;
- `privileged=False`;
- `security_opt=["no-new-privileges:true"]` и больше ничего в `security_opt`, чтобы seccomp остался умолчанием Docker;
- `pids_limit=256`;
- `nano_cpus` — `cpu_millicores_per_app * 1_000_000` из действующей квоты на момент создания контейнера;
- `mem_limit` и `memswap_limit` — оба равны `memory_bytes_per_app`, поэтому лимит памяти не раздувается свопом;
- `volumes` — ровно одна пара: каталог приложения примонтирован в `data_path` в режиме `rw`;
- `environment` — только пары карточки, словарём;
- `restart_policy={"Name": "no"}`;
- `log_config` — `LogConfig(type="json-file", config={"max-size": "10m", "max-file": "3"})`: журнал Docker не растёт без предела;
- `storage_opt={"size": "1073741824"}` — только при `QUOTA_ENFORCEMENT=xfs` (корень Docker на XFS с `prjquota`, этап 1): предел записываемого слоя контейнера. Значение — константа кода `ROOTFS_WRITE_LIMIT_BYTES`; при `stat` параметр не передаётся.

Порты на хост не передаются: в вызове нет `ports` и нет `publish_all_ports`. Нет `cap_add`, нет `read_only`, нет своего `command` и `entrypoint`, нет сокета Docker и сети `host`. Корневая файловая система остаётся такой, какой её задал образ; её рост ограничен `storage_opt` при `xfs`. Если контейнер с этим именем уже есть, воркер удаляет его и создаёт заново.

Любое удаление контейнера — `remove(force=True, v=True)`: анонимные тома, которые Docker создаёт по `VOLUME` из конфигурации образа, не копятся на хосте. Образ, объявивший `VOLUME` вне `data_path`, получает такой том на время жизни контейнера: он вне квоты и не переживает пересоздание. Это нарушение контракта образа (раздел 2 контракта: постоянные файлы только в `data_path`), ответственность за него несёт автор образа; платформа поведение не меняет.

Лимит контейнера — предел на приложение. Суммарные CPU и память в вызов Docker не подставляются: они уже отсекли лишний старт.

### Проба готовности

Воркер состоит в сети `apps` (этап 1) и после запуска контейнера каждые 0,5 секунды пытается открыть TCP-соединение с `app-<app_id>:<container_port>`. Успех — `probe=ok`. Если за `PROBE_TIMEOUT_SECONDS` (по умолчанию 120 секунд) соединение не открылось, воркер записывает `probe=timeout`: приложение всё равно переводится в `running`, потому что процесс может начать слушать позже или не TCP; причина видна в логах и в `details.probe` события `app.started`. Если контейнер вышел во время пробы, проба прекращается и вызывается `record_crash`. Пока идёт проба, `runtime_status=starting`, порт получает `running=False`.

Проба убирает 502 в первые секунды после `running` и оставляет след, когда `container_port` указан неверно или процесс слушает `127.0.0.1`. Проверку «процесс слушает `0.0.0.0`», которую этап 4 оставил запуску, делает эта проба.

### Локальный кэш образов

`images.pull` кладёт слои образа в хранилище демона на хосте, и они остаются там. После `app.replace_image` (для прежнего образа) и `app.delete` воркер вызывает `images.remove(ссылка, force=False)` для ссылки `{хост}/{REGISTRY_NAMESPACE}/{image_id}@{digest}`. Этап 5 расширяет обработчик `image.delete` этапа 4: после стирания тега он вызывает то же удаление для ссылки удаляемого образа. Ошибка «образ используется» (другое приложение, остановленный контейнер) сбоем задачи не считается: копия уйдёт при следующем удалении. Отсутствие локальной копии (`404`, `not found`, `no such image`) тоже не сбой: стирать нечего. Без этого локальное хранилище растёт без учёта в квотах.

### Падения и задержки

Пока `desired_state=running` и наблюдаемый контейнер вышел, общая функция `record_crash` увеличивает `restart_failures`. Если к моменту выхода `running_since` уже длился не меньше `RESTART_WINDOW_SECONDS`, счётчик перед увеличением обнуляется, а окно начинается заново: это падение становится первым. Пока контейнер непрерывно в `running` дольше `RESTART_WINDOW_SECONDS`, супервизор обнуляет счётчик и `restart_window_started_at`, не дожидаясь следующего падения.

Если после увеличения счётчик достиг `RESTART_MAX_FAILURES`, `runtime_status=failed`, автоперезапуск прекращается, порт получает `apply(..., running=False)`, в журнал пишется `app.failed`. Иначе `runtime_status=exited`, порт получает `running=False`, и ставится одна задача `app.start` с `via=supervisor` и `run_after = now + задержка`.

Задержка в секундах для номера падения 1, 2, 3, 4, 5, 6 и далее: `1, 2, 4, 8, 16, 30`. Номер больше 6 остаётся на 30. Это ряд степеней двойки с потолком 30, поэтому шестой шаг равен 30, а не 32. Задержка выбирается только когда автоперезапуск ещё разрешён. При начальных значениях этапа 1 (`RESTART_MAX_FAILURES=5`, `RESTART_WINDOW_SECONDS=300`) пятое падение внутри окна переводит карточку в `failed` и задачу с задержкой 16 секунд не ставит. Оба числа читаются из `app.config`, этап их не дублирует своими константами в обход конфигурации.

Явный `POST .../restart` обнуляет `restart_failures` и `restart_window_started_at` в запросе, до задачи. Успешный start из `desired_state=stopped` делает то же: окно прошлого запуска закрыто. Start из `failed` это обнуление не выполняет.

Супервизор на каждом такте смотрит приложения с `desired_state=running` и `runtime_status=running`. Выход или отсутствие контейнера при отсутствии активной задачи `app.start`, `app.restart` и `app.replace_image` один раз вызывает `record_crash`. Пока статус уже `exited` или `failed`, повторный тик счётчик не растит. Политика перезапуска Docker равна `no`, поэтому движок не поднимает контейнер параллельно очереди.

`app.stop` ставит `desired_state=stopped` даже для уже вышедшего контейнера. Следующий тик автоперезапуск не планирует.

### Замена образа и удаление

`app.replace_image` при `desired_state=running` останавливает и удаляет прежний контейнер, создаёт новый с тем же именем, тем же каталогом, тем же портом и текущими переменными, по digest нового образа, после пробы готовности переводит карточку в `running` (условным `UPDATE`, как start), вызывает `apply(..., running=True)` и удаляет локальную копию прежнего образа. При `desired_state=stopped` обработчик удаляет старый контейнер, если он есть, новый не создаёт и вызывает `apply(..., running=False)`. Slug, каталог и `url` в обоих случаях остаются.

`app.delete` останавливает и удаляет контейнер, пытается удалить локальную копию образа, вызывает `RoutingPort.remove(app_id)` и не вызывает `apply`, удаляет подкаталог приложения, пишет журнал и удаляет строку `apps`. Каталог пользователя остаётся. Повторный `DELETE` при ещё живой строке и уже активной `app.delete` отвечает `204` и вторую задачу не создаёт. Повтор после исчезновения строки — `404` `not_found`.

Запись `running` во всех трёх обработчиках — условный `UPDATE apps SET runtime_status = 'running', running_since = now() WHERE id = :id AND desired_state = 'running'`. Ноль затронутых строк означает, что намерение сменилось: остановка пришла из другого потока, пока шёл запуск. Тогда созданный на этой попытке контейнер удаляется, статус становится `exited`, порт получает `running=False`, `app.started` не пишется, задача завершается успехом.

### Логи

`GET /api/apps/{id}/logs?tail=` возвращает `text/plain; charset=utf-8`, тело — совместный stdout и stderr без меток времени и без кадрирующих заголовков Docker.

Параметр `tail` отсутствует — читаются 200 строк. Целое от 1 до 2000 включительно — столько строк. Выше 2000, ниже 1 или не целое — `422` `validation_error`, Docker и сокет логов не вызываются. Строка приложения есть, а контейнера ещё не было или его уже удалили — `200` и пустое тело.

Процесс API клиент Docker не создаёт. После проверки прав он вызывает `ContainerLogPort.read(container_name, tail)`. Боевая поставка порта ходит по unix-сокету `/run/platform/logs.sock`, который слушает отдельный поток `logs` воркера: долгая задача чтение логов не задерживает. Том этого сокета смонтирован только в сервисы `api` и `worker`, контейнерам приложений он не отдаётся, порт на хост не публикуется. Запрос несёт заголовок `X-Internal-Token` со значением `SESSION_SECRET`. Воркер на сокете вызывает Docker SDK `logs(stdout=True, stderr=True, tail=tail)` нестриминговым вызовом и декодирует байты как UTF-8 с заменой ошибочных байтов. Несовпадение токена и обрыв сокета API превращает в `503` и тело `{"status":"unavailable"}`, тем же телом, каким этап 1 отвечает на сбой health. В тестах маршрута порт заменён заглушкой, сокет не нужен.

### `quota.apply`

Обработчик читает из payload `user_id` и `disk_bytes` и берёт каталог этого пользователя, не подкаталог приложения.

При `QUOTA_ENFORCEMENT=xfs` он вызывает исполняемый файл `xfs_quota` для этого каталога. Идентификатор проекта — `users.xfs_project_id` пользователя `user_id` (колонка этапа 3: выдана из последовательности один раз и не меняется; хэш из UUID не используется, потому что мог бы совпасть у двух пользователей). Имя проекта — `dump` и этот номер без разделителя. Файлы `/etc/projects` и `/etc/projid` — файлы хоста, смонтированные в `worker` (этап 1). Под межпроцессной блокировкой файла обработчик записывает в `/etc/projects` строку `<projid>:<каталог пользователя>`, в `/etc/projid` строку `dump<projid>:<projid>`, заменяя прежнюю строку с тем же номером, затем выполняет:

```text
xfs_quota -x -c "project -s dump<projid>" <VOLUMES_ROOT>
xfs_quota -x -c "limit -p bhard=<disk_bytes> dump<projid>" <VOLUMES_ROOT>
```

`disk_bytes` — голое десятичное число байт из payload. Ненулевой код — временный сбой задачи. Этап 5 предел в таблицах квот не откатывает: отказ уменьшить диск ниже занятого места уже дал этап 3 кодом `quota_shrink_rejected`, до постановки задачи.

При `QUOTA_ENFORCEMENT=stat` обработчик вызывает функцию размера каталога этапа 3 `directory_size` для каталога пользователя, сравнивает результат с `disk_bytes` и всё равно завершает задачу успехом. `xfs_quota` не запускается, `/etc/projects` и `/etc/projid` не пишутся. Жёсткий предел в этом режиме не обещается: приёмка жёсткого предела остаётся на `xfs`.

Иного значения `QUOTA_ENFORCEMENT` конфигурация этапа 1 не пропускает.

При `QUOTA_ENFORCEMENT=xfs` воркер при старте выполняет `xfs_quota -x -c 'state -p' <VOLUMES_ROOT>` и завершается ненулевым кодом с текстом причины, если проектные квоты на этом разделе не включены. Без проверки интерфейс показывал бы предел, который не действует. Отказ демона создать контейнер с `storage_opt` («корень Docker не на XFS с prjquota») — постоянный сбой задачи с этим текстом в `last_error`. При `stat` проверок нет.

### Захват

Платформа запускает один процесс воркера. За исполнение задач и чтение логов отвечают следующие потоки.

| Поток | Что делает | Виды задач |
|---|---|---|
| `general` | проход супервизора падений на каждом такте; проход сверки маршрутов (этап 6, раз в 5 секунд); уборщик (раз в 60 секунд); задачи | `app.stop`, `app.delete`, `quota.apply`, `nginx.reload` |
| `heavy` | долгие задачи | `image.publish`, `app.start`, `app.restart`, `app.replace_image` |
| `cleanup` | удаление после остановки обработки того же образа | `image.delete` |
| `logs` | слушает `/run/platform/logs.sock`, читает логи Docker | нет |

Долгая задача (загрузка образа в registry, `images.pull` на гигабайты, ожидание готовности до `PROBE_TIMEOUT_SECONDS`) не задерживает остановку, обнаружение падений, `nginx.reload` и чтение логов. Каждый поток со своим соединением с базой забирает не больше одной задачи за такт, видов своего набора, одним оператором:

```sql
UPDATE jobs
SET status = 'running',
    started_at = now(),
    attempts = attempts + 1
WHERE id = (
    SELECT id
    FROM jobs
    WHERE status = 'pending'
      AND kind = ANY(:kinds)
      AND (run_after IS NULL OR run_after <= now())
    ORDER BY created_at, id
    FOR UPDATE SKIP LOCKED
    LIMIT 1
)
RETURNING *;
```

Пустой результат — сон на `WORKER_POLL_SECONDS`. Временный сбой обработчика при `attempts < 3` возвращает строку в `pending` и пишет `last_error`. На третьем сбое статус становится `failed`. Постоянный сбой сразу ставит `failed` и дальше не повторяется. Падение контейнера приложения — не сбой задачи: `record_crash` планирует отдельную `app.start`, а текущая задача завершается успехом.

Временный сбой — ошибка соединения с демоном Docker, сетевой сбой `pull` и ненулевой код `xfs_quota`. Постоянный сбой — отсутствующая строка там, где она обязательна, чужой путь каталога при удалении, нечитаемый payload `quota.apply`. Исчезновение строки к моменту `app.delete` — успешное завершение, не ошибка.

При старте процесса воркер возвращает в `pending` все задачи, оставшиеся в `running` с `attempts < 3` (воркер единственный, поэтому они осиротели). При `attempts >= 3` такие строки становятся `failed`. Счётчик попыток этот ремонт не увеличивает.

Диспетчер по `kind` вызывает обработчик из словаря `app.worker.HANDLERS`; поток вызывает только обработчики видов своего набора. Обработчики одного приложения могут идти одновременно в разных потоках (`app.stop` в `general`, `app.start` в `heavy`): порядок решает условный `UPDATE` записи `running`. Этап 5 регистрирует свои шесть видов. Этап 4 регистрирует `image.publish` и `image.delete`. Этап 6 регистрирует `nginx.reload`. Тела чужих обработчиков этот документ не задаёт.

### Журнал

Вызов: `audit.record(actor_id, action, object_type, object_id, details)`. Время проставляет этап 2. `object_type` для всех действий этого этапа — `app`. В `details` нет значений `env`, паролей и содержимого архивов.

| Действие | Кто пишет | Когда |
|---|---|---|
| `app.created` | API | строка и каталог созданы |
| `app.start_requested` | API | принят start из `stopped` или из `exited` |
| `app.started` | воркер | `runtime_status` стал `running`, в том числе после restart и после автоперезапуска |
| `app.stop_requested` | API | принят stop владельца |
| `app.stopped` | воркер | `app.stop` дошёл до спокойного контейнера |
| `app.restart_requested` | API | принят restart |
| `app.image_replaced` | воркер | `app.replace_image` завершился успехом |
| `app.deleted` | воркер | `app.delete` с `via=owner`, до удаления строки |
| `app.failed` | воркер | счётчик достиг `RESTART_MAX_FAILURES` или задача старта исчерпала попытки |
| `admin.app_stopped` | API | принят административный stop |
| `admin.app_deleted` | воркер | `app.delete` с `via=admin`, до удаления строки |

Автоперезапуск пишет `app.started` с `details.automatic = true` и `actor_id` владельца. У каждого `app.started` в `details` есть `probe` (`ok` или `timeout`). Отдельного действия для завершения restart контракт не задаёт, и этап его не добавляет. У `quota.apply` действия журнала нет.

### Уборщик

Поток `general` раз в 60 секунд вызывает `run_janitor(db, now)` из `backend/app/janitor.py`. Она делает три вещи:

1. `expire_stale_images(db, now)` этапа 4.
2. Удаляет строки `sessions` с истёкшим `expires_at` или заполненным `revoked_at`, старше 7 суток.
3. Удаляет строки `jobs` в `succeeded` и `failed`, у которых `finished_at` (при пустом — `updated_at`) старше 30 суток.

Строки `audit_events` не удаляются: журнал — часть контракта. Числа 60 секунд, 7 и 30 суток — константы кода, переменных окружения для них нет.

### Занятость в `GET /api/me`

Верхний ключ пользователя в `GET /api/me` — `username`, не `name`. Объект занятой квоты — `quota.used`, не `quota.usage`. Этап 5 заполняет в `quota.used` четыре ключа по таблице `apps`: `apps` — число строк пользователя, `running_apps` — число с `desired_state=running`, `cpu_millicores` и `memory_bytes` — эти числа, умноженные на текущие пределы на приложение из `effective_limits`. Ключи `images` и `image_bytes` заполняет этап 4. Ключ `disk_bytes` заполняет этап 3.

### `image_in_use`

Функция `image_in_use(image_id)` этапа 4 с этого этапа возвращает истину, если есть строка `apps` с этим `image_id`, и ложь иначе. Удаление образа по-прежнему выполняет этап 4.

## Реализация

Файлы:

- `backend/app/runtime/routing.py` — класс `RoutingPort` с двумя методами из границы этапа; тела методов поднимают `NotImplementedError`. Здесь же тестовый `MemoryRouting`: он запоминает вызовы списком кортежей `("apply", app_id, slug, container_port, running)` и `("remove", app_id)`.
- `backend/app/runtime/containers.py` — `container_name`, сборка ссылки образа, `create` и `remove` через Docker SDK.
- `backend/app/runtime/logs.py` — `read_logs` и боевой `ContainerLogPort` поверх unix-сокета. Слушатель сокета (поток `logs`) поднимает `app/worker.py`.
- `backend/app/runtime/supervisor.py` — `record_crash` и проход супервизора.
- `backend/app/runtime/handlers.py` — шесть обработчиков.
- `backend/app/runtime/quota_job.py` — ветки `xfs` и `stat`, проверка `xfs` при старте.
- `backend/app/runtime/probe.py` — `wait_ready(container_name, port)`: проба TCP.
- `backend/app/janitor.py` — `run_janitor(db, now)`.
- `backend/app/api/apps.py` — маршруты владельца и два административных маршрута stop и delete. Списки и карточка собираются одной функцией.
- `backend/app/worker.py` — потоки `general`, `heavy` и `logs`, цикл захвата `claim_next_job(kinds)`, словарь `HANDLERS`, ремонт строк `running` при старте процесса. Сборка передаёт воркеру `NginxRouting` этапа 6. Тесты передают `MemoryRouting`.
- `backend/migrations/versions/*_apps.py` — таблица `apps`. Таблицу `jobs` создал этап 3.
- `backend/tests/test_runtime.py` — критерии ниже. Демон Docker и XFS тестам не нужны: клиент Docker и запуск `xfs_quota` подменяются.

Порядок `app.start` в воркере: перечитать строку; при `desired_state=stopped` выйти успехом; поставить `runtime_status=starting`; подтянуть образ по digest; удалить одноимённый контейнер, если есть; создать и запустить; выполнить пробу готовности; если осмотр показывает `running`, записать `running` и `running_since` условным `UPDATE` (раздел «Замена образа и удаление»), затем вызвать `apply(..., running=True)` и записать `app.started`; если контейнер уже вышел, вызвать `record_crash` и завершить задачу успехом.

Порядок `app.stop`: поставить `stopping`, если контейнер есть; остановить его с тайм-аутом 10 секунд и при необходимости снять с `kill`; контейнер после stop не удалять, чтобы логи ещё читались; если контейнера нет, Docker не обязателен; записать `exited`, очистить `running_since`, вызвать `apply(..., running=False)`, записать `app.stopped`.

Порядок `app.restart`: обнуление счётчика уже сделал API; дальше тот же путь, что у start, с пересозданием контейнера.

Сбой `mkdir` или `chmod` при создании удаляет появившийся подкаталог и откатывает строку. Ответ — `409` `conflict`. Отсутствующий каталог пользователя тоже даёт этот ответ и строку не оставляет: этап 5 том пользователя не заводит.

## Уточнения внутри контракта

1. Имя контейнера — `app-` плюс `str(uuid)`, то есть UUID с дефисами. Docker такое имя принимает. То же имя — хост upstream в файле маршрута этапа 6. Файл `NGINX_APPS_DIR/<32 hex>.conf` — только имя файла nginx, не имя контейнера.
2. Создание пишет `desired_state=stopped` и `runtime_status=pending`, контейнер не создаёт и Docker не вызывает. Каталог данных создаётся в этом же запросе. Страницу 503 для адреса карточки пишет воркер: проход сверки маршрутов (этап 6) находит приложение без файла и вызывает `apply(..., running=False)`. API порт не вызывает: файлы маршрутов пишет только воркер.
3. Задержки автоперезапуска — ровно `1, 2, 4, 8, 16, 30` секунд. Потолок 30 заменяет следующий шаг 32. Номер падения больше шести остаётся на 30.
4. Счётчик обнуляется в трёх случаях: непрерывный `running` дольше `RESTART_WINDOW_SECONDS`, явный restart, принятый start из `desired_state=stopped`. Start при `runtime_status=failed` счётчик не трогает и отвечает `409` `conflict`.
5. `stop` записывает `desired_state=stopped`, даже если контейнер уже вышел. Автоперезапуск после этого не ставится, потому что супервизор смотрит только `desired_state=running`.
6. В резерве квоты запуска стоят приложения с `desired_state=running`, включая `failed`. Лимит одного контейнера — `cpu_millicores_per_app` и `memory_bytes_per_app`. В Docker они попадают как `nano_cpus = миллиядра * 1_000_000` и `mem_limit = memswap_limit = memory_bytes_per_app`. Суммы отсекают старт и в вызов контейнера не подставляются.
7. `security_opt` содержит только `no-new-privileges:true`. Отдельная настройка seccomp не передаётся. `restart_policy` контейнера — `no`.
8. Чужой или отсутствующий образ на создании, старте, замене — `404` `not_found`. Свой образ не в `ready` — `409` `image_not_ready`. Это два разных исхода, не выбор реализации.
9. `tail` выше 2000, ниже 1 и нецелый `tail` — `422` и код `validation_error`. Тот же код у порта вне 1–65535 и у тела не той формы. В разделе 13 контракта этого кода нет; в файл контракта он не переносится. Рядом этап 3 уже использует его для чисел профиля.
10. Контейнера ещё не было — `GET .../logs` отвечает `200` и пустым текстом. Чтение выполняет воркер: сокет Docker смонтирован только у него, API создаёт задачу на жизненный цикл и сам демон не открывает. Доставка в публичный `GET` — unix-сокет `/run/platform/logs.sock` между `api` и `worker`. Новой переменной окружения и нового публичного маршрута для этого нет.
11. При `QUOTA_ENFORCEMENT=stat` задача `quota.apply` завершается успехом и `xfs_quota` не вызывает. Сравнение размера каталога с `disk_bytes` в этой ветке выполняется функцией `directory_size` этапа 3 и на статус задачи не влияет. Жёсткий предел обеспечивает только ветка `xfs`.
12. Одна активная задача приложения — пара `kind` и `app_id`. У `quota.apply` пара — вид и `user_id` из payload, потому что дисковая квота относится к каталогу пользователя. Захват — `SELECT ... FOR UPDATE SKIP LOCKED` внутри одного `UPDATE ... RETURNING`.
13. «Снять файл nginx» при удалении — это `RoutingPort.remove`. Этап 5 путь файла не знает. Остановка вызывает `apply(..., running=False)` и маршрут не снимает.
14. Администратор не получает маршрут запуска. `POST /api/admin/apps/{id}/stop` ставит `desired_state=stopped` и задачу `app.stop`. Отдельного состояния для нехватки памяти, кода выхода и чужой архитектуры нет: выход контейнера виден как `exited` или, после порога, как `failed`.
15. Поле адреса в JSON называется `url`. `GET /api/apps` — JSON-массив (его читает этап 7); `GET /api/admin/apps` — `{"items": [...]}` с `owner_username` (его читает этап 8).
16. Воркер — три потока (`general`, `heavy`, `logs`). Один последовательный цикл заставил бы остановку приложения, обнаружение падений и логи ждать загрузку образа на гигабайты.
17. Каталог приложения `0777`, каталог пользователя `0700`. Иначе приложение не от root не может писать в `data_path`.
18. Проба готовности TCP при `starting`. Контракт описывает статус `running`, но не момент перехода; проба не вводит новых состояний и нового кода.
19. Ротация журнала Docker, лимит записываемого слоя (при `xfs`), `remove(v=True)` и удаление локальной копии образа закрывают пути, по которым диск хоста рос вне квоты. Контракт требует только квоту на каталог пользователя; здесь она не расширяется, но и не обходится так легко.
20. Номер проекта XFS — `users.xfs_project_id` (этап 3).

## Критерии приёмки

Каждый критерий проверяется тестом в `backend/tests/test_runtime.py` без демона Docker и без файловой системы XFS, если явно не названо иное наблюдение. Заглушка маршрута — `MemoryRouting`.

- E5-01. Свой образ `ready`, все поля законны, приложений меньше `max_apps`. `POST /api/apps` отвечает `201`. В теле `desired_state=stopped`, `runtime_status=pending`, `slug` в нижнем регистре, `url` со схемой `http` при `TLS_MODE=off` и `https` при `TLS_MODE=on`. Каталог `<том>/<uuid с дефисами>` существует и имеет режим `0777`; каталог пользователя остался `0700`. Вызова Docker не было. Обработчик API не обращался к `RoutingPort` и не импортирует `app.nginx`. После прохода сверки маршрутов воркера `MemoryRouting` получил `apply` с `running=False`. В журнале одна запись `app.created`.
- E5-02. У пользователя уже `max_apps` строк. `POST /api/apps` отвечает `409` `quota_exceeded`. Новой строки и нового каталога нет.
- E5-03. Slug `api` и slug `-bad` дают `422` `slug_invalid`. Строка не создаётся.
- E5-04. Первое приложение со slug `Ab` сохраняется как `ab`. Второе с slug `AB` отвечает `409` `slug_taken`.
- E5-05. `data_path` равный `/`, `/proc/self`, `/run/x` или `/data/../etc` даёт `422` `path_invalid`. Путь `/data` и путь `/runner` проходят эту проверку.
- E5-06. 65-я пара, имя `a`, значение с NUL и значение длиной 8193 байта дают `422` `env_invalid`. 64 пары с именем по шаблону и значением в 8192 байта проходят.
- E5-07. `container_port` `0` и `65536` дают `422` `validation_error` и `details.field=container_port`.
- E5-08. Свой образ в `uploading` на `POST /api/apps` и на `POST .../start` даёт `409` `image_not_ready`. Каталог создания не появляется, `desired_state` существующей остановленной карточки не становится `running`, задачи нет.
- E5-09. Уже `max_running_apps` приложений с `desired_state=running`. Следующий start отвечает `409` `quota_exceeded`, его `desired_state` остаётся `stopped`.
- E5-10. `cpu_millicores_per_app=1000`, `cpu_millicores_total=2000`, `max_running_apps` не меньше 3. Третий start отвечает `409` `quota_exceeded`.
- E5-11. `memory_bytes_per_app=1073741824`, `memory_bytes_total=2147483648`, `max_running_apps` не меньше 3. Третий start отвечает `409` `quota_exceeded`.
- E5-12. Допущенный start отвечает `200`, пишет `desired_state=running`, одну задачу `app.start` и `app.start_requested`. После обработчика `runtime_status=running`, в журнале есть `app.started`, `MemoryRouting` получил `apply` с `running=True`. Вызов `containers.create` получил имя `container_name`, сеть `PLATFORM_NETWORK`, `privileged=False`, `security_opt=["no-new-privileges:true"]`, `pids_limit=256`, `nano_cpus` равный миллиядрам на приложение, умноженным на `1000000`, `mem_limit` и `memswap_limit` равные `memory_bytes_per_app`, одну монтировку каталога в `data_path`, переменные карточки, `restart_policy` с именем `no`, ссылку образа с digest. Параметров публикации портов в вызове нет.
- E5-13. Для известного UUID имя контейнера равно `app-` плюс `str(uuid)`, с дефисами, и совпадает с хостом upstream этапа 6 (`set $dump_upstream`). Каталог на диске назван тем же UUID с дефисами, без префикса `app-`. Поле `id` в JSON содержит дефисы. Имя файла `NGINX_APPS_DIR/<32 hex>.conf` контейнером не является.
- E5-14. При `desired_state=running` последовательные выходы дают задачи `app.start` с задержками `1`, `2`, `4`, `8`, `16` и `30` секунд, когда `RESTART_MAX_FAILURES` это позволяет. При `RESTART_MAX_FAILURES=5` пятое падение внутри окна пишет `runtime_status=failed`, `app.failed` и `apply` с `running=False`. Следующей задачи `app.start` нет.
- E5-15. Контейнер остаётся `running` дольше `RESTART_WINDOW_SECONDS` при ненулевом счётчике. Счётчик становится 0. Следующее падение планирует задержку 1 секунду.
- E5-16. `POST .../restart` при `desired_state=running` обнуляет счётчик, отвечает `200` и оставляет одну задачу `app.restart` плюс запись `app.restart_requested`. Тот же маршрут при `desired_state=stopped` отвечает `409` `conflict`, счётчик и `desired_state` не меняет, задачу не создаёт.
- E5-17. Контейнер уже в `exited`, `desired_state` ещё `running`. `POST .../stop` отвечает `200`, пишет `desired_state=stopped` и `app.stop_requested`. Обработчик оставляет `runtime_status=exited`, вызывает `apply` с `running=False` и пишет `app.stopped`. Следующий тик супервизора задачу `app.start` не создаёт.
- E5-18. `PUT` с чужим `image_id` отвечает `404` `not_found`. `PUT` со своим образом не в `ready` отвечает `409` `image_not_ready`, прежний `image_id` сохранён. `PUT` со своим другим образом `ready` при `desired_state=running` сохраняет `slug`, каталог и `url`, пересоздаёт контейнер и вызывает `apply` с `running=True`, в журнале есть `app.image_replaced`. Тот же `PUT` при `desired_state=stopped` контейнер не запускает.
- E5-19. `DELETE` владельца снимает контейнер, вызывает `MemoryRouting.remove`, удаляет подкаталог приложения, удаляет строку и пишет `app.deleted`. Каталог пользователя на месте. Ответ первого запроса — `204`.
- E5-20. `GET .../logs` без `tail` запрашивает 200 строк и отдаёт `text/plain`. `tail=2001` и `tail=0` отвечают `422` `validation_error`, порт логов не вызывается. У строки без контейнера ответ `200` и тело пустое. Процесс обработчика API клиент Docker не создаёт; `logs` у поддельного Docker вызывает функция воркера.
- E5-21. `quota.apply` при `QUOTA_ENFORCEMENT=xfs` запускает `xfs_quota` с каталогом пользователя, с номером проекта `users.xfs_project_id` (имя `dump<N>`) и с `disk_bytes` из payload; задача становится `succeeded`. При `QUOTA_ENFORCEMENT=stat` `xfs_quota` не запускается, `directory_size` вызывается для каталога пользователя, задача `succeeded` даже когда размер каталога больше `disk_bytes`.
- E5-22. Повторная постановка `app.start` при уже активной `app.start` того же `app_id` оставляет одну строку. Две транзакции захвата по оператору с `FOR UPDATE SKIP LOCKED`: вторая не получает идентификатор, уже взятый первой.
- E5-23. `POST /api/admin/apps/{id}/start` отсутствует в маршрутах и отвечает `404`. `POST /api/admin/apps/{id}/stop` для чужого приложения отвечает `200`, пишет `desired_state=stopped` и `admin.app_stopped`.
- E5-24. Владелец на чужой `id` получает `404` `not_found` для `GET`, `start` и `logs`. Сессия без `is_admin` на `GET /api/admin/apps` получает `403` `forbidden`. Сессия администратора получает объект `{"items": [...]}`, в котором есть чужое приложение, его `username` и `owner_username`.
- E5-25. Временная ошибка демона на `app.start` возвращает задачу в `pending`, пока `attempts` меньше 3, затем переводит её в `failed`, карточку в `runtime_status=failed` и пишет `app.failed`. Строка, оставшаяся в `running` с `attempts` меньше 3, после старта процесса воркера снова `pending`.
- E5-26. `image_in_use(image_id)` возвращает истину, пока ссылка в `apps` есть, и ложь после удаления строки.
- E5-27. В `environment` контейнера нет `PORT`, если этой пары нет в карточке. В `details` записей журнала этого этапа нет значений `env`.
- E5-28. Приложение с `desired_state=running` и `runtime_status=failed` занимает место в `max_running_apps`: start следующего отвечает `409` `quota_exceeded`, пока неуспешное не остановлено.
- E5-29. `GET /api/apps` — JSON-массив только своих приложений, у элемента есть `url`. После создания и старта `GET /api/me` содержит верхний ключ `username` и объект `quota.used` с согласованными `apps`, `running_apps`, `cpu_millicores` и `memory_bytes`. Ключей `name` и `quota.usage` в этом теле нет. `images` и `image_bytes` заполняет этап 4, `disk_bytes` — этап 3.
- E5-30. `POST /api/apps` без `X-Requested-With: platform` отвечает `403` `forbidden` и строку не создаёт. `GET .../logs` с сессией и без этого заголовка доходит до чтения и не отвечает `403` из-за заголовка.

- E5-31. Пока в потоке `heavy` поддельный `images.pull` не вернул управление, в потоке `general` выполняется `app.stop`, проход супервизора идёт, а `logs.sock` отвечает. Поток `general` не берёт `app.start`, поток `heavy` не берёт `app.stop`.
- E5-32. После запуска контейнера воркер пробует TCP `app-<id>:<container_port>` каждые 0,5 секунды. Пока соединение не открылось, `runtime_status=starting` и `apply(..., running=True)` не вызван. Открылось — `running`, `app.started.details.probe=ok`. Время ожидания истекло — `running`, `probe=timeout`. Контейнер вышел во время пробы — `record_crash`, `running` не записан.
- E5-33. `app.stop` записал `desired_state=stopped` между запуском контейнера и записью `running`: условный `UPDATE` затронул 0 строк, созданный контейнер удалён, `runtime_status=exited`, порт получил `running=False`, `app.started` не записан, задача `succeeded`.
- E5-34. `containers.create` получил `log_config` с типом `json-file`, `max-size=10m` и `max-file=3`. При `QUOTA_ENFORCEMENT=xfs` в вызове есть `storage_opt={"size": "1073741824"}`, при `stat` параметра нет. Каждое удаление контейнера вызвано с `force=True` и `v=True`.
- E5-35. После `app.delete` и `app.replace_image` вызван `images.remove` для ссылки прежнего образа без `force`; ошибка «образ используется» задачу не валит. `handle_image_delete` после стирания тега вызывает `images.remove` для ссылки удаляемого образа.
- E5-36. `run_janitor` вызывает `expire_stale_images`, удаляет `sessions` с истёкшим или отозванным сроком старше 7 суток и `jobs` в `succeeded` и `failed` старше 30 суток. Действующая сессия, моложе 7 суток и активная задача не тронуты. Строки `audit_events` не тронуты.
- E5-37. При `QUOTA_ENFORCEMENT=xfs` и выключенных проектных квотах на `VOLUMES_ROOT` (`xfs_quota ... state -p` показывает их выключенными) процесс воркера завершается ненулевым кодом, в stderr есть причина. При `stat` проверка не выполняется.
- E5-38. Задача в `running`, оставшаяся после остановки процесса воркера, при старте нового процесса становится `pending` (при `attempts < 3`). Второй процесс воркера этим документом не поддерживается: сервис `worker` в compose имеет одну реплику.

## Образ результата

У пользователя с томом и готовым образом появляется карточка: строка в `apps`, пустой подкаталог, `desired_state=stopped`, `runtime_status=pending`, `url`; страницу остановки воркер пишет при ближайшей сверке маршрутов. Контейнера ещё нет.

Старт, который вмещается в квоту, одной задачей воркера поднимает непривилегированный контейнер в `PLATFORM_NETWORK` без опубликованных портов, с лимитами действующей квоты и одной монтировкой. Имя контейнера — `app-` и UUID с дефисами, то же, что хост upstream этапа 6. После выхода в `running` порт получает `running=True`.

Остановка записывает намерение `stopped` и гасит автоперезапуск, в том числе если процесс уже завершился. Серия падений при желаемом запуске ждёт `1`, `2`, `4`, `8`, `16` и далее не дольше `30` секунд, а после `RESTART_MAX_FAILURES` внутри окна оставляет `failed`, пока пользователь явно не вызовет restart. Замена образа сохраняет slug, каталог и адрес и пересоздаёт контейнер только когда намерение — `running`. Удаление забирает контейнер, маршрут, подкаталог и строку и оставляет каталог пользователя.

Логи публичного `GET` приходят из Docker через воркер. `quota.apply` на `xfs` выставляет project quota каталогу пользователя, на `stat` успешно заканчивается без `xfs_quota`. Очередь отдаёт задачу одному захвату `FOR UPDATE SKIP LOCKED` и не держит две активные задачи одного вида на одно приложение. Администратор останавливает чужое приложение тем же намерением `stopped` и отдельного маршрута запуска не имеет.

## Противоречия контракту

Противоречие одно. Раздел 13 не содержит код `validation_error`, а этап отвечает им с HTTP `422` на `tail` вне 1–2000, на `container_port` вне 1–65535 и на тело не той формы. Отдельного кода контракта для этих проверок нет. В `docs/00-locked-contract.md` код не добавляется.

Остальные решения этого файла — уточнения формулировок разделов 8, 10 и 11. Они список кодов, имён маршрутов и запретов контракта не заменяют.


# Этап 6. Маршруты nginx

Граница этапа — раздел 16 контракта: генерация файлов приложений, проверка, перезагрузка, страница остановки, WebSocket. Имена, коды и запреты взяты из `docs/00-locked-contract.md`. Этап их не переименовывает.

## Назначение

Этап публикует приложение по адресу из раздела 1: `https://<slug>.<APPS_DOMAIN>` при `TLS_MODE=on` и `http://<slug>.<APPS_DOMAIN>` при `TLS_MODE=off`.

Воркер пишет один server-блок на приложение. Пока `runtime_status` равен `running`, блок проксирует на контейнер в сети `PLATFORM_NETWORK`. В любом другом `runtime_status` тот же адрес остаётся в nginx и отдаёт `nginx/stopped.html` с кодом 503. После записи или удаления файла воркер ставит задачу `nginx.reload`: внутри контейнера `NGINX_CONTAINER_NAME` выполняется `nginx -t`, и только при нулевом коде — `nginx -s reload`. Файлы маршрутов — следствие таблицы `apps`, а не накопление вызовов: проход сверки воркера раз в 5 секунд приводит каталог к ожидаемому состоянию (раздел «Сверка маршрутов»).

Воркер вызывает порт:

```python
class RoutingPort:
    def apply(self, app_id: UUID, slug: str, container_port: int, running: bool) -> None: ...
    def remove(self, app_id: UUID) -> None: ...
```

`running=True` передаётся только когда `runtime_status` уже равен `running`. Порт сам статус не читает и контейнер не создаёт.

Опубликованный адрес доступен без входа через AD. Registry и сокет Docker через nginx не публикуются.

## Что этап не делает

- Не запускает, не останавливает и не переименовывает контейнер. Не добавляет сетевой псевдоним. Не публикует порты контейнера на хост. Флаги создания контейнера остаются правилом раздела 11.
- Не реализует переходы `desired_state` и `runtime_status` и не обрабатывает виды `app.start`, `app.stop`, `app.restart`, `app.replace_image`, `app.delete`. Эти обработчики вызывают порт.
- Не захватывает задачи и не меняет правило захвата `FOR UPDATE SKIP LOCKED` (оно у этапа 5). Этап добавляет обработчик вида `nginx.reload`, частичный уникальный индекс одной активной такой задачи и проход сверки маршрутов, который запускает поток `general` воркера.
- Не меняет server кабинета, кроме `location /api/tus/` и предела тела запроса.
- Не выпускает сертификат, не правит DNS и не слушает одновременно 80 и 443 у одного приложения. Редиректа с 80 на 443 нет.
- Не ставит перед приложением аутентификацию AD, `auth_request` и `auth_basic`.
- Не добавляет виды задач, коды ошибок HTTP и действия журнала. Отдельной записи аудита для `nginx.reload` контракт не требует.
- Не проксирует TCP и UDP. Не публикует `REGISTRY_URL` и не монтирует сокет Docker в контейнер nginx.
- API не вызывает порт, Docker и `nginx -s reload`. Задачу создаёт воркер.

## Элементы и их функциональность

### RoutingPort

`apply` записывает файл маршрута приложения и ставит одну задачу `nginx.reload`, если активной задачи этого вида ещё нет.

`remove` удаляет файл этого приложения и ставит задачу по тому же правилу.

Оба метода возвращают `None`. Неверные аргументы дают `RoutingConfigError` из `app.nginx.errors` до записи файла и до постановки задачи. Предыдущий файл при этом остаётся.

Вызовы со стороны воркера, после фиксации карточки приложения:

| Событие | Вызов |
| --- | --- |
| Создание, `runtime_status=pending` | проход сверки вызывает `apply(..., running=False)`: API файлов не пишет |
| `runtime_status` стал `running` | `apply(..., running=True)` |
| `runtime_status` равен `starting`, `stopping`, `exited` или `failed` | `apply(..., running=False)` |
| `app.delete` снял контейнер | `remove(app_id)` |
| Контейнер создан заново и снова `running` | `apply(..., running=True)` |

`desired_state` порт не получает. Страница остановки завязана на фактический `runtime_status`, как в разделе 12.

`apply(..., running=True)` вызывается после перехода в `running` и пробы готовности (этап 5). Имя контейнера nginx резолвит во время запроса через `resolver` Docker (см. шаблон), поэтому `nginx -t` и запуск nginx не зависят от того, есть ли контейнер в сети в этот момент.

### Файл маршрута

Каталог — `NGINX_APPS_DIR`. Имя файла — `<32 строчных hex app_id>.conf`, дефисов в имени файла нет. Один `app_id` — один файл. Повторный `apply` перезаписывает его.

Хост upstream (в `set $dump_upstream`) — имя контейнера из раздела 10: `app-` и каноническая запись UUID, с дефисами, в нижнем регистре, как `str(UUID)` и текст UUID в PostgreSQL. Отдельного блока `upstream {}` этап не создаёт.

`server_name` — `<slug>.<APPS_DOMAIN>`.

### Шаблон

Единственный шаблон маршрута — `nginx/app.conf.template`. Рендер заменяет фиксированные маркеры `__ИМЯ__` методом замены строки. Jinja, `str.format`, `eval` и подстановка оболочки не используются. Весь `nginx.conf` через `envsubst` не прогоняется: иначе будут испорчены `$host` и остальные переменные nginx.

Slug к моменту вызова уже удовлетворяет выражению контракта. Порт — целое 1–65535. Рендер проверяет это снова и отбрасывает значения, способные закрыть директиву.

### Страница остановки

Файл репозитория `nginx/stopped.html`. В контейнере nginx он доступен как `/usr/share/nginx/dump/stopped.html`. Видимый текст body и заголовок title — ровно фраза `приложение остановлено`. Других слов нет.

При `running=False` любой путь, включая путь страницы, отвечает 503 и этим телом. `proxy_pass` в файле отсутствует. `server_name` сохраняется: остановленное приложение остаётся в nginx.

### Задача nginx.reload

Вид задачи — `nginx.reload`. Объект задачи — один платформенный nginx, не приложение. Полезной нагрузки с `app_id` нет: обработчик проверяет каталог целиком.

Активная задача — строка со статусом `pending` или `running`. Вторая активная строка этого вида не создаётся. Статусы `succeeded` и `failed` новую задачу не блокируют.

Обработчик внутри контейнера `NGINX_CONTAINER_NAME`:

1. `nginx -t`
2. при коде 0 — `nginx -s reload`

Ненулевой код `nginx -t` оставляет уже загруженную конфигурацию процесса и помечает задачу `failed`. Сигнал reload не отправляется. Два обработчика этого вида не исполняют эти команды параллельно.

### Предел тела

Воркер задаёт `client_max_body_size` в каждом блоке `server` приложения по переменной `NGINX_APP_MAX_BODY_SIZE`. По умолчанию действует `256m` (256 МиБ на всё тело запроса). После изменения `.env` пересоздайте воркер. При сверке он обновит и существующие маршруты.

Предел кабинета считается так:

```text
limit = 2147483648
limit = max(limit, max_image_bytes каждого профиля)
limit = max(limit, каждое непустое max_image_bytes персонального переопределения)
```

Пустое переопределение означает значение профиля и в максимум отдельно не подставляется. Результат пишется одной директивой `client_max_body_size <байт>;` без суффикса. Большой предел стоит только в `location /api/tus/` кабинета; остальной `/api/` и статика ограничены `1m`, остальные директивы зоны кабинета не меняются. Он не становится пределом приложений.

### WebSocket и TLS

У работающего приложения: `proxy_http_version 1.1`, заголовки `Host`, `X-Forwarded-For`, `X-Forwarded-Proto`, `Upgrade`, `Connection`. Карта в контексте `http` переводит пустой `Upgrade` в `Connection: close`, а непустой — в `upgrade`.

`TLS_MODE=on`: у приложения `listen 443 ssl` и сертификат `TLS_CERT_PATH` / `TLS_KEY_PATH`. `TLS_MODE=off`: `listen 80` и директив сертификата нет.

В главном контексте `nginx.conf` стоит `worker_shutdown_timeout 3600s;`. После reload старые worker-процессы держат открытые соединения; при `proxy_read_timeout 3600s` и частых reload (каждый перезапуск приложения любого пользователя) они копились бы без предела. Теперь старый процесс закрывается не позже чем через час.

## Реализация

Воркер читает `NGINX_APP_MAX_BODY_SIZE`, `NGINX_APPS_DIR`, `NGINX_CONTAINER_NAME`, `APPS_DOMAIN`, `CABINET_DOMAIN`, `TLS_CERT_PATH`, `TLS_KEY_PATH`, `TLS_MODE`, `PLATFORM_NETWORK`. `TLS_MODE` — только `on` или `off`.

Импорты модулей, включая Docker SDK, стоят в начале файла. Внутри функций импортов нет. Модуль `app.nginx.control` импортирует Docker SDK и подключается только процессом `python -m app.worker`. API его не импортирует.

### Файлы

| Путь | Роль |
| --- | --- |
| `nginx/app.conf.template` | Шаблон server-блока приложения |
| `nginx/stopped.html` | Тело ответа 503 |
| `nginx/nginx.conf` | Карта WebSocket, `resolver`, `worker_shutdown_timeout`, `include` каталога приложений и `location /api/tus/` кабинета (предел тела через `include`, `proxy_request_buffering off`) |
| `NGINX_APPS_DIR/00-placeholder.conf` | Комментарий, чтобы пустой glob не определял исход `nginx -t`. `remove` его не удаляет |
| `NGINX_APPS_DIR/cabinet-body.directive` | Одна директива предела загрузки образа. Начальное значение в репозитории — `2147483648` |
| `NGINX_APPS_DIR/.reload-ok` | Отпечаток каталога на момент последнего успешного reload. В glob `*.conf` не входит |
| `backend/app/nginx/errors.py` | `RoutingConfigError` |
| `backend/app/nginx/render.py` | Проверка аргументов и замена маркеров |
| `backend/app/nginx/routing.py` | `RoutingPort` |
| `backend/app/nginx/jobs.py` | Постановка `nginx.reload` без импорта Docker |
| `backend/app/nginx/body_limit.py` | Чистая функция предела кабинета |
| `backend/app/nginx/handler.py` | Обработчик `nginx.reload` |
| `backend/app/nginx/reconcile.py` | `reconcile_routes(db, port, now)`: сверка маршрутов |
| `backend/app/nginx/control.py` | `DockerNginxControl` |
| миграция Alembic этапа | Частичный уникальный индекс одной активной `nginx.reload` |
| `backend/tests/test_nginx_routing.py` | Рендер, запись, удаление, отказы подстановки |
| `backend/tests/test_nginx_reload.py` | Очередь, коды `nginx -t` и reload, сериализация |
| `backend/tests/test_nginx_body_limit.py` | Формула предела |
| `backend/tests/test_nginx_reconcile.py` | Сверка маршрутов и повтор reload |

Таблицу `jobs` определил этап 3: у `nginx.reload` `object_id` пуст. Ниже «вид» и «статус» — это вид и статус контракта. Вторая пара столбцов не заводится.

Индекс `jobs_nginx_reload_one_active`: уникальность вида при статусе `pending` или `running`. Конфликт вставки означает, что активная задача уже есть. `apply` и `remove` в этом случае файл всё равно сохраняют, а исключение наружу не выпускают.

### Каталоги в контейнерах

Воркер и nginx монтируют один и тот же хост-каталог в абсолютный путь `NGINX_APPS_DIR`. Запись идёт внутри этого каталога: временный файл `.` + hex + `.conf.part`, затем `os.replace` на `<hex>.conf`. Имя `*.conf.part` в `include` каталога не входит. Каталог создаётся при первом `apply`, если его нет.

`nginx/nginx.conf` содержит ровно одну строку включения приложений:

```nginx
include __NGINX_APPS_DIR__/*.conf;
```

Маркер `__NGINX_APPS_DIR__` заменяется значением переменной один раз при старте контейнера nginx, той же заменой строки. Остальной текст `nginx.conf`, включая `$host` и карту, не обрабатывается `envsubst`.

В server кабинета перед `location /api/` добавляется `location /api/tus/`: единственный маршрут, по которому идёт образ.

```nginx
location /api/tus/ {
    include __NGINX_APPS_DIR__/cabinet-body.directive;
    proxy_request_buffering off;
    proxy_http_version 1.1;
    proxy_read_timeout 3600s;
    client_body_timeout 300s;
    proxy_pass http://api:8000;
    # остальные proxy_set_header те же, что у location /api/
}
```

`proxy_request_buffering off`: по умолчанию nginx принял бы тело запроса целиком во временный файл и только потом отдал бы его API. Для чанка в десятки мегабайт это лишняя запись на диск и задержка. `location /api/` остальных маршрутов несёт `client_max_body_size 1m` (этап 1): иначе анонимный `POST /api/session` принимал бы тело в гигабайты, а API разбирает его JSON в памяти.

Файл `cabinet-body.directive` не попадает в glob `*.conf`.

Контейнер nginx монтирует `nginx/stopped.html` в `/usr/share/nginx/dump/stopped.html` только для чтения. Контейнер nginx подключён к сети `PLATFORM_NETWORK` и не получает `/var/run/docker.sock`. Сокет остаётся смонтированным только в воркер.

### Проверка аргументов

`render_app_config` отклоняет вызов, если выполняется хотя бы одно условие:

- `app_id` не экземпляр `UUID`;
- `running` не экземпляр `bool`;
- `container_port` — `bool` либо не `int`, либо вне 1–65535;
- `slug` не совпадает с `^[a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?$`;
- `slug` входит в список `api`, `admin`, `www`, `apps`, `cabinet`, `registry`, `platform`, `mail`, `ftp`, `localhost`;
- `<slug>.<APPS_DOMAIN>` в нижнем регистре совпадает с `CABINET_DOMAIN` в нижнем регистре;
- полное `server_name` длиннее 253 символов;
- `APPS_DOMAIN` пуст, содержит не-ASCII, перевод строки, пробел, `"`, `'`, `;`, `#`, `{`, `}`, `$` или `__`, либо не состоит из букв, цифр, точек и дефисов;
- `TLS_MODE=on`, а путь сертификата или ключа не абсолютный либо содержит те же запрещённые знаки и пробел;
- подставляемое значение содержит `__`.

Сообщение `RoutingConfigError` не содержит паролей и содержимого архива.

### Шаблон `nginx/app.conf.template`

```nginx
server {
    __LISTEN_DIRECTIVE__
    server_name __SERVER_NAME__;
__SSL_DIRECTIVES__
__SERVER_EXTRA__
    location / {
__LOCATION_BODY__
    }
}
```

Маркеры заменяются целиком. После замены в тексте не остаётся последовательности `__` + заглавные латинские буквы, цифры или `_` + `__`. Последовательности `$host`, `$proxy_add_x_forwarded_for`, `$scheme`, `$http_upgrade`, `$dump_connection_upgrade`, `$dump_upstream` остаются.

`__LISTEN_DIRECTIVE__`:

- `TLS_MODE=on` — `listen 443 ssl;`
- `TLS_MODE=off` — `listen 80;`

`default_server`, `http2` и вторая директива `listen` не добавляются.

`__SSL_DIRECTIVES__` при `TLS_MODE=on`:

```nginx
    ssl_certificate "__TLS_CERT_PATH__";
    ssl_certificate_key "__TLS_KEY_PATH__";
```

Пути уже проверены и подставлены до вставки фрагмента. При `TLS_MODE=off` фрагмент пуст.

`__SERVER_NAME__` — `<slug>.<APPS_DOMAIN>` без порта и без завершающей точки.

### Ветка running=True

`__SERVER_EXTRA__` содержит `client_max_body_size` и переменные телеметрии. В `__LOCATION_BODY__` попадает следующий блок.

```nginx
        set $dump_upstream __UPSTREAM_HOST__:__UPSTREAM_PORT__;
        proxy_pass http://$dump_upstream;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $dump_connection_upgrade;
        proxy_connect_timeout 600s;
        proxy_send_timeout 600s;
        proxy_read_timeout 3600s;
        client_body_timeout 600s;
        send_timeout 600s;
```

`__UPSTREAM_HOST__` — `app-` + канонический UUID. `__UPSTREAM_PORT__` — десятичное представление порта, без кавычек и без пути. После порта нет слэша: исходный URI уходит в контейнер как есть (при `proxy_pass` с переменной и без пути nginx передаёт URI запроса без изменений). Адрес лежит в переменной, а не прямо в `proxy_pass`, чтобы nginx резолвил имя контейнера во время запроса, а не при загрузке конфигурации.

В контексте `http` файла `nginx/nginx.conf`, один раз:

```nginx
map $http_upgrade $dump_connection_upgrade {
    default upgrade;
    ""      close;
}
```

Там же, в `http`, один раз:

```nginx
resolver 127.0.0.11 valid=10s ipv6=off;
```

Это встроенный DNS Docker. Без него `proxy_pass` с переменной не работает. Резолв во время запроса означает, что `nginx -t` и запуск nginx не падают, когда контейнера нет в сети (остановлен, удалён, ещё не создан): раньше один такой контейнер заставлял `nginx -t` отвергнуть общую конфигурацию, блокировал reload всех приложений и мог не дать nginx стартовать. Запрос к адресу, чьего контейнера нет, получает от nginx `502`; конфигурация других приложений от этого не страдает.

В примере приведены значения по умолчанию. Воркер берёт таймауты из переменных `NGINX_<ИМЯ_ДИРЕКТИВЫ>_SECONDS` раздела 6 контракта. Ожидание данных от приложения (`proxy_read_timeout`) распространяется и на WebSocket. Отдельный `proxy_buffering` этап не задаёт.

### Ветка running=False

`__LOCATION_BODY__`:

```nginx
        return 503;
```

Для остановленного приложения воркер добавляет в `__SERVER_EXTRA__` после лимита и переменных телеметрии следующий блок.

```nginx
    error_page 503 @dump_stopped;

    location @dump_stopped {
        root /usr/share/nginx/dump;
        charset utf-8;
        add_header Cache-Control "no-store" always;
        try_files /stopped.html =503;
    }
```

Имя `@dump_stopped` локально для server-блока. Код ответа остаётся 503. `Cache-Control: no-store` не даёт браузеру сохранить страницу остановки после следующего старта.

`nginx/stopped.html`:

```html
<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>приложение остановлено</title>
</head>
<body>приложение остановлено</body>
</html>
```

### apply и remove

`apply`:

1. Проверить аргументы и собрать текст.
2. Открыть короткую транзакцию на отдельном соединении, не фиксируя транзакцию вызывающего.
3. Атомарно заменить `<hex>.conf`.
4. Вставить `nginx.reload` со статусом `pending`, если активной строки нет. Конфликт уникального индекса означает, что активная задача уже есть: порт завершает вызов без ошибки.
5. Зафиксировать эту короткую транзакцию и вернуть `None`.

`remove`:

1. Проверить `UUID` и то, что вычисленный путь лежит внутри `NGINX_APPS_DIR`.
2. Удалить `<hex>.conf`, если он есть. Отсутствие файла — нормальный исход.
3. Поставить задачу тем же способом, в том числе если файла уже не было.
4. Не удалять `00-placeholder.conf`, `cabinet-body.directive` и чужие `<hex>.conf`.

Вызов стоит после фиксации карточки. Если обработчик приложения падает уже после возврата из порта, он повторяет `apply` или вызывает `remove`. Файл записан на диск и сохраняется при откате транзакции базы; оставшееся расхождение между файлами и таблицей `apps` устраняет сверка маршрутов.

Порт не берёт блокировку nginx. Сериализация команд — в обработчике. Потерянное обновление закрывается отпечатком каталога, описанным ниже.

### Сверка маршрутов

Поток `general` воркера (этап 5) раз в 5 секунд (константа `ROUTING_RECONCILE_SECONDS`) вызывает `reconcile_routes(db, port, now)` из `backend/app/nginx/reconcile.py`:

1. Читает все строки `apps`: `id`, `slug`, `container_port`, `runtime_status`.
2. Для каждой строки собирает ожидаемый текст файла так же, как `render_app_config`; `running` истинно только при `runtime_status=running`.
3. Нет файла `<hex>.conf` или его текст отличается от ожидаемого — вызывает `port.apply(...)`.
4. Каждый `<hex>.conf` в `NGINX_APPS_DIR`, чей hex не принадлежит ни одной строке `apps`, удаляется вызовом `port.remove(...)`.
5. Ставит `nginx.reload`, если отпечаток каталога не равен отпечатку в `NGINX_APPS_DIR/.reload-ok` (его пишет обработчик после успешного reload) и последняя задача `nginx.reload` не закончилась `failed` менее 60 секунд назад.

Сверка закрывает то, что одними вызовами порта не закрыть: новую карточку (API файлов не пишет, страница остановки появляется не позже чем через 5 секунд), обработчик, упавший после возврата из порта, запись файла при откате транзакции базы, восстановление базы из копии, стёртый каталог маршрутов и неудавшийся reload. Вызовы порта из обработчиков остаются быстрым путём: сверка их результат не отменяет, потому что строит тот же текст из тех же строк.

### Обработчик nginx.reload

Регистрация в диспетчере воркера: вид `nginx.reload` → `handle_nginx_reload`.

`DockerNginxControl` ищет контейнер по точному имени `NGINX_CONTAINER_NAME` и выполняет массив аргументов, без оболочки:

- `["nginx", "-t"]`
- `["nginx", "-s", "reload"]`

Рабочий каталог и `-c` не передаются. Nginx читает свой основной файл, в котором уже есть `include` каталога приложений.

Перед командами обработчик переписывает `cabinet-body.directive` из текущих профилей и переопределений. Чистая функция:

```python
def cabinet_client_max_body_size(
    profile_max_image_bytes: list[int],
    override_max_image_bytes: list[int | None],
) -> int: ...
```

Адаптер чтения берёт имена таблиц из этапа 3. От имён функция не зависит. Начальный файл репозитория содержит `client_max_body_size 2147483648;`, чтобы nginx поднялся до первого успешного reload.

Код изменения профиля и персонального переопределения после своей фиксации вызывает `enqueue_nginx_reload`, если вычисленный предел изменился. Вызов только ставит задачу. До появления этого вызова предел обновляет ближайший `nginx.reload`.

Сериализация и отпечаток. Обработчик берёт сессионную блокировку `pg_advisory_lock(864200601)` на соединении, которое остаётся вне пула до `pg_advisory_unlock` в `finally`. Второе исполнение ждёт на этой блокировке.

Отпечаток каталога — имя, размер и `mtime` каждого файла в `NGINX_APPS_DIR`, включая `cabinet-body.directive` и `<hex>.conf`, кроме `.reload-ok` и `*.conf.part`. Цикл внутри одной задачи, не больше пяти раз:

1. Запомнить отпечаток.
2. Выполнить `nginx -t`. Ненулевой код завершает цикл статусом `failed`.
3. Если отпечаток изменился, начать следующий цикл.
4. Выполнить `nginx -s reload`. Ненулевой код завершает цикл статусом `failed`.
5. Если отпечаток совпадает с проверенным, атомарно записать его в `NGINX_APPS_DIR/.reload-ok`, перевести задачу в `succeeded` и выйти из цикла.

Если пять циклов прошли, а каталог всё ещё меняется, обработчик делает ещё одну пару `nginx -t` и `nginx -s reload`. При нулевом коде обеих команд он переводит текущую строку в `succeeded` и следом в той же транзакции вставляет новую `pending`. Перед фиксацией `succeeded` отпечаток сверяется ещё раз: расхождение тоже даёт новую `pending` после смены статуса текущей строки. Так частичный уникальный индекс видит одну активную строку.

Исходы команд:

| Исход | Reload | Статус задачи |
| --- | --- | --- |
| Контейнер не найден, сокет Docker недоступен, exec не запущен | не отправляется | временный сбой |
| `nginx -t` вернул ненулевой код | не отправляется | `failed` сразу |
| `nginx -t` вернул 0 и `nginx -s reload` вернул 0 | выполнен | `succeeded` |
| `nginx -s reload` вернул ненулевой код | второй сигнал в этой попытке не отправляется | `failed` сразу |

Временный сбой увеличивает счётчик попыток. У одной задачи не больше трёх исполнений, затем `failed`. Ненулевой код самого nginx — постоянный сбой: общий цикл воркера не планирует для него новую попытку. Текст последней ошибки — stderr команды, обрезанный до 4000 символов.

Постоянный `failed` после `nginx -t` оставляет процесс nginx на прежней загруженной конфигурации. Ошибочный файл на диске остаётся, пока проход сверки или следующий `apply` либо `remove` его не заменит. Изменения после `failed` не остаются невыгруженными навсегда: сверка повторит постановку не раньше чем через 60 секунд, пока отпечаток каталога не равен `.reload-ok`. Контракт сохраняет уже загруженную конфигурацию процесса. Предыдущий текст файла этап не восстанавливает.

### Предел кабинета и зона приложений

`client_max_body_size` для образа записан в `location /api/tus/` кабинета через `cabinet-body.directive`. В контексте `http` и в server кабинета большой предел не ставится; остальной `/api/` ограничен `1m`. Для каждого приложения воркер задаёт отдельный предел `NGINX_APP_MAX_BODY_SIZE`.

Примеры функции:

| Профили | Непустые переопределения | Байт |
| --- | --- | --- |
| нет | нет | 2147483648 |
| 1073741824, 2147483648 | нет | 2147483648 |
| 4294967296 | нет | 4294967296 |
| 2147483648 | 3221225472 | 3221225472 |
| 2147483648 | NULL | 2147483648 |

NULL в таблице — пустое переопределение, оно в третий столбец не входит.

## Уточнения внутри контракта

Контракт оставляет выбор файловой раскладки, маркеров и блокировки за реализацией. Принятые уточнения:

1. Имя файла — `NGINX_APPS_DIR/<32 hex>.conf`. Имя файла контракт не фиксирует. Хост upstream при этом остаётся каноническим `app-<app_id>` с дефисами.
2. Параметр `running` истинен только при `runtime_status=running`. `pending`, `starting`, `stopping`, `exited` и `failed` дают `running=False`. `desired_state` на выбор ветки не влияет. Порт статус в базе не читает.
3. Задача `nginx.reload` одна на платформенный nginx. Повторная постановка той же операции для того же объекта не создаёт вторую активную задачу.
4. Постановка выполняется короткой транзакцией порта и не фиксирует транзакцию вызывающего. Вызов делается после фиксации карточки.
5. Ненулевой код процесса nginx — постоянный `failed` без reload. Неудавшийся запуск exec — временный сбой, не больше трёх исполнений задачи.
6. Параллельность снимает `pg_advisory_lock(864200601)`. Потеря записи во время `nginx -t` снимается отпечатком каталога и не более чем пятью циклами проверки в одной задаче.
7. Подстановка — замена маркеров `__...__`. Пользовательский текст в конфиг не исполняется. Запрещённые slug и совпадение `server_name` с `CABINET_DOMAIN` файл не получают.
8. Размер тела запроса к приложению задаёт `NGINX_APP_MAX_BODY_SIZE` (по умолчанию `256m`). Для `location /api/tus/` кабинета предел вычисляется как максимум из `2147483648`, значений `max_image_bytes` всех профилей и непустых персональных переопределений. Остальной `/api/` ограничен `1m`.
9. Видимый текст страницы остановки — ровно `приложение остановлено`. Ответ несёт `Cache-Control: no-store`.
10. Для WebSocket заданы карта `$dump_connection_upgrade`, HTTP/1.1 и `proxy_read_timeout` (по умолчанию 3600 секунд).
11. При `TLS_MODE=on` приложение слушает только 443 и берёт `TLS_CERT_PATH` и `TLS_KEY_PATH`. При `TLS_MODE=off` слушает только 80. Редиректа нет.
12. Контейнер nginx подключён к `PLATFORM_NETWORK`. DNS-записи этап не создаёт: имя `*.<APPS_DOMAIN>` уже ведёт на этот nginx, поэтому остановленное приложение остаётся в DNS.
13. Журнал аудита этап не расширяет.
14. Команды nginx передаются массивом аргументов, без оболочки и без `envsubst` всего файла.
15. Свои `access_log` и `error_log` у server приложения не задаются.
16. Адаптер квот зависит от имён таблиц этапа 3. Формула предела от этих имён не зависит.
17. Файлы маршрутов строит сверка из таблицы `apps`. Вызовы `apply` и `remove` из обработчиков — быстрый путь, а не единственный источник истины: так не нужны откат файлов при откате базы и повторы после сбоя обработчика.
18. Upstream задан переменной с `resolver 127.0.0.11`. Прямой `proxy_pass http://app-...` заставлял бы `nginx -t` падать на каждом исчезнувшем контейнере и делал бы правило «`running=True` только когда имя резолвится» обязательным.
19. В кабинете повышенный предел действует только в `location /api/tus/`. Остальной `/api/` держит `1m`.
20. `worker_shutdown_timeout 3600s` ограничивает число живых старых worker-процессов после частых reload.

## Критерии приёмки

### E6-01

`apply(..., running=True)` создаёт `NGINX_APPS_DIR/<32 строчных hex>.conf`. При настройках по умолчанию в файле есть `server_name <slug>.<APPS_DOMAIN>;`, `client_max_body_size 256m;`, `set $dump_upstream app-<канонический UUID>:<port>;` и `proxy_pass http://$dump_upstream;` без пути и без слэша после порта, `proxy_http_version 1.1;`, `Host $host`, `X-Forwarded-For $proxy_add_x_forwarded_for`, `X-Forwarded-Proto $scheme`, `Upgrade $http_upgrade`, `Connection $dump_connection_upgrade`. Хост совпадает с именем контейнера `app-<app_id>`. `default_server` нет. Маркеры `__...__` отсутствуют, переменные `$` на месте.

### E6-02

`apply(..., running=False)` пишет тот же путь и сохраняет `server_name`. В файле есть `return 503;` и нет `proxy_pass`. Любой путь, включая путь страницы остановки, отвечает 503, телом `nginx/stopped.html` и заголовком `Cache-Control: no-store`.

### E6-03

После удаления тегов и схлопывания пробелов текст body равен `приложение остановлено`. Title — та же фраза. Других слов на странице нет.

### E6-04

При `TLS_MODE=on` в файле есть `listen 443 ssl;`, `ssl_certificate` на `TLS_CERT_PATH` и `ssl_certificate_key` на `TLS_KEY_PATH`, и нет `listen 80`. При `TLS_MODE=off` есть `listen 80;` и нет директив `ssl_certificate` и `listen 443`.

### E6-05

`remove` удаляет только `<hex>.conf` этого `app_id`. Чужие конфиги, `00-placeholder.conf` и `cabinet-body.directive` остаются. Повторный `remove` при уже отсутствующем файле завершается без ошибки и ставит `nginx.reload`, если активной задачи нет. После успешного reload этого `server_name` в конфигурации нет.

### E6-06

Повторный `apply` того же `app_id` перезаписывает тот же путь. Второго файла у приложения нет. Смена `running` меняет ветку в этом файле.

### E6-07

Серия `apply` и `remove` при уже существующей задаче `nginx.reload` в статусе `pending` или `running` не создаёт вторую активную строку. После `succeeded` или `failed` новый вызов создаёт новую задачу. Вид задачи — `nginx.reload`.

### E6-08

Обработчик выполняет в контейнере `NGINX_CONTAINER_NAME` команду argv `nginx -t`. Код 0 ведёт к argv `nginx -s reload`. После нулевого reload статус задачи — `succeeded`. Оболочка не вызывается.

### E6-09

Ненулевой код `nginx -t` не вызывает `nginx -s reload`, ставит статус `failed` и сохраняет текст ошибки. Уже загруженная конфигурация процесса nginx остаётся прежней.

### E6-10

Два обработчика `nginx.reload` не исполняют `nginx -t` и `nginx -s reload` параллельно. Второй ждёт `pg_advisory_lock(864200601)`.

### E6-11

Рендер отклоняет slug вне регулярного выражения контракта, slug из запрещённого списка, совпадение с `CABINET_DOMAIN`, порт вне 1–65535, `bool` вместо порта, не-`UUID` и любое значение с переводом строки, `;` или `__`. Файл в этих случаях не пишется, задача не ставится. В принятом файле пользовательский slug встречается только внутри `server_name`.

### E6-12

В блоке `server` приложения по умолчанию стоит `client_max_body_size 256m;`. При `NGINX_APP_MAX_BODY_SIZE=200m` воркер меняет директиву на `client_max_body_size 200m;`. Большой предел загрузки образа записан в `cabinet-body.directive` и подключён из `location /api/tus/` кабинета. В `location /api/` кабинета `client_max_body_size 1m;`. В контексте `http` и в server кабинета большого предела нет, поэтому приложение его не наследует.

### E6-13

`cabinet_client_max_body_size` возвращает 2147483648 без профилей; 2147483648 для профилей 1073741824 и 2147483648; 4294967296 для профиля 4294967296; 3221225472 для профиля 2147483648 и переопределения 3221225472. Пустое переопределение максимум не меняет. Остальные строки server кабинета не изменяются, кроме добавленного `location /api/tus/`. Перед `nginx -t` обработчик переписывает директиву из текущей базы.

### E6-14

Сгенерированные файлы, `nginx.conf` этого этапа и сервис nginx не содержат `proxy_pass` на registry, адрес `REGISTRY_URL` и `unix:` сокета Docker. Контейнер nginx не монтирует сокет Docker.

### E6-15

В server приложения нет `auth_request`, `auth_basic` и проверки cookie `platform_session`.

### E6-16

Сбой запуска exec повторяется не больше трёх исполнений одной задачи, затем `failed`, reload не вызывается. Ненулевой код `nginx -t` или `nginx -s reload` сразу даёт `failed` и новую попытку не планирует.

### E6-17

Порт не читает `runtime_status`, не вызывает Docker и не шлёт сигнал nginx. Ветку выбирает аргумент `running`. Рантайм передаёт `True` только для `runtime_status=running`.

### E6-18

Запись конфига атомарна: каталог `include *.conf` не видит полузаписанный файл. Обрыв записи оставляет прежний `<hex>.conf` либо полный новый.

### E6-19

В `nginx.conf` есть карта `$http_upgrade` → `$dump_connection_upgrade`: пустое значение даёт `close`, иное даёт `upgrade`. Запущенное приложение передаёт эти `Upgrade` и `Connection` вместе с HTTP/1.1.

### E6-20

Процесс API не исполняет `nginx -t`, `nginx -s reload` и не импортирует `app.nginx.control`. Оба вызова выполняет воркер массивом аргументов.

### E6-21

Контейнер nginx подключён к `PLATFORM_NETWORK` и к `platform`. В `nginx.conf` в контексте `http` есть `resolver 127.0.0.11`. В файле с `running=True` адрес upstream задан переменной (`set $dump_upstream`), поэтому `nginx -t` и запуск nginx проходят, когда контейнера `app-<app_id>` в сети нет: запрос к такому адресу получает `502`, конфигурация остальных приложений не страдает. Этот этап не публикует порты приложений на хост и не создаёт DNS-записи.

### E6-22

Проход сверки маршрутов. Строка `apps` без файла `<hex>.conf`: `reconcile_routes` вызывает `apply(app_id, slug, container_port, running=False)` при `runtime_status`, отличном от `running`, и `running=True` при `running`; в `jobs` появляется не больше одной активной `nginx.reload`. Файл `<hex>.conf`, чей hex не принадлежит ни одной строке `apps`, удаляется вызовом `remove`. Файл с текстом, отличным от ожидаемого, перезаписывается. Когда все файлы совпадают с ожидаемыми, а отпечаток каталога равен `.reload-ok`, вызовов порта и новых задач нет. `00-placeholder.conf`, `cabinet-body.directive`, `.reload-ok` и `*.conf.part` сверка не трогает.

### E6-23

После `succeeded` обработчик записал в `.reload-ok` отпечаток, равный отпечатку каталога, и сверка новых задач не ставит. После `failed` последней `nginx.reload` сверка не ставит новую задачу, пока с её `finished_at` не прошло 60 секунд, а потом ставит одну, если отпечаток каталога не равен `.reload-ok`.

### E6-24

В `nginx/nginx.conf` в контексте `http` есть `resolver 127.0.0.11`, в главном контексте — `worker_shutdown_timeout 3600s;`. В сгенерированном файле с `running=True` нет прямого `proxy_pass http://app-`: адрес задан переменной `$dump_upstream`.

### E6-25

В `nginx/nginx.conf` перед `location /api/` есть `location /api/tus/` с `include .../cabinet-body.directive`, `proxy_request_buffering off`, `proxy_http_version 1.1` и `proxy_pass` на `api:8000`. В `location /api/` стоит `client_max_body_size 1m;`. `POST /api/session` с телом больше 1 МиБ получает `413` от nginx, а `PATCH /api/tus/<id>` с телом 16 МиБ доходит до API.

## Образ результата

Пример: `app_id` `3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f`, slug `notes`, порт `8080`, `APPS_DOMAIN` `apps.example.test`, сертификат `/certs/tls.crt`, ключ `/certs/tls.key`.

Файл `NGINX_APPS_DIR/3f1c2a904b6d4e2a8c110a9b8c7d6e5f.conf` при `running=True` и `TLS_MODE=on`:

```nginx
server {
    listen 443 ssl;
    server_name notes.apps.example.test;
    ssl_certificate "/certs/tls.crt";
    ssl_certificate_key "/certs/tls.key";
    client_max_body_size 256m;

    location / {
        set $dump_upstream app-3f1c2a90-4b6d-4e2a-8c11-0a9b8c7d6e5f:8080;
        proxy_pass http://$dump_upstream;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        proxy_set_header Upgrade $http_upgrade;
        proxy_set_header Connection $dump_connection_upgrade;
        proxy_connect_timeout 600s;
        proxy_send_timeout 600s;
        proxy_read_timeout 3600s;
        client_body_timeout 600s;
        send_timeout 600s;
    }
}
```

Тот же файл при `running=False` и `TLS_MODE=off`:

```nginx
server {
    listen 80;
    server_name notes.apps.example.test;
    client_max_body_size 256m;

    error_page 503 @dump_stopped;

    location @dump_stopped {
        root /usr/share/nginx/dump;
        charset utf-8;
        add_header Cache-Control "no-store" always;
        try_files /stopped.html =503;
    }

    location / {
        return 503;
    }
}
```

`NGINX_APPS_DIR/cabinet-body.directive` при профиле 2147483648 и переопределении 3221225472:

```nginx
client_max_body_size 3221225472;
```

После `apply` в `jobs` не больше одной строки вида `nginx.reload` в статусе `pending` или `running`. Успешный обработчик переводит её в `succeeded`. Ненулевой `nginx -t` переводит её в `failed` и не меняет загруженные worker-процессы nginx.

Каталог маршрутов совпадает с таблицей `apps`: новая карточка получает файл со страницей остановки не позже чем через 5 секунд, файл без приложения удаляется, неудавшийся reload повторяется не чаще раза в минуту.

`remove` этого `app_id` удаляет `3f1c2a904b6d4e2a8c110a9b8c7d6e5f.conf`. После последующего успешного reload server `notes.apps.example.test` отсутствует. Адрес кабинета и его маршруты `/api/` остаются.

## Противоречия контракту

Два расхождения задания этапа с замороженным контрактом. В реализацию принят контракт.

1. Задание называет имя в upstream `app-<uuid без дефисов>` и тот же вид UUID для файла. Разделы 4, 10 и 12 фиксируют идентификатор UUID и имя контейнера `app-<app_id>`, а прокси — `http://app-<id>:<container_port>`. Каноническая запись UUID содержит дефисы. Хост без дефисов не резолвится в контейнер, имя которого задано контрактом. Этап не заводит второе имя и не меняет имя контейнера. В `proxy_pass` хост равен `app-<app_id>` с дефисами. Имя файла без дефисов контракту не противоречит: контракт его не задаёт, и в этапе оно такое.

2. Задание считает `client_max_body_size` кабинета как наибольший `max_image_bytes` среди профилей и не ниже 2147483648. Раздел 8 позволяет персональному переопределению задать свой `max_image_bytes`, пустое поле наследует профиль. Раздел 9 проверяет загрузку по действующему пределу. Раздел 12 требует тело кабинета не меньше максимального размера образа. Формула только по профилям может оказаться ниже непустого переопределения, и nginx отвергнет загрузку раньше API. Этап сохраняет пол 2147483648 и максимум по профилям и включает непустые персональные `max_image_bytes`.

Уточнение раздела 12 контракта. Раздел требует, чтобы зона кабинета разрешала тело не меньше максимального размера образа. Этап выдаёт этот предел только `location /api/tus/`, единственному маршруту, по которому идёт образ, а остальной `/api/` держит на `1m`. Иначе любой анонимный запрос (`POST /api/session`) принимал бы тело в гигабайты, а API разбирает JSON в памяти.

Расхождений с прочитанным текстом пространства Loom по этим пунктам нет: там имя контейнера `app-<app_id>` и вид задачи `nginx.reload`. Указатель контракта в пакете помечен признаком конфликта, текст другой стороны пакет не принёс. Источник — файл контракта.


# Этап 7. Кабинет

Граница этапа — экраны владельца: `/login`, `/images`, `/apps`, `/apps/:id`. Кабинет и админка остаются одним интерфейсом React. Этот этап собирает экраны владельца и ссылку «Админка». Экраны раздела `/admin` пишет этап 8.

Имена, коды и запреты взяты из `docs/00-locked-contract.md`. Новые имена ответа, которых контракт не зафиксировал, перечислены в разделе «Уточнения внутри контракта» и не подменяют имена контракта.

## Назначение

Кабинет даёт владельцу войти учётной записью, загрузить свой образ, увидеть его состояние, создать приложение и управлять его жизненным циклом. Адрес опубликованного приложения, состояние, журнал stdout и stderr и свою квоту пользователь читает с экрана. Квоту он не меняет.

Интерфейс ходит только в HTTP API того же origin. Образ публикует воркер, контейнер запускает воркер, маршрут nginx собирает воркер. Кабинет создаёт запросы и показывает ответы.

## Что этап не делает

- Не реализует экраны `/admin/users`, `/admin/users/:id`, `/admin/quotas`, `/admin/apps`, `/admin/audit` и отказ раздела `/admin` для сессии без флага администратора. Единственный элемент админки здесь — ссылка «Админка».
- Не вызывает `/api/admin/*` и не показывает журнал аудита. «Журнал» на карточке приложения — это stdout и stderr контейнера, маршрут `GET /api/apps/{id}/logs`.
- Не меняет API, воркер, nginx, миграции и таблицы PostgreSQL. Своих таблиц у этапа нет.
- Не обращается к Docker, registry, AD и базе напрямую.
- Не собирает образ из Dockerfile и не принимает регистрацию.
- Не показывает поля CPU, памяти и диска в форме приложения и не отправляет эти величины в `POST /api/apps`. Лимиты берёт сервер из действующей квоты.
- Не подставляет переменную `PORT` и не заводит отдельное хранилище секретов. Пары `env` — обычные поля, значения видны владельцу.
- Не собирает адрес приложения на клиенте из `APPS_DOMAIN` и `TLS_MODE`. Адрес берётся из поля `url` ответа.
- Не редактирует квоту и не рисует чужие образы и приложения. Чужая сущность для владельца остаётся `not_found` на стороне API.
- Не делает отдельную форму аварийного входа. Та же форма `/login` отправляет `POST /api/session`.

## Элементы и их функциональность

### Оболочка сессии

Маршруты `/images`, `/apps` и `/apps/:id` доступны при живой сессии. Признак сессии — успешный `GET /api/me`. Пока ответ не получен, списки образов и приложений не запрашиваются. Ответ `401` открывает `/login`.

Оболочка этих трёх маршрутов показывает:

- имя и отображаемое имя из `GET /api/me`;
- ссылки «Образы» (`/images`) и «Приложения» (`/apps`);
- квоту: занято и предел, только текстом;
- кнопку «Выйти»;
- ссылку «Админка» на `/admin/apps`, если `is_admin` истинно. При ложном `is_admin` ссылки в интерфейсе нет.

По умолчанию боковая панель показывает подписи под значками. Кнопка «Свернуть» над профилем оставляет только значки с подсказками, «>» возвращает подписи. Ширина панели плавно меняется за 250 мс. Если в системе включено уменьшение движения, панель переключается сразу. Браузер сохраняет выбор в `localStorage` отдельно для каждого логина. На экранах шириной до 768 пикселей разделы всегда подписаны в нижней панели.

«Выйти» отправляет `DELETE /api/session` и открывает `/login`. Пароль кабинет не сохраняет. Cookie `platform_session` интерфейс не читает: она `HttpOnly`, браузер прикладывает её сам.

Корень `/` со сессией открывает `/apps`, без сессии — `/login`. Открытый `/login` при уже успешной сессии открывает `/apps`.

### `/login`

Поля «Имя» и «Пароль». Отправка вызывает `POST /api/session`.

- `204` открывает `/apps`.
- `401` показывает «Неверное имя или пароль».
- `403` показывает «Нет доступа к платформе».
- `503` показывает «Служба каталога недоступна».
- Иной ответ с телом ошибки показывает `error.message`.

### `/images`

Экран показывает список `GET /api/images`. Кроме обычных состояний загрузки и публикации видны «Удаляется» (`deleting`) и «Ошибка удаления» (`delete_failed`). Если архив отклонён при проверке (`rejected` с непустым `error_code`), кабинет показывает над списком имя файла и причину отказа. Место в квоте уже свободно. Кнопка «Убрать» удаляет уведомление. При сбое публикации причину можно раскрыть в строке образа. Пустой список сопровождается текстом «Образов нет».

Выбор одного файла и команда загрузки:

1. `POST /api/images` создаёт запись и сессию tus по адресу `/api/tus/`.
2. Байты файла уходят в эту сессию протоколом tus 1.0.0.
3. На экране виден процент переданных байт, целое число от 0 до 100.
4. При обрыве пользователь может продолжить передачу в той же форме. Клиент читает `Upload-Offset` через `HEAD` и сохраняет прежнюю сессию tus. При отмене он прерывает передачу и запрашивает удаление по полученному идентификатору.

Кабинет опрашивает список каждые 2 секунды, пока есть `uploading`, `validating`, `publishing` или `deleting`. Процент текущей передачи обновляет сам tus.

Доступное действие зависит от состояния. Пользователь может отменить загрузку, проверку или публикацию, удалить готовый или отклонённый образ либо повторить удаление после `delete_failed`. Все эти действия вызывают `DELETE /api/images/{id}`. После `202` список обновляется до исчезновения строки или ошибки удаления. Ошибка запроса видна у соответствующей строки. Для занятого образа доступны ссылки на приложения из `used_by`.

В форму создания приложения попадают только образы `ready`.

### `/apps`

Экран показывает список `GET /api/apps`: `slug`, `runtime_status`, `url`. Строка открывает `/apps/:id`. Пустой список — текст «Приложений нет», это не ошибка API.

Форма создания содержит:

- образ со статусом `ready`;
- `slug`;
- порт, в запрос он уходит как `container_port`;
- `data_path`, начальное значение поля `/data`;
- пары окружения, не больше 64.

Полей CPU, памяти и диска нет. Кабинет не проверяет квоту сам и не блокирует отправку расчётом лимита. `POST /api/apps` создаёт приложение. Следом `start` не вызывается: у новой карточки `desired_state` равен `stopped`, `runtime_status` равен `pending`, пока пользователь сам не нажмёт «Старт». После успеха кабинет открывает `/apps/:id`.

Правила `slug`, порта, `data_path` и `env` применяет сервер. `slug_taken` показывает фиксированную фразу. `slug_invalid`, `path_invalid` и `env_invalid` показывают `error.message` сервера.

### Квота

На `/images`, `/apps` и `/apps/:id` видны числа `GET /api/me`: занято и предел. Подписи содержат слова «занято» и «предел». Пары занято и предел:

- приложения и `max_apps`;
- запущенные и `max_running_apps`;
- суммарные миллиядра CPU и `cpu_millicores_total`;
- суммарная память и `memory_bytes_total`;
- диск и `disk_bytes`;
- образы: `images` и `max_images`;
- байты образов: `image_bytes` и `max_image_bytes`.

`images` и `image_bytes` показаны наравне с остальными счётчиками занято и предел. Отдельными пределами, без занятого значения, видны `cpu_millicores_per_app` и `memory_bytes_per_app`. Редактора квоты нет. Запросов, меняющих квоту, кабинет не отправляет.

### `/apps/:id`

Карточка читает `GET /api/apps/{id}` и показывает:

- `desired_state` и `runtime_status` текстом этих значений;
- адрес ссылкой, равной полю `url`;
- `slug`, `container_port`, `data_path`, `image_id`;
- пары `env`, значения открытым текстом.

Остановленное приложение адрес не теряет: `url` остаётся на экране.

Кнопки:

- «Старт» — `POST /api/apps/{id}/start`;
- «Стоп» — `POST /api/apps/{id}/stop`;
- «Перезапуск» — `POST /api/apps/{id}/restart`;
- «Удалить» — `DELETE /api/apps/{id}`, после успеха открывается `/apps`;
- «Заменить образ» — выбор своего образа `ready` и `PUT /api/apps/{id}/image`.

Журнал показывает тело `GET /api/apps/{id}/logs?tail=200` текстом. `tail` равен 200 и не превышает максимум контракта 2000.

При входе на страницу карточка и журнал читаются один раз. Сразу после старта, стопа, перезапуска, замены образа и любого другого успешного изменяющего действия карточка читается снова. Дальше карточка и журнал запрашиваются каждые 2 секунды, пока выполняется хотя бы одно условие:

- `runtime_status` равен `starting`, `stopping` или `running`;
- наблюдаемое состояние ещё не догнало намерение: `desired_state=running` при `runtime_status` `pending` или `exited` (задачу ещё не взял воркер или идёт задержка автоперезапуска), либо `desired_state=stopped` при `runtime_status=running`;
- с момента последнего успешного изменяющего действия прошло меньше 10 секунд, в любом состоянии: после «Старт» из `pending` или «Перезапуск» из `failed` воркер берёт задачу не сразу, и без этого карточка застыла бы на старом статусе.

Иначе интервала нет: `pending` и `exited` при `desired_state=stopped` и `failed` не опрашиваются. Опрос не выполняется, пока вкладка скрыта (`document.visibilityState` не равен `visible`), и возобновляется при возврате.

### Ошибки API

Тело ошибки контракта: `error.code`, `error.message`, `error.details`. На экране виден текст. Для четырёх кодов текст фиксирован, сообщение сервера вместо него не подставляется:

- `quota_exceeded` — «Превышена квота»;
- `slug_taken` — «Имя страницы уже занято»;
- `image_not_ready` — «Образ ещё не готов»;
- `image_in_use` — «Образ используется приложением».

Остальные коды, включая `slug_invalid`, `path_invalid`, `env_invalid`, `image_rejected`, `upload_too_large`, `architecture_unsupported`, `invalid_archive`, `not_found`, `forbidden` и `conflict`, показывают `error.message`. Пустой `message` заменяется самим `code`. Ответ без JSON показывает «Нет ответа от сервера».

Фразы входа по статусам `401`, `403` и `503` заданы выше и на `/login` сильнее общего правила `message`.

## Реализация

Каталог `frontend/`. Один origin: в браузере пути начинаются с `/api/`. В разработке сервер Vite проксирует `/api` на API, чтобы cookie и заголовок оставались на том же origin. Клиент не хранит базовый URL другого хоста.

Модули:

- `frontend/index.html`, `frontend/package.json`, `frontend/tsconfig.json`, `frontend/vite.config.ts` — оболочка Vite, React, TypeScript, зависимость `react-router`, прокси `/api`.
- `frontend/src/main.tsx` — вход.
- `frontend/src/router.tsx` — маршруты `/`, `/login`, `/images`, `/apps`, `/apps/:id`. Функция `cabinetRouter`.
- `frontend/src/api/client.ts` — `apiRequest`, `apiJson` и `apiTus`. `apiRequest` — общий fetch: `credentials: "include"`, на методах `POST`, `PUT`, `PATCH` и `DELETE` заголовок `X-Requested-With: platform`, на `GET` этого заголовка нет. `apiJson` вызывает `apiRequest` и ставит `Content-Type: application/json`. `apiTus` вызывает `apiRequest`, ставит заголовок на `PATCH` и не подменяет тело JSON-типом. Админка этапа 8 ходит в `apiRequest` и второй клиент не заводит.
- `frontend/src/api/errors.ts` — `errorText(status, body)`. Разбирает `error.code` и `error.message`, подставляет четыре фиксированные фразы и фразы входа.
- `frontend/src/api/types.ts` — типы ответов из раздела уточнений. Имена полей контракта не переименовываются.
- `frontend/src/session/RequireSession.tsx` — `RequireSession`. Вызывает `getMe`. При `401` переводит на `/login` и не монтирует страницу списка.
- `frontend/src/session/useCabinetSession.ts` — `useCabinetSession()`. Возвращает `ready`, `isAdmin` и данные `GET /api/me`. `isAdmin` истинен только при `is_admin === true`. Пока ответ не получен, `ready` ложен. Тот же хук читает допуск админки этапа 8. Второй модуль сессии не создаётся.
- `frontend/src/layout/CabinetLayout.tsx` — навигация, квота, «Выйти», «Админка».
- `frontend/src/pages/LoginPage.tsx` — `postSession`.
- `frontend/src/pages/ImagesPage.tsx` — `listImages`, `deleteImage`, выбор файла.
- `frontend/src/pages/images/uploadImage.ts` — `uploadImage(file, onPercent)`.
- `frontend/src/pages/AppsPage.tsx` — `listApps`, `createApp`.
- `frontend/src/pages/AppPage.tsx` — `getApp`, `startApp`, `stopApp`, `restartApp`, `replaceAppImage`, `deleteApp`, `getAppLogs`.
- `frontend/src/pages/appPolling.ts` — `needsPolling(app, lastActionAt, now)`: условие опроса карточки (раздел `/apps/:id`).
- `frontend/src/pages/poll.ts` — `useTwoSecondPoll(active, tick)`. Интервал 2000 мс. Пока предыдущий тик не завершён, новый не стартует. При уходе со страницы и при ложном условии интервал снимается. Пока вкладка скрыта, тики не выполняются.

Функции запросов:

- `postSession(username, password)` → `POST /api/session`;
- `deleteSession()` → `DELETE /api/session`;
- `getMe()` → `GET /api/me`;
- `listImages()` → `GET /api/images`;
- `createImage(filename, sizeBytes)` → `POST /api/images`;
- `deleteImage(id)` → `DELETE /api/images/{id}`;
- `listApps()` → `GET /api/apps`;
- `createApp(body)` → `POST /api/apps`;
- `getApp(id)` → `GET /api/apps/{id}`;
- `startApp(id)`, `stopApp(id)`, `restartApp(id)` → соответствующие `POST`;
- `replaceAppImage(id, imageId)` → `PUT /api/apps/{id}/image`;
- `deleteApp(id)` → `DELETE /api/apps/{id}`;
- `getAppLogs(id)` → `GET /api/apps/{id}/logs?tail=200`.

Последовательность загрузки образа, функция `uploadImage`:

1. Прочитать размер файла.
2. `POST /api/images` с именем и заявленным размером. Заголовок `X-Requested-With: platform` обязателен.
3. Из успешного ответа взять `Location` сессии под `/api/tus/`.
4. `HEAD` этого адреса, прочитать `Upload-Offset`.
5. `PATCH` кусками по `TUS_CHUNK_BYTES` = 16777216 байт (последний короче) с `Tus-Resumable: 1.0.0`, `Upload-Offset`, `Content-Type: application/offset+octet-stream` и заголовком `X-Requested-With: platform`.
6. После каждого подтверждённого смещения вызвать `onPercent` со значением `floor(смещение / размер × 100)`. В конце передать 100.
7. Опрос списка подхватывает `validating`, `publishing`, затем `ready` или `rejected`.

Последовательность приложения:

1. Форма шлёт только `image_id`, `slug`, `container_port`, `data_path`, `env`.
2. Успех открывает `/apps/:id`.
3. Действие жизненного цикла шлёт свой маршрут, затем `getApp`.
4. Пока `needsPolling` истинно, `useTwoSecondPoll` вызывает `getApp` и `getAppLogs`.

Таблицы, миграции и функции Python этап не добавляет.

## Уточнения внутри контракта

Контракт задаёт адреса, коды, маршруты и состав полей карточки. Он не задаёт JSON-ключи нескольких ответов, текст интерфейса и интервал опроса. Ниже — фиксация этих пробелов. Имена контракта не меняются.

1. Поле `url` в ответе приложения обязательно. Контракт описывает адрес в разделе 1 и не называет поле ответа. API добавляет `url`, собранный как `scheme://<slug>.<APPS_DOMAIN>`. При `TLS_MODE=on` схема `https`, при `TLS_MODE=off` схема `http`. Кабинет показывает строку `url` как есть и не читает `APPS_DOMAIN` и `TLS_MODE`.
2. `POST /api/session` принимает JSON `{ "username", "password" }`. Успех — `204` и cookie `platform_session`. Ключи тела контракт не называл.
3. `GET /api/me` возвращает `username`, `display_name`, `is_user`, `is_admin` и объект `quota`. Ключа `name` в этом ответе нет: кабинет читает `username`. В `quota.limits` лежат имена профиля контракта: `max_apps`, `max_running_apps`, `cpu_millicores_per_app`, `memory_bytes_per_app`, `cpu_millicores_total`, `memory_bytes_total`, `disk_bytes`, `max_images`, `max_image_bytes`. Занятое лежит в `quota.used`, не в `quota.usage`. В `quota.used` семь ключей: `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`. Контракт обещает действующую квоту и занятый объём, но не эти ключи.
4. `GET /api/images` и `GET /api/apps` возвращают JSON-массив.
5. Образ в списке содержит `id`, `filename`, `status`, `size_bytes` и `error_message`. Текст ошибки при `rejected` контракт обещает, имя поля `error_message` — нет. Вне `rejected` кабинет `error_message` не показывает.
6. `POST /api/images` принимает JSON `{ "filename", "size_bytes" }`. `size_bytes` — заявленный размер для проверки квоты на инициации загрузки. Успешный ответ содержит JSON образа со статусом `uploading` и заголовок `Location` на сессию внутри `/api/tus/`. Отдельную сессию tus мимо этого ответа кабинет не создаёт.
7. Приложение в ответе содержит `id`, `image_id`, `slug`, `container_port`, `data_path`, `env`, `desired_state`, `runtime_status`, `url`. `env` — массив объектов `{ "name", "value" }` длиной до 64. Тело `POST /api/apps` состоит из `image_id`, `slug`, `container_port`, `data_path`, `env`. Тело `PUT /api/apps/{id}/image` — `{ "image_id" }`.
8. `GET /api/apps/{id}/logs` возвращает текст stdout и stderr, не JSON. Кабинет всегда передаёт `tail=200`.
9. Опрос списков и карточки — каждые 2 секунды. Условие образов: есть статус кроме `ready` и `rejected`. Условие карточки и журнала: `runtime_status` равен `starting`, `stopping` или `running`, либо намерение не догнало состояние, либо с последнего действия прошло меньше 10 секунд (раздел `/apps/:id`). Контракт интервал не задаёт.
10. Фиксированные фразы четырёх кодов и трёх статусов входа записаны в разделе элементов. Для остальных кодов на экране остаётся `error.message`.
11. Маршрутизатор одного интерфейса — `react-router`. Раздел админки в тот же роутер добавляет этап 8. Этот этап маршрут `/admin/apps` не рисует, только ставит на него ссылку.
12. Начальное значение поля `data_path` — `/data`. Это совпадает с значением `DEFAULT_DATA_PATH` по умолчанию. Пользователь может заменить путь на другой допустимый. Сервер остаётся проверкой `path_invalid`.
13. Общий клиент — `apiRequest` в `frontend/src/api/client.ts`. `apiJson` и `apiTus` вызывают его. Сессия кабинета — `useCabinetSession()` с полями `ready` и `isAdmin`. Этап 8 эти функции не создаёт. Решение `platform/decision/frontend-api-client`.

## Критерии приёмки

- E7-01. Кабинет находится в `frontend/` и собран на React, TypeScript и Vite. `react-router` открывает `/login`, `/images`, `/apps`, `/apps/:id`.
- E7-02. Запросы идут относительными путями того же origin с `credentials: include`. У каждого `POST`, `PUT`, `PATCH` и `DELETE` есть заголовок `X-Requested-With: platform`. У `GET` этого заголовка нет.
- E7-03. `/login` отправляет имя и пароль через `POST /api/session`. Ответ `204` открывает `/apps`. Ответ `401` показывает «Неверное имя или пароль». Ответ `403` показывает «Нет доступа к платформе». Ответ `503` показывает «Служба каталога недоступна».
- E7-04. Без сессии `/images`, `/apps` и `/apps/:id` открывают `/login` и не запрашивают списки. Ответ `401` на запросе кабинета тоже открывает `/login`.
- E7-05. «Выйти» вызывает `DELETE /api/session` и затем открывает `/login`.
- E7-06. Ссылка «Админка» ведёт на `/admin/apps` и видна только при `is_admin=true`. При `is_admin=false` ссылки нет. Экраны `/admin/*` не реализованы, запросов к `/api/admin/*` нет.
- E7-07. Список показывает состояние каждого образа, причину отказа и ошибку удаления. Для используемого образа можно посмотреть связанные приложения.
- E7-08. Выбор файла и успешный `POST /api/images` запускают tus 1.0.0 на сессию под `/api/tus/`. Во время передачи виден процент от 0 до 100.
- E7-09. `DELETE /api/images/{id}` доступен для отмены передачи и обработки, удаления и повторной попытки. Запрос блокирует только выбранную строку.
- E7-10. Опрос раз в 2 секунды работает для `uploading`, `validating`, `publishing` и `deleting`. Устаревшие ответы не должны возвращать удалённый образ в таблицу.
- E7-11. Форма `/apps` содержит образ `ready`, `slug`, порт, `data_path` с начальным значением `/data` и пары окружения. Полей CPU, памяти и диска нет.
- E7-12. `POST /api/apps` уходит с `image_id`, `slug`, `container_port`, `data_path` и `env`. Следующим запросом `start` не вызывается. До нажатия «Старт» карточка показывает `desired_state=stopped` и `runtime_status=pending`.
- E7-13. На `/images`, `/apps` и `/apps/:id` видны занято и предел из `GET /api/me`. Кабинет читает `username`, не `name`. Занятое берётся из `quota.used`: `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`. Число образов `images` и байты `image_bytes` показаны наравне с остальными счётчиками. Редактора квоты нет, запросы изменения квоты не отправляются.
- E7-14. `/apps/:id` показывает `desired_state`, `runtime_status` и адрес, совпадающий с полем `url`. Кабинет не склеивает адрес из slug и домена.
- E7-15. «Старт», «Стоп», «Перезапуск», «Удалить» и «Заменить образ» вызывают `POST /api/apps/{id}/start`, `POST /api/apps/{id}/stop`, `POST /api/apps/{id}/restart`, `DELETE /api/apps/{id}` и `PUT /api/apps/{id}/image`.
- E7-16. Журнал показывает тело `GET /api/apps/{id}/logs?tail=200` текстом stdout и stderr.
- E7-17. Карточка и журнал запрашиваются каждые 2 секунды, пока `runtime_status` равен `starting`, `stopping` или `running`. При `desired_state=stopped` и `runtime_status` `pending`, `exited` или `failed` интервала нет: данные читаются при входе и сразу после действия.
- E7-18. `quota_exceeded` показывает «Превышена квота», `slug_taken` — «Имя страницы уже занято», `image_not_ready` — «Образ ещё не готов», `image_in_use` — «Образ используется приложением». `slug_invalid` и остальные коды показывают `error.message` сервера.
- E7-19. Видимый адрес равен `url` из ответа. При `TLS_MODE=on` этот адрес начинается с `https://`, при `TLS_MODE=off` — с `http://`. Клиент схему не подменяет.
- E7-20. Форма окружения принимает не больше 64 пар. На карточке значения `env` видны открытым текстом. Отдельного хранилища секретов в интерфейсе нет.
- E7-21. Пустой список образов показывает «Образов нет», пустой список приложений — «Приложений нет». Оба состояния не выглядят как ошибка API.
- E7-22. После «Старт» ответ `200` и первое чтение карточки показывают `desired_state=running` при `runtime_status=pending`: интервал 2 секунды включён. Он идёт, пока `runtime_status` не станет `running`, и снимается после этого, когда с действия прошло больше 10 секунд и условия из E7-17 ложны. Карточка в `desired_state=running` и `runtime_status=exited` (задержка автоперезапуска) опрашивается. Карточка в `desired_state=running` и `runtime_status=failed` без недавнего действия не опрашивается; сразу после «Перезапуск» она опрашивается не меньше 10 секунд.
- E7-23. Пока вкладка скрыта (`document.visibilityState` не `visible`), опрос карточки, журнала и списка образов не выполняет запросов. При возврате вкладки опрос возобновляется, если условие истинно.
- E7-24. `uploadImage` отправляет `PATCH` с телом не больше 16777216 байт. Для файла 40 МиБ — три `PATCH`: 16, 16 и 8 МиБ; `Upload-Offset` каждого равен сумме предыдущих; `onPercent` вызван после каждого подтверждённого смещения, в конце передано 100.

## Образ результата

Пользователь открывает кабинет на домене кабинета. Без cookie он видит форму имени и пароля. После `204` он попадает в список приложений.

В оболочке видны его имя, квота словами «занято» и «предел» и переход между образами и приложениями. Администратор дополнительно видит «Админка». Пользователь без флага администратора эту ссылку не видит.

На экране образов он выбирает файл tar или tar.gz, видит процент tus и сменяющие друг друга слова `uploading`, `validating`, `publishing`, затем `ready` или `rejected`. У отклонённого образа виден текст ошибки. Готовый образ можно удалить, если на него не ссылается приложение.

На экране приложений он создаёт карточку из готового образа, slug, порта, пути `/data` и пар окружения. Ресурсы CPU, память и диск в форме не спрашиваются. Карточка появляется остановленной. На её странице видны оба состояния, ссылка `url` и журнал. Старт, стоп, перезапуск, замена образа и удаление меняют карточку через API. Пока приложение запускается, останавливается, работает или ещё не отработало команду пользователя, карточка и журнал обновляются каждые две секунды; у скрытой вкладки опрос стоит.

Опубликованное приложение открывается по `url` без повторного входа в кабинет. Сборка интерфейса остаётся статикой зоны кабинета, API — прокси `/api/` того же origin.

## Противоречия контракту

Противоречий нет.


# Этап 8. Админка

Источник поведения — `docs/00-locked-contract.md`, разделы 3, 8, 13, 14 и 15. Этот файл этап не меняет. Имена маршрутов, кодов ошибок и девяти числовых полей остаются как в контракте.

Админка — раздел одного интерфейса кабинета: React, TypeScript, Vite, react-router. Отдельное приложение для администратора не собирается.

## Назначение

Администратор (флаг `is_admin` у аварийной записи, у локальной записи с ролью администратора или у пользователя AD с назначенной ролью) управляет профилями квот, видит пользователей и их занятый диск, видит все приложения и все образы, принудительно останавливает и удаляет чужое приложение, удаляет образ и читает журнал.

Экраны этапа:

- `/admin/users`
- `/admin/users/:id`
- `/admin/quotas`
- `/admin/apps`
- `/admin/audit`

Вызовы с этих экранов идут только в административные маршруты раздела 13. Запуск чужого приложения с админки недоступен: в контракте нет административного маршрута старта, и кнопки запуска на экране нет.

## Что этап не делает

- Не добавляет обработчики API, миграции и таблицы. `users`, `sessions`, `audit_events`, `quota_profiles`, `user_quota_overrides`, `images`, `apps` и `jobs` остаются у этапов 2–5. Журнал этап не пишет и `audit.record` не вызывает.
- Не применяет дисковый предел и не ставит задачу `quota.apply`. После успешного `PUT` это делает API этапа 3.
- Не реализует вход, LDAPS, аварийную учётную запись и экраны `/login`, `/images`, `/apps`, `/apps/:id`. Ссылку «Админка» на `/admin/apps` рисует кабинет.
- Не создаёт второй HTTP-клиент и второй проект Vite.
- Не вызывает `/api/me`, `/api/session`, `/api/tus`, `/api/images`, `/api/apps` и остальные маршруты владельца.
- Не показывает запуск, перезапуск, замену образа и логи контейнера.
- Не регистрирует путь `/admin/images`.
- Не удаляет профиль квоты, пользователя и каталог тома. Маршрута удаления профиля в контракте нет.
- Не фильтрует журнал по действию и не меняет размер страницы.
- Не показывает пароль, содержимое архива и поле `env`.
- Не обращается к AD. Роли на экране — флаги последнего успешного входа; сохранённая форма роли меняет их сразу.

## Элементы и их функциональность

### Клиент и допуск в раздел

Запросы идут через функцию `apiRequest` кабинета из `frontend/src/api/client.ts`.

- Адрес на том же origin, путь с `/api/`.
- У каждого запроса `credentials: 'include'` (cookie `platform_session`).
- У `POST`, `PUT`, `PATCH` и `DELETE` есть заголовок `X-Requested-With: platform`.
- У `GET` этого заголовка нет.
- Тело, когда оно есть, — JSON и заголовок `Content-Type: application/json`.

Флаг допуска этап читает из сессии кабинета: `useCabinetSession()` возвращает `ready` и `isAdmin`. `isAdmin` истинен только когда уже загруженный `GET /api/me` имеет `is_admin === true`. Сам раздел админки `/api/me` не вызывает.

`AdminGate` оборачивает каждый экран ниже.

- Пока `ready === false`, шлюз рисует пустой узел: текста «Недостаточно прав» нет, запросов `/api/admin/*` нет.
- При `ready === true` и `isAdmin === false` шлюз рисует страницу с единственным заголовком «Недостаточно прав». Дочерний экран не монтируется, поэтому `/api/admin/*` не вызывается. Это относится к `/admin`, `/admin/users`, `/admin/users/:id`, `/admin/quotas`, `/admin/apps`, `/admin/audit` и к любому другому пути под `/admin/`.
- При `ready === true` и `isAdmin === true` шлюз монтирует экран. Путь `/admin` заменяется на `/admin/apps`.

Навигация администратора: «Пользователи» → `/admin/users`, «Квоты» → `/admin/quotas`, «Приложения» → `/admin/apps`, «Журнал» → `/admin/audit`. На странице отказа этих ссылок нет.

Списки и карточка рисуются из последнего успешного `GET`. Оптимистичной подмены строк нет. Ответ 2xx на изменение не подставляется в форму: следом экран делает `GET` и рисует его. Исключение — ответ `quota_shrink_rejected` на карточке пользователя: обработчик этой ошибки `GET` не вызывает. Любая другая ошибка API показывает `error.message` конверта контракта и оставляет уже введённые поля. Отказ сети показывает «Нет связи с платформой» и тоже оставляет поля. Пока запрос не завершился, нажатая кнопка недоступна.

Пустое значение девяти полей переопределения — JSON `null`, на списке это текст «из профиля», в поле ввода — пустая строка. Число профиля и непустое переопределение принимаются только если строка целиком совпадает с `^[1-9][0-9]*$`. Иначе запрос не уходит, под полем текст «Число должно быть больше нуля». Единицы на экране те же, что в контракте: миллиядра и байты, без перевода в ядра, мегабайты и гигабайты.

Девять полей, сверху вниз, подписи только для экрана:

| Поле | Подпись |
| --- | --- |
| `max_apps` | Приложений |
| `max_running_apps` | Запущенных |
| `cpu_millicores_per_app` | CPU на приложение, миллиядра |
| `memory_bytes_per_app` | Память на приложение, байт |
| `cpu_millicores_total` | CPU суммарно, миллиядра |
| `memory_bytes_total` | Память суммарно, байт |
| `disk_bytes` | Диск, байт |
| `max_images` | Образов |
| `max_image_bytes` | Размер образа, байт |

### `/admin/quotas`

Экран при открытии вызывает `GET /api/admin/quota-profiles` и рисует `items` в порядке ответа.

Колонки: «Имя» (`name`), «По умолчанию» («да» при `is_default === true`, иначе «нет»), девять чисел, действия.

Форма создания: имя и девять чисел, кнопка «Создать». Имя после обрезки пробелов по краям непустое; иначе запрос не уходит и виден текст «Укажите имя профиля». Успешная отправка — `POST /api/admin/quota-profiles` с телом из имени и девяти чисел, без `is_default`. Затем список заново читается `GET`. Новый профиль этим действием профилем по умолчанию не становится.

У каждой строки кнопка «Сохранить». Она отправляет `PATCH /api/admin/quota-profiles/{id}` с телом ровно из девяти чисел. `name` и `is_default` в это тело не входят. После 2xx список читается заново.

Кнопка «Сделать профилем по умолчанию» есть только у строки с `is_default === false`. Нажатие отправляет `POST /api/admin/quota-profiles/{id}/default` без тела. После 2xx список читается заново: «да» остаётся у одной строки, у выбранного `id`.

Кнопки удаления профиля нет. Функции удаления профиля нет. Запроса `DELETE /api/admin/quota-profiles` экран не делает.

### `/admin/users`

Экран вызывает `GET /api/admin/users` и рисует все `items`.

Колонки: «Имя» (`username`, ссылка на `/admin/users/{id}`), «Отображаемое имя» (`display_name`), «Роли на момент последнего входа», «Профиль» (`profile_name`), девять переопределений, «Занятый диск».

Роли — флаги последнего успешного входа, не живой запрос в AD. Текст ячейки:

- `is_user === true` и `is_admin === false` — «пользователь»;
- `is_user === false` и `is_admin === true` — «администратор»;
- оба истинны — «пользователь, администратор»;
- оба ложны — пустая ячейка.

Занятый диск — текст `{disk_bytes_used} байт`.

### `/admin/users/:id`

При открытии экран параллельно вызывает `GET /api/admin/users/{id}` и `GET /api/admin/quota-profiles`. Форма появляется, когда оба ответа успешны. Если один из них ошибочен, виден его `error.message`, формы нет.

На карточке те же сведения, что в списке. Роли — текст. Под ними для записи AD и локальной записи стоит форма «Роль в «Полигоне»»: выбор «Пользователь» или «Администратор» и кнопка «Сохранить роль». Кнопка отправляет `PUT /api/admin/users/{id}/role` с телом `{"role": "user"}` или `{"role": "admin"}` и заблокирована, пока выбрана текущая роль. После 2xx показывается «Роль сохранена.», текст роли обновляется, действующие сессии пользователя получают новую роль сразу. У аварийной записи формы нет: «Аварийная запись управляется конфигурацией платформы.». Занятый диск — отдельная строка «Занято {disk_bytes_used} байт». Она не является полем переопределения.

Форма: выбор профиля (`select`, значение `profile_id`, подпись пункта — `name`) и девять полей переопределения. Кнопка «Сохранить» отправляет `PUT /api/admin/users/{id}/quota`. Тело — `profile_id` и `overrides` со всеми девятью ключами. Пустой ввод переопределения уходит как `null`. После 2xx экран вызывает `GET /api/admin/users/{id}` и заменяет поля этим ответом.

Ответ `409` с `error.code === "quota_shrink_rejected"` показывает строку «Занято {disk_bytes_used} байт. Запрошено {disk_bytes_requested} байт.» Числа берутся из `error.details`. Введённые значения полей остаются. Обработчик этой ошибки `GET` не вызывает и поля не очищает.

Кнопка «Обновить» и повторный заход на карточку вызывают `GET /api/admin/users/{id}` и после успеха заменяют поля ответом, текст ошибки убирается. До этого чтения отклонённое число в форме остаётся тем, которое администратор отправил.

Кнопка «К списку» ведёт на `/admin/users`. Удаления пользователя нет.

### `/admin/apps`

На странице две таблицы. Верхняя — «Приложения». Нижняя — «Образы». Отдельного пути для образов нет.

Таблица приложений читается `GET /api/admin/apps`. Колонки: «Владелец» (`owner_username`), «Slug» (`slug`), «Состояние» (токены `desired_state` и `runtime_status` через пробел), кнопки «Остановить» и «Удалить». Строка есть у каждого элемента `items`, в том числе у чужого владельца.

«Остановить» отправляет `POST /api/admin/apps/{id}/stop` без тела. После 2xx таблица читается заново тем же `GET`.

«Удалить» открывает подтверждение с текстом `Удалить приложение {slug}?`, где `{slug}` — значение поля этой строки. В диалоге нет поля ввода. «Отмена» закрывает диалог и `DELETE` не отправляет. «Удалить» в диалоге отправляет `DELETE /api/admin/apps/{id}`. После 2xx таблица приложений читается заново.

Кнопок «Запустить», «Перезапустить» и замены образа нет. Запросов `POST /api/apps/{id}/start`, `POST /api/admin/apps/{id}/start` и `POST /api/apps/{id}/stop` нет.

`GET /api/admin/images` показывает образы всех владельцев, состояние, digest и доступное действие. Если образ занят, можно открыть список связанных приложений.

После подтверждения администратор может отменить загрузку или обработку, удалить образ и повторить неудавшееся удаление через `DELETE /api/admin/images/{id}`. Список обновляется при смене вкладки и каждые 2 секунды во время обработки или удаления. Ошибки показываются у соответствующей строки.

Запросов `DELETE /api/images/{id}` и `/api/tus/` с этой страницы нет. Состава архива, списка файлов внутри архива и байтов архива на странице нет.

Ошибка одной таблицы не скрывает вторую: каждая таблица рисуется из своего `GET`.

### `/admin/audit`

Экран вызывает `GET /api/admin/audit?limit=50&offset={offset}`. Других параметров нет, параметра `action` нет. Поле фильтра по действию на экране отсутствует. `offset` первой страницы — `0`, дальше кратен 50.

Строки рисуются сверху вниз в порядке `items`. Клиент массив не сортирует. Порядок ответа — `created_at` по убыванию, новее сверху. Это обязанность маршрута, экран её не дублирует сортировкой.

Колонки: «Время» (`created_at` как в ответе), «Актёр» (`actor_username`; `null` — пустая ячейка), «Действие» (токен `action` без перевода), «Тип объекта» (`object_type`), «Идентификатор» (`object_id`; `null` — пустая ячейка), «Подробности».

«Подробности» — `JSON.stringify` результата `redactDetails(details)`. Функция обходит объекты и массивы и выбрасывает каждый ключ, чьё имя точно равно `password`. Остальные ключи остаются. Значение выброшенного ключа в текст страницы не попадает. Замены на маску нет: ключа в выводе нет.

«Назад» видна при `offset > 0` и уменьшает `offset` на 50. «Дальше» видна, когда в ответе ровно 50 строк, и увеличивает `offset` на 50. Выбор размера страницы отсутствует.

### Пароли и архивы

На всех экранах этапа нет поля `input type="password"`. Ключ `password` из `details` не рисуется. Содержимое архива не рисуется: нет просмотра файлов архива, нет байтов загрузки, нет запроса к `/api/tus/` и к файлу в `UPLOADS_ROOT`. Поле `env` таблицы приложений не показывают.

## Реализация

Каталог этапа — `frontend/src/admin/`. Сборка остаётся `frontend/dist` каркаса. Модуль сессии и `apiRequest` этап не создаёт: их владелец — кабинет.

Файлы и функции:

- `frontend/src/admin/AdminGate.tsx` — `AdminGate`.
- `frontend/src/admin/ForbiddenPage.tsx` — `ForbiddenPage`.
- `frontend/src/admin/AdminNav.tsx` — `AdminNav`.
- `frontend/src/admin/routes.tsx` — `adminRouteElements`. Единственный маршрутизатор кабинета подключает этот массив. Каждый элемент обёрнут в `AdminGate`. Путь `/admin/images` в массиве отсутствует. Путь `/admin` при допуске ведёт на `/admin/apps`.
- `frontend/src/admin/numbers.ts` — `positiveInt` (разбор `^[1-9][0-9]*$`).
- `frontend/src/admin/redactDetails.ts` — `redactDetails`.
- `frontend/src/admin/adminApi.ts` — вызовы только через `apiRequest`:
  - `listQuotaProfiles` — `GET /api/admin/quota-profiles`;
  - `createQuotaProfile` — `POST /api/admin/quota-profiles`;
  - `patchQuotaProfile` — `PATCH /api/admin/quota-profiles/{id}`;
  - `makeDefaultQuotaProfile` — `POST /api/admin/quota-profiles/{id}/default`;
  - `listUsers` — `GET /api/admin/users`;
  - `getUser` — `GET /api/admin/users/{id}`;
  - `putUserQuota` — `PUT /api/admin/users/{id}/quota`;
  - `listAdminApps` — `GET /api/admin/apps`;
  - `stopAdminApp` — `POST /api/admin/apps/{id}/stop`;
  - `deleteAdminApp` — `DELETE /api/admin/apps/{id}`;
  - `listAdminImages` — `GET /api/admin/images`;
  - `deleteAdminImage` — `DELETE /api/admin/images/{id}`;
  - `listAudit` — `GET /api/admin/audit?limit=50&offset=`.
- `frontend/src/admin/QuotasPage.tsx` — `QuotasPage`.
- `frontend/src/admin/UsersPage.tsx` — `UsersPage`.
- `frontend/src/admin/UserCardPage.tsx` — `UserCardPage`.
- `frontend/src/admin/AppsPage.tsx` — `AppsPage` (обе таблицы).
- `frontend/src/admin/AuditPage.tsx` — `AuditPage`, константа `AUDIT_PAGE_SIZE = 50`.

Функции удаления профиля в `adminApi.ts` нет. Прямого `fetch` в каталоге `frontend/src/admin/` нет.

Таблицы этап не описывает заново и не переименовывает. Экран читает их только через маршруты выше.

## Уточнения внутри контракта

Контракт задаёт маршруты, коды и состав записи журнала и не задаёт тела JSON. Ниже один вариант тел. Новых маршрутов и новых кодов ошибок этап не вводит. Код `validation_error` из этапа 3, если он придёт, показывается как `error.message`.

1. Допуск. `is_admin` уже лежит в сессии кабинета после `GET /api/me`. Экраны админки этот маршрут не вызывают. Пока сессия не готова, административные запросы не начинаются. Текст отказа — «Недостаточно прав».
2. Входной путь `/admin` при `isAdmin === true` открывает `/admin/apps`. Туда же ведёт ссылка кабинета.
3. Списки возвращают объект `{ "items": [ ... ] }`. Карточка пользователя возвращает один объект.
4. Профиль: `id`, `name`, `is_default`, девять целых. Начальное имя `default` задаёт этап 3. Создание передаёт `name` и девять чисел и не передаёт `is_default`. Правка передаёт только девять чисел. Имя после создания этот экран не меняет. Флаг по умолчанию меняет только `POST .../default`.
5. Пользователь в списке и карточке: `id`, `username`, `display_name`, `is_user`, `is_admin`, `profile_id`, `profile_name`, `overrides`, `disk_bytes_used`. `username` — колонка «Имя», `display_name` — «Отображаемое имя». Флаги ролей — значения на момент последнего успешного входа. `disk_bytes_used` — занятый размер каталога пользователя в байтах, то же число, с которым этап 3 сравнивает новый `disk_bytes`.
6. `PUT /api/admin/users/{id}/quota` принимает `profile_id` и `overrides` со всеми девятью ключами. `null` в переопределении значит «взять из профиля», как `NULL` в `user_quota_overrides`. Пустое поле формы — это `null`, не пропуск ключа.
7. Тело `quota_shrink_rejected` использует конверт контракта. В `details` два целых: `disk_bytes_used` (занято) и `disk_bytes_requested` (запрошено). Экран показывает «Занято {disk_bytes_used} байт. Запрошено {disk_bytes_requested} байт.» и не подменяет форму до следующего `GET` карточки. Прежнее значение на сервере сохраняет этап 3.
8. Приложение в административном списке: `id`, `owner_username`, `slug`, `desired_state`, `runtime_status`. Состояние на экране — эти два токена. `env` экран не выводит. Правило раздела 10 о видимости значений окружения администратору этот этап не отменяет на API и не рисует на таблице.
9. Образ в административном списке: `id`, `owner_username`, `status`, `digest`. Отдельного экрана образов в разделе 15 нет, поэтому список и `DELETE /api/admin/images/{id}` стоят второй таблицей на `/admin/apps`. Текст для кода `image_in_use` фиксирован: «Образ используется приложением».
10. Страница журнала запрашивает `limit=50` и `offset`. Ответ упорядочен по `created_at` по убыванию. Элемент журнала: `created_at`, `actor_username`, `action`, `object_type`, `object_id`, `details`. Колонка подробностей нужна, потому что запись журнала содержит JSON; ключ `password` из него убирается до отрисовки. Фильтра по `action` нет.
11. Сверка с Loom (`col-dump-platform`, один `context.pack`) видимый текст не разошёлся с разделами 3, 8, 13, 14 и 15. Формы ответов администратора (`{"items": [...]}`, `actor_username`, `owner_username`, `disk_bytes_used`, параметр `limit`) задают этапы 3–5; этот этап читает именно их. Имена контракта остаются источником.

## Критерии приёмки

### E8-01. Клиент кабинета

Условие: администратор открывает раздел. Действие: выполнить по одному `GET`, `POST`, `PUT`, `PATCH` и `DELETE` из `adminApi.ts`. Наблюдаемо: у всех пяти `credentials` равны `include`; у четырёх изменяющих есть `X-Requested-With: platform`; у `GET` этого заголовка нет; тело уходит как JSON. Вызовов `fetch` мимо `apiRequest` из `frontend/src/admin/` нет.

### E8-02. Отказ без прав

Условие: сессия готова, `isAdmin === false`. Действие: открыть `/admin`, `/admin/users`, `/admin/users/00000000-0000-4000-8000-000000000001`, `/admin/quotas`, `/admin/apps`, `/admin/audit`. Наблюдаемо: на каждой странице заголовок «Недостаточно прав»; в сети нет запроса, путь которого начинается с `/api/admin/`.

### E8-03. Сессия ещё не готова

Условие: `ready === false`. Действие: открыть `/admin/users`. Наблюдаемо: текста «Недостаточно прав» нет, запросов `/api/admin/*` нет, таблицы пользователей нет.

### E8-04. Корень раздела

Условие: `isAdmin === true`. Действие: открыть `/admin`. Наблюдаемо: адрес становится `/admin/apps`; уходят `GET /api/admin/apps` и `GET /api/admin/images`; страницы «Недостаточно прав» нет.

### E8-05. Список профилей

Условие: в ответе `GET /api/admin/quota-profiles` два профиля, один с `is_default: true`. Действие: открыть `/admin/quotas`. Наблюдаемо: обе строки, девять чисел каждой, «да» у одного профиля и «нет» у другого. Других запросов, кроме этого `GET`, при открытии нет.

### E8-06. Создание профиля

Условие: администратор на `/admin/quotas`. Действие: отправить форму с пустым именем. Наблюдаемо: `POST` нет, виден текст «Укажите имя профиля». Затем отправить имя `team` и девять чисел начального профиля `default` из раздела 8. Наблюдаемо: `POST /api/admin/quota-profiles` с `name` и девятью числами, без ключа `is_default`; после ответа список перечитан `GET`; новая строка показывает «нет». Отправка `0` в любом из девяти полей `POST` не делает и показывает «Число должно быть больше нуля».

### E8-07. Правка девяти полей

Условие: профиль `default` открыт на правке. Действие: изменить `max_apps` на `6` и сохранить. Наблюдаемо: `PATCH /api/admin/quota-profiles/{id}` содержит ровно девять числовых ключей, `max_apps` равен `6`, ключей `name` и `is_default` нет. После 2xx строка показывает `6` из нового `GET`.

### E8-08. Профиль по умолчанию

Условие: профили `default` (`is_default: true`) и `team` (`is_default: false`). Действие: нажать «Сделать профилем по умолчанию» у `team`. Наблюдаемо: у `default` этой кнопки нет; ушёл `POST /api/admin/quota-profiles/{id team}/default` без тела; после `GET` «да» только у `team`.

### E8-09. Удаления профиля нет

Условие: открыт `/admin/quotas`. Действие: просмотреть строки и сетевой журнал при создании, правке и смене профиля по умолчанию. Наблюдаемо: кнопки удаления нет; запроса с методом `DELETE` и путём `/api/admin/quota-profiles` нет.

### E8-10. Список пользователей

Условие: `GET /api/admin/users` вернул пользователя `username` `ivan`, `display_name` `Иван`, `is_user: true`, `is_admin: true`, `profile_name` `default`, `overrides.max_apps` `1`, остальные переопределения `null`, `disk_bytes_used` `100`. Действие: открыть `/admin/users`. Наблюдаемо: ячейки «ivan», «Иван», «пользователь, администратор», «default», «1», «из профиля» у пустых переопределений, «100 байт». Имя ведёт на `/admin/users/{id}`.

### E8-11. Карточка пользователя

Условие: тот же пользователь. Действие: открыть карточку. Наблюдаемо: ушли только `GET /api/admin/users/{id}` и `GET /api/admin/quota-profiles`; роль текстом «пользователь, администратор»; в форме роли выбран «Администратор», кнопка «Сохранить роль» заблокирована; строка «Занято 100 байт»; в выборе профиля выбран `profile_id`; пустые переопределения показаны пустыми полями. Запроса к AD нет.

### E8-12. Сохранение квоты

Условие: карточка открыта. Действие: оставить `disk_bytes` пустым, поставить `max_apps` `2` и сохранить. Наблюдаемо: `PUT /api/admin/users/{id}/quota` с этим `profile_id` и `overrides` из девяти ключей, `max_apps` равен `2`, `disk_bytes` равен `null`. После 2xx уходит `GET /api/admin/users/{id}`, поля становятся равны этому `GET`. Ввод `0` в переопределение `PUT` не отправляет и показывает «Число должно быть больше нуля».

### E8-13. Отказ сжатия диска

Условие: карточка открыта, в переопределении `disk_bytes` введено `50`. Сервер отвечает `409`, `error.code` равен `quota_shrink_rejected`, `details.disk_bytes_used` равен `100`, `details.disk_bytes_requested` равен `50`. Действие: сохранить. Наблюдаемо: виден текст «Занято 100 байт. Запрошено 50 байт.»; поле диска по-прежнему содержит `50`; после `PUT` нет `GET /api/admin/users/{id}`. Действие далее: нажать «Обновить», ответ `GET` содержит прежний `disk_bytes` `null`. Наблюдаемо: поле диска пустое, текста «Запрошено 50 байт.» нет.

### E8-14. Список приложений

Условие: `GET /api/admin/apps` вернул приложение с `owner_username` `ivan`, `slug` `demo`, `desired_state` `running`, `runtime_status` `running`. Действие: открыть `/admin/apps`. Наблюдаемо: строка содержит «ivan», «demo», «running running», кнопки «Остановить» и «Удалить». Кнопок «Запустить» и «Перезапустить» нет. Запросов `POST /api/apps/` и `POST /api/admin/apps/` при открытии нет. Поля `env` в таблице нет.

### E8-15. Остановка

Условие: строка приложения из E8-14. Действие: нажать «Остановить». Наблюдаемо: один `POST /api/admin/apps/{id}/stop` без тела, с заголовком `X-Requested-With: platform`; запроса `POST /api/apps/{id}/stop` нет. После 2xx таблица перечитана `GET /api/admin/apps`.

### E8-16. Удаление приложения

Условие: та же строка, `slug` равен `demo`. Действие: нажать «Удалить» и затем «Отмена». Наблюдаемо: диалог содержит `Удалить приложение demo?`, метода `DELETE` нет. Действие: снова открыть диалог и подтвердить. Наблюдаемо: `DELETE /api/admin/apps/{id}`; после 2xx — `GET /api/admin/apps`. Запроса `DELETE /api/apps/{id}` нет.

### E8-17. Образы на странице приложений

Условие: администратор открывает `/admin/apps`, `GET /api/admin/images` вернул образ со `status` `ready`. Действие: просмотреть маршрутизатор и страницу. Наблюдаемо: пути `/admin/images` нет; на странице вторая таблица с `id`, владельцем, токеном `ready` и `digest`. Действие: удалить образ. Наблюдаемо: `DELETE /api/admin/images/{id}`, не `DELETE /api/images/{id}`. После 2xx — `GET /api/admin/images`.

### E8-18. Образ используется

Условие: `DELETE /api/admin/images/{id}` отвечает `409` и `error.code` `image_in_use`. Действие: нажать «Удалить» у этой строки. Наблюдаемо: текст «Образ используется приложением»; строка с тем же `id` на экране остаётся.

### E8-19. Журнал

Условие: в журнале 60 записей, ответ отдаёт их по `created_at` по убыванию. Действие: открыть `/admin/audit`. Наблюдаемо: запрос `GET /api/admin/audit?limit=50&offset=0` и в нём нет параметра `action`; на экране нет фильтра действия; первая строка — `items[0]`; колонки времени, актёра, действия, типа объекта и идентификатора заполнены полями `created_at`, `actor_username`, `action`, `object_type`, `object_id`; строк 50; видна «Дальше»; «Назад» нет. Действие: нажать «Дальше». Наблюдаемо: `offset=50`, на странице 10 строк, «Дальше» нет, «Назад» есть.

### E8-20. Ключ password и архив

Условие: `details` равны `{ "password": "pw-sentinel-e8", "nested": { "password": "pw-sentinel-e8" }, "reason": "no" }`. Действие: открыть страницу журнала с этой записью. Наблюдаемо: ячейка подробностей содержит `reason` и не содержит `pw-sentinel-e8` и не содержит `password`. На `/admin/users`, `/admin/quotas`, `/admin/apps` и `/admin/audit` нет `input` с `type="password"`. На `/admin/apps` нет списка файлов архива и нет запроса к `/api/tus/`.

### E8-21. Только административные маршруты

Условие: `isAdmin === true`, открыты по очереди все пять экранов, выполнены сохранение квоты, смена профиля, остановка, удаление приложения и удаление образа. Наблюдаемо: каждый запрос — один из списка: `GET /api/admin/quota-profiles`, `POST /api/admin/quota-profiles`, `PATCH /api/admin/quota-profiles/{id}`, `POST /api/admin/quota-profiles/{id}/default`, `GET /api/admin/users`, `GET /api/admin/users/{id}`, `PUT /api/admin/users/{id}/quota`, `GET /api/admin/apps`, `POST /api/admin/apps/{id}/stop`, `DELETE /api/admin/apps/{id}`, `GET /api/admin/images`, `DELETE /api/admin/images/{id}`, `GET /api/admin/audit`. Запросов `/api/me`, `/api/session`, `/api/apps`, `/api/images`, `/api/tus` нет.

### E8-22. Повышение пользователя AD

Условие: `alice` вошла через AD, её сессия действует, `is_admin` = false. Действие: открыть карточку, выбрать «Администратор», нажать «Сохранить роль». Наблюдаемо: ушёл `PUT /api/admin/users/{id}/role` с телом `{"role": "admin"}`, ответ 200 с `{"id": "<id>"}`. В базе `ad_admin_override` = true, `is_user` = true, `is_admin` = true. `GET /api/me` действующей сессии `alice` возвращает `is_admin` = true, `GET /api/admin/users` для неё отвечает 200. В журнале `account.role_changed` с `actor_id` администратора и `details` `{"previous": {"is_admin": false, "is_user": true}, "role": "admin"}`.

### E8-23. Возврат роли пользователя

Условие: E8-22 выполнен. Действие: выбрать «Пользователь» и сохранить. Наблюдаемо: `ad_admin_override` = false, `is_admin` = false. `GET /api/me` сессии `alice` возвращает `is_admin` = false, `GET /api/admin/users` для неё — 403. Вторая запись журнала содержит `role` = `user` и `previous` `{"is_admin": true, "is_user": true}`.

### E8-24. Отказы смены роли

Условие: пользователь без `is_admin`, запрос без cookie, запрос без заголовка `X-Requested-With`, запрос с заголовком `Platform`, тело `{"role": "owner"}`, пустое тело, несуществующий `id`. Наблюдаемо: 403 `forbidden` «Недостаточно прав», 401 `unauthenticated` «Требуется вход», 403 `forbidden`, 403 `forbidden`, 422 `validation_error` «Выберите роль пользователя.», 422 `validation_error`, 404 `not_found` «Пользователь не найден.». Роль пользователя не изменилась, записей `account.role_changed` нет.

### E8-25. Роль аварийной записи

Условие: `PUT /api/admin/users/{id}/role` аварийной записи с телом `{"role": "user"}`. Наблюдаемо: 409 `conflict` «Роль аварийной учётной записи задаётся конфигурацией.», флаги записи не изменились, записи журнала нет.
## Образ результата

Один интерфейс `frontend/`. Администратор с `is_admin` переходит по четырём ссылкам. На `/admin/quotas` он видит профили, создаёт профиль, меняет девять чисел и назначает профиль по умолчанию. На `/admin/users` и в карточке он видит имя, роли последнего входа, профиль, переопределения и занятый диск сохраняет квоту через `PUT` и назначает роль пользователю AD или локальной записи. Если сервер отклоняет сжатие диска, на карточке остаются введённые числа и видны занятый и запрошенный размеры. На `/admin/apps` две таблицы: все приложения с остановкой и удалением после подтверждения slug и все образы с удалением. Журнал листается по 50 записей, новые сверху. Пользователь без `is_admin` на любом пути `/admin/*` видит «Недостаточно прав», а браузер не обращается к `/api/admin/*`.

В каталоге `frontend/src/admin/` лежат файлы из раздела «Реализация». Новых таблиц, миграций и правок `docs/00-locked-contract.md` нет.

## Противоречия контракту

Нет. Маршруты, коды `quota_shrink_rejected` и `image_in_use`, девять полей, запрет запуска чужого приложения и отказ раздела `/admin` без флага администратора взяты из контракта и не переименованы. Тела JSON, постраничность журнала и вторая таблица образов на `/admin/apps` записаны в уточнениях.


# Этап 9. Сквозная приёмка

Граница этапа — сценарии, которые проходят через несколько частей платформы, и проверки запретов. Новых возможностей нет. Имена, коды, маршруты и состояния взяты из `docs/00-locked-contract.md`. Пространство Loom `col-dump-platform` сверено: документ `project://dump/platform-contract` отсылает к этому файлу и другой границы не задаёт.

Ключи JSON, которые контракт не назвал, этап 9 берёт из уже написанных этапов API и второй набор не вводит. Тело `POST /api/session` — `username` и `password`. `GET /api/me` — `username`, `display_name`, `is_user`, `is_admin`, `quota`. Занятое — `quota.used` с полями `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`. Ключа `name` нет. Эту форму читают и этап 2, и этап 7. Образ — `id`, `filename`, `status`, `size_bytes`, `digest`, `error_code`, `error_message` (этап 4). Приложение — `id`, `image_id`, `slug`, `container_port`, `data_path`, `env` (массив `{ "name", "value" }`), `desired_state`, `runtime_status`, `url` (этап 7). Тело `PUT /api/admin/users/{id}/quota` — `profile_id` и `overrides` с девятью полями контракта; пустое переопределение — `null` (этап 8).

Изменяющий запрос в сценариях S-01–S-12, S-15–S-16 и S-18 отправляет cookie `platform_session` и заголовок `X-Requested-With: platform`. Исключения: сам `POST /api/session` ещё без cookie; публичный запрос по `url` приложения без сессии; S-13, где заголовок снят. Коды, которые контракт связал с исходом: `204` на успешный вход, `403` `forbidden`, `404` `not_found`, `409` `quota_shrink_rejected`, `503` у остановленного приложения. Успех `GET /api/me` и `GET /api/images/{id}` — `200`, успех `POST /api/images` — `201`: так уже записаны этапы 2 и 4. Других статусов успеха этап 9 не назначает.

Тело ошибки: `{"error":{"code":"<code>","message":"<text>","details":{}}}`. Текст `message` сценарии не фиксируют, кроме страницы остановки.

## Назначение

Приёмка проверяет уже описанную платформу целиком. Пользователь входит через AD, получает профиль по умолчанию и пустой том, публикует образ `linux/amd64`, создаёт остановленное приложение, запускает его по `url` без порта на хосте, останавливает с сохранением каталога, ставит второе приложение в ту же дисковую квоту, меняет образ, доводит падения до `failed` и убеждается, что чужое скрыто, администратор не запускает чужое, квота не сжимается ниже занятого, изменение без заголовка отклоняется, API не видит сокет Docker, registry не выходит через nginx, каталоги контейнеров различны, а сломанный файл nginx не становится рабочей конфигурацией.

Испытание готовит архив `docker save` снаружи платформы. Платформа этот архив принимает и не собирает образ из Dockerfile.

## Что этап не делает

- Не добавляет маршруты, коды, состояния, виды задач, экраны, таблицы и поля карточки.
- Не меняет `docs/00-locked-contract.md` и файлы других этапов.
- Не пишет код процессов API, воркера, кабинета и админки. Код этапа — проверки в `backend/tests/`.
- Не повторяет экранные критерии этапов 7 и 8 и не измеряет опрос раз в 2 секунды.
- Не назначает кодам `architecture_unsupported` и `invalid_archive` новый маршрут. У отклонённого образа их несёт поле `error_code`, чтение отвечает `200`.
- Не требует сборки из Dockerfile, реплик, сна без трафика, биллинга, своего домена, включения общего каталога, входящих TCP и UDP помимо HTTP и WebSocket, микро-ВМ, централизованных логов, отдельного хранилища секретов.
- Не требует жёсткого отказа записи в режиме `QUOTA_ENFORCEMENT=stat`. Такой отказ входит только в S-07 при `QUOTA_ENFORCEMENT=xfs`.
- Не ждёт сброса счётчика падений непрерывной работой дольше `RESTART_WINDOW_SECONDS`. Правило сброса в контракте остаётся, в S-09 его часы не идут.

### В первую версию не входит

Приёмка не требует этого и не заводит под это маршрут:

- сборка образа из Dockerfile силами платформы;
- реплики приложения;
- сон без трафика;
- биллинг;
- свой домен приложения: адрес только `url` вида `scheme://<slug>.<APPS_DOMAIN>`;
- общий каталог как включаемая возможность: S-07 и S-15 проверяют, что каталоги различны;
- входящие TCP и UDP помимо HTTP и WebSocket;
- микро-ВМ;
- централизованные логи: журнал аудита и `GET /api/apps/{id}/logs` остаются в контракте, отдельный сборщик приёмка не поднимает;
- шифрование `env` отдельным хранилищем секретов.

## Сценарии

| Идентификатор | Уровень | Что подтверждает |
| --- | --- | --- |
| S-01 | API-тест на pytest | Первый вход AD |
| S-02 | сценарий compose | Архив `linux/amd64` до `ready` и digest |
| S-03 | API-тест на pytest | Чужая архитектура и не-архив → `rejected` |
| S-04 | сценарий compose | Создание не запускает контейнер |
| S-05 | сценарий compose | `url` отвечает, порт хоста не опубликован |
| S-06 | сценарий compose | Остановка, каталог, 503 |
| S-07 | сценарий compose | Второе приложение, файлы и одна дисковая квота |
| S-08 | сценарий compose | Замена образа сохраняет slug и каталог |
| S-09 | сценарий compose | Пять падений за 300 секунд |
| S-10 | API-тест на pytest | Чужое выглядит как 404 |
| S-11 | сценарий compose | Администратор останавливает и не запускает |
| S-12 | API-тест на pytest | `409` `quota_shrink_rejected` |
| S-13 | API-тест на pytest | Нет `X-Requested-With` → `403` |
| S-14 | модульный тест | Сокет Docker и registry в nginx |
| S-15 | сценарий compose | Два контейнера не делят каталог |
| S-16 | сценарий compose | `nginx -t` бережёт рабочую конфигурацию |
| S-17 | модульный тест | Сети compose и registry |
| S-18 | API-тест на pytest | Брошенная загрузка освобождает слот |
| S-19 | API-тест на pytest | Пустой пароль и перебор |

Значения профиля `default`, с которыми сравнивает S-01: `max_apps` 5, `max_running_apps` 3, `cpu_millicores_per_app` 1000, `memory_bytes_per_app` 1073741824, `cpu_millicores_total` 2000, `memory_bytes_total` 2147483648, `disk_bytes` 10737418240, `max_images` 10, `max_image_bytes` 2147483648.

### S-01. Первый вход AD

Уровень: API-тест на pytest.

Предусловие. Профиль `default` уже есть, и он единственный с `is_default=true`. `TARGET_ARCH` здесь не участвует. Это вход AD, не аварийная учётная запись: группы не читаются. Испытание поднимает LDAPS и заполняет `AD_URL`, `AD_BASE_DN`, `AD_BIND_DN`, `AD_BIND_PASSWORD`, `AD_USER_FILTER`. `VOLUMES_ROOT` — каталог испытания.

Шаги.

1. `POST /api/session` с телом `username` и `password` и заголовком `X-Requested-With: platform`.
2. Прочитать `GET /api/me` с полученной cookie.
3. Повторить `POST /api/session` той же учётной записью.

Наблюдаемый результат. Первый ответ — `204` и cookie `platform_session`: `HttpOnly`, `SameSite=Lax`, при `TLS_MODE=on` также `Secure`, при `TLS_MODE=off` атрибута `Secure` нет. Значение cookie — идентификатор сессии и не содержит пароль. Появляется одна строка пользователя с `ad_object_guid`. Ей назначен профиль `default`. Каталог `VOLUMES_ROOT/<ad_object_guid>` существует и пуст. `GET /api/me` отвечает `200` и отдаёт `username` и `display_name` этой учётной записи, `is_user=true`, `is_admin=false`. `quota.limits` равны числам профиля `default`. `quota.used.disk_bytes` равен 0. В журнале есть `auth.login_succeeded` и `quota.assigned`. Пароля нет ни в журнале, ни в базе. Повторный вход снова даёт `204` и не создаёт вторую строку пользователя, второй `ad_object_guid` и второй каталог. Профиль с `is_default=true` по-прежнему один.

### S-02. Корректный архив linux/amd64

Уровень: сценарий compose.

Предусловие. Владелец из S-01 вошёл. `TARGET_ARCH=linux/amd64`. В проекте compose работают registry `distribution`, воркер с `SKOPEO_BIN` и `REGISTRY_URL`. Файл испытания — tar или tar.gz результата `docker save`: внутри manifest docker save или OCI, архитектура `linux/amd64`. Размер не выше `max_image_bytes`.

Шаги.

1. `POST /api/images` с `filename` и `size_bytes`, равным размеру файла.
2. Передать файл в сессию tus 1.0.0 по `Location` под `/api/tus/`.
3. Дождаться задачи `image.publish`.
4. `GET /api/images/{id}`.
5. Сверить поле `digest` с digest манифеста в репозитории `REGISTRY_NAMESPACE/<image_id>` на `REGISTRY_URL`.

Наблюдаемый результат. `POST` отвечает `201`, в теле `status=uploading`, заголовок `Location` указывает на `/api/tus/<id>`. Задача `image.publish` проверяет архив, не запуская его содержимое, и публикует образ через `skopeo copy`. `GET` отвечает `200`, итоговый `status` — `ready`. Поле `digest` — строка `sha256:` и 64 шестнадцатеричных знака в нижнем регистре; оно совпадает с digest манифеста в этом репозитории. Временный файл загрузки удалён. Промежуточный `status`, если он виден, принадлежит списку `uploading`, `validating`, `publishing`, `ready`, `rejected`. В журнале есть `image.created` и `image.ready`. Контейнер `app-*` из этого образа на публикации не появляется. Тег `imported` в registry допустим. Приёмка его не требует: запуск идёт по digest.

### S-03. Чужая архитектура и не-архив

Уровень: API-тест на pytest.

Предусловие. Владелец вошёл. `TARGET_ARCH=linux/amd64`. `SKOPEO_BIN` испытания записывает, вызывали ли его. Две загрузки одним и тем же путём, что S-02.

Ветвь архитектуры. Файл — tar или tar.gz с manifest docker save или OCI, архитектура манифеста отлична от `linux/amd64`.

Ветвь не-архива. Байты не являются ни tar, ни tar.gz.

Шаги каждой ветви.

1. `POST /api/images` и завершение передачи по tus 1.0.0.
2. Дождаться окончания `image.publish`.
3. `GET /api/images/{id}`.

Наблюдаемый результат. `GET` отвечает `200`. Обе ветви заканчиваются `status=rejected`, пустым `digest` и непустым `error_message`. У чужой архитектуры `error_code` равен `architecture_unsupported`. У не-архива `error_code` равен `invalid_archive`. Задача `image.publish` завершается `succeeded`: это постоянный отказ проверки, не временный сбой публикации, и `skopeo copy` не вызывается. Контейнер из содержимого не создаётся. Воркер удаляет файл загрузки и освобождает квоту. В журнале есть `image.rejected`. Код каталога лежит в `error_code`, а не в статусе HTTP этого чтения.

### S-04. Создание не запускает контейнер

Уровень: сценарий compose.

Предусловие. У владельца есть свой образ `ready`. Имя страницы `hello` удовлетворяет правилу `slug` и не входит в запрещённый список.

Шаги.

1. `POST /api/apps` с `image_id` этого образа, `slug` `hello`, `container_port` `8080`, `data_path` `/data`, `env` `[]`.
2. `GET /api/apps/{id}`, не вызывая start.
3. Проверить задачи объекта и список контейнеров.

Наблюдаемый результат. Карточка читается: `desired_state=stopped`, `runtime_status=pending`, `slug` равен `hello`. Задачи `app.start` нет. Контейнера `app-<app_id>` нет. В журнале есть `app.created` и нет `app.start_requested`. В течение 10 секунд после создания запрос по `url` отвечает `503` страницей `nginx/stopped.html` с текстом «приложение остановлено»: API файлов маршрутов не пишет, файл появляется при ближайшей сверке маршрутов воркера.

### S-05. Адрес после старта, порт хоста не опубликован

Уровень: сценарий compose.

Предусловие. Карточка S-04, образ `ready`, квота запуска позволяет (это первое запущенное приложение профиля `default`). Процесс образа слушает `0.0.0.0:8080` и отдаёт собственный маркер. Платформа не подставляет `PORT` и не меняет команду образа.

Шаги.

1. `POST /api/apps/{id}/start`.
2. Дождаться `runtime_status=running` и успешной задачи `app.start`.
3. Прочитать `url` из `GET /api/apps/{id}`.
4. Запросить `url` без cookie `platform_session`.
5. Осмотреть контейнер `app-<app_id>`.

Наблюдаемый результат. `desired_state=running`. `url` равен `https://hello.<APPS_DOMAIN>` при `TLS_MODE=on` и `http://hello.<APPS_DOMAIN>` при `TLS_MODE=off`. Ответ по `url` — ответ процесса, не страница `nginx/stopped.html`. Контейнер в сети `PLATFORM_NETWORK`. Публикации порта на хост нет. Контейнер не привилегированный, включён `no-new-privileges`, seccomp — умолчание Docker, лимит процессов 256, предел CPU 1000 миллиядер, предел памяти 1073741824 байта. Монтирование каталога приложения одно: источник `<VOLUMES_ROOT>/<ad_object_guid>/<app_id>`, назначение `/data`. Переменной `PORT` платформа не добавляет, команда образа не переписана. Журнал контейнера ротируется (`json-file`, `max-size=10m`, `max-file=3`). В журнале есть `app.start_requested` и `app.started`, у `app.started` в `details` есть `probe`.

### S-06. Остановка сохраняет каталог и отдаёт 503

Уровень: сценарий compose.

Предусловие. Приложение S-05 в `runtime_status=running`. В каталоге данных лежит файл, видимый процессу по `/data`.

Шаги.

1. Запомнить путь каталога и содержимое файла.
2. `POST /api/apps/{id}/stop`.
3. Дождаться завершения задачи `app.stop`.
4. Запросить прежний `url` без сессии.
5. Прочитать каталог на хосте.

Наблюдаемый результат. `desired_state=stopped`, `runtime_status=exited`. Контейнер не выполняется. `url` и `slug` те же. Каталог `<VOLUMES_ROOT>/<ad_object_guid>/<app_id>` на месте, файл тот же. Ответ по `url` имеет код `503`, тело — страница `nginx/stopped.html`, в тексте есть «приложение остановлено». Имя по-прежнему обслуживает nginx этого приложения. В журнале есть `app.stop_requested` и `app.stopped`.

### S-07. Второе приложение той же квоты

Уровень: сценарий compose.

Предусловие. `QUOTA_ENFORCEMENT=xfs`. У владельца S-06 есть первое приложение с файлом в своём каталоге. Второе имя страницы `second`. Оба образа `ready` и принадлежат ему. Воркер применяет project quota к каталогу `VOLUMES_ROOT/<ad_object_guid>`.

Шаги.

1. `POST /api/apps` для `second` с собственными `image_id`, `container_port` и `data_path` `/data`, затем `POST /api/apps/{id}/start`.
2. Дождаться `runtime_status=running` второго.
3. Сравнить каталог `/data` второго контейнера с файлом первого.
4. Записать данные вторым приложением и прочитать `quota.used.disk_bytes` владельца.
5. `PUT /api/admin/users/{id}/quota` от администратора передаёт текущий `profile_id` и `overrides` из девяти полей. `disk_bytes` — целое выше текущего `quota.used.disk_bytes` и ниже объёма, который второе приложение пытается дописать. Остальные восемь ключей равны `null`.
6. Повторить запись во втором контейнере сверх этого предела.

Наблюдаемый результат. Источник монтирования второго — `<VOLUMES_ROOT>/<ad_object_guid>/<его app_id>`, не каталог первого и не корень тома пользователя. Файла первого приложения в `/data` второго нет. `quota.limits.disk_bytes` один на владельца. `quota.used.disk_bytes` растёт от данных обоих каталогов. Запись второго контейнера сверх выставленного предела не проходит. Файл первого остаётся и входит в тот же занятый объём. `quota.used.disk_bytes` не превышает выставленный `disk_bytes`.

### S-08. Замена образа сохраняет slug и каталог

Уровень: сценарий compose.

Предусловие. Приложение владельца запущено, в его каталоге есть файл. Второй образ того же владельца в `ready` отдаёт другой маркер. `desired_state=running`.

Шаги.

1. Запомнить `slug`, `url`, `app_id` и файл.
2. `PUT /api/apps/{id}/image` с телом `{ "image_id" }` второго образа.
3. Дождаться задачи `app.replace_image` и снова `runtime_status=running`.
4. Запросить `url` и прочитать каталог.

Наблюдаемый результат. `slug` и строка `url` прежние. `app_id` и путь `<VOLUMES_ROOT>/<ad_object_guid>/<app_id>` прежние, файл на месте. `image_id` карточки — второй образ. Ответ по `url` — маркер второго образа. `desired_state` остаётся `running`. В журнале есть `app.image_replaced`.

### S-09. Пять падений за 300 секунд

Уровень: сценарий compose.

Предусловие. `RESTART_MAX_FAILURES=5`, `RESTART_WINDOW_SECONDS=300`. Образ `linux/amd64` в `ready`, его процесс завершается сразу после старта. Приложение создано и запущено: `desired_state=running`.

Шаги.

1. Дать контейнеру завершиться пять раз внутри 300 секунд.
2. После `runtime_status=failed` наблюдать дольше 30 секунд.
3. `POST /api/apps/{id}/restart`.

Наблюдаемый результат. Пока `desired_state=running` и порог не достигнут, воркер увеличивает счётчик и ставит перезапуск с задержкой 1, 2, 4, 8 секунд, потолок 30 секунд. Пауза перед следующим запуском не короче задержки этой попытки. На пятом завершении внутри окна `runtime_status=failed`, `desired_state` остаётся `running`, автоматический перезапуск не ставится. За следующие более чем 30 секунд нового контейнера и новой задачи запуска нет. В журнале есть `app.failed`. Явный `POST /api/apps/{id}/restart` создаёт задачу `app.restart`, в журнале есть `app.restart_requested`, контейнер `app-<app_id>` запускается снова. Нового вида задачи сценарий не вводит.

### S-10. Чужое приложение и чужой образ

Уровень: API-тест на pytest.

Предусловие. Два разных человека, оба вошли через AD. У A есть образ и приложение. B не администратор.

Шаги.

1. Сессией B вызвать `GET /api/images/{id}` и `DELETE /api/images/{id}` образа A.
2. Сессией B вызвать `GET /api/apps/{id}`, `POST /api/apps/{id}/start`, `POST /api/apps/{id}/stop`, `POST /api/apps/{id}/restart`, `PUT /api/apps/{id}/image`, `DELETE /api/apps/{id}`, `GET /api/apps/{id}/logs` приложения A.
3. Сессией B вызвать `GET /api/images` и `GET /api/apps`.
4. Сессией A снова прочитать свой образ и своё приложение.

Наблюдаемый результат. Каждый запрос B по чужому идентификатору — HTTP `404` и `error.code=not_found`. Списки B — JSON-массивы без этих `id`. Образ и приложение A не удалены, не остановлены и не запущены запросами B. Сессия A по-прежнему читает свои объекты.

### S-11. Администратор останавливает чужое и не запускает его

Уровень: сценарий compose.

Предусловие. Владелец вошёл через AD, его приложение выполняется: `desired_state=running`, `runtime_status=running`. Другому человеку назначена роль администратора. Он не владелец приложения.

Шаги.

1. Сессией администратора `POST /api/admin/apps/{id}/stop`.
2. Дождаться задачи `app.stop`.
3. Той же сессией `POST /api/apps/{id}/start`.
4. Отправить `POST /api/admin/apps/{id}/start`.

Наблюдаемый результат. После шага 1–2 `desired_state=stopped`, `runtime_status=exited`, контейнер не выполняется. В журнале есть `admin.app_stopped`. Шаг 3 отвечает `404` `not_found`, `desired_state` остаётся `stopped`, задачи `app.start` нет. Шаг 4 не входит в маршруты администратора: он не создаёт `app.start` и не переводит `desired_state` в `running`.

### S-12. Сжатие дисковой квоты ниже занятого

Уровень: API-тест на pytest.

Предусловие. Администратор вошёл. У пользователя в `VOLUMES_ROOT/<ad_object_guid>` есть данные, и `GET /api/me` показывает `quota.used.disk_bytes` больше нуля. Запомнен действующий `quota.limits.disk_bytes`.

Шаги.

1. `PUT /api/admin/users/{id}/quota` передаёт текущий `profile_id` и `overrides` из девяти полей. `disk_bytes` строго меньше `quota.used.disk_bytes`. Остальные восемь ключей равны `null`.
2. Снова прочитать квоту пользователя.

Наблюдаемый результат. Ответ шага 1 — HTTP `409` и `error.code=quota_shrink_rejected`. В `error.details` целые `disk_bytes_used` и `disk_bytes_requested` равны занятому и запрошенному числу. Действующий `disk_bytes` остаётся прежним. Отклонённое число пределом не становится.

### S-13. Изменение без X-Requested-With

Уровень: API-тест на pytest.

Предусловие. Есть сессия владельца и сессия администратора. Для маршрутов с `{id}` заранее созданы свои образ, приложение, пользователь и профиль, чтобы отказ был из-за заголовка, а не из-за отсутствия объекта.

Шаги.

1. Повторить каждый изменяющий маршрут ниже без заголовка `X-Requested-With`, с прочими данными верного вызова.
2. `GET /api/me` с cookie и без этого заголовка.
3. `PATCH` сессии tus под `/api/tus/` без заголовка.

Маршруты шага 1: `POST /api/session`; `DELETE /api/session`; `POST /api/images`; `DELETE /api/images/{id}`; `POST /api/apps`; `POST /api/apps/{id}/start`; `POST /api/apps/{id}/stop`; `POST /api/apps/{id}/restart`; `PUT /api/apps/{id}/image`; `DELETE /api/apps/{id}`; `PUT /api/admin/users/{id}/quota`; `POST /api/admin/quota-profiles`; `PATCH /api/admin/quota-profiles/{id}`; `POST /api/admin/quota-profiles/{id}/default`; `POST /api/admin/apps/{id}/stop`; `DELETE /api/admin/apps/{id}`; `DELETE /api/admin/images/{id}`.

Наблюдаемый результат. Каждый запрос шага 1 и шаг 3 — HTTP `403` и `error.code=forbidden`. Сессия на `POST /api/session` не создаётся, cookie нет. Остальные операции состояние не меняют: приложение не запускается и не останавливается, квота не пишется, объект не удаляется, байты tus не принимаются. `GET /api/me` без заголовка отвечает `200` и возвращает `username` и `quota`.

### S-14. Сокет Docker и registry через nginx

Уровень: модульный тест.

Предусловие. Читаются файлы репозитория `docker-compose.yml`, `nginx/nginx.conf`, `nginx/cabinet.conf.template`, `nginx/app.conf.template`. Контейнеры для этого сценария не запускаются.

Шаги.

1. Найти сервис с командой `python -m app.worker`.
2. Найти сервис процесса API пакета `app` (Uvicorn), это не воркер.
3. Прочитать тома и устройства всех сервисов.
4. Прочитать три файла nginx.

Наблюдаемый результат. Сокет Docker, которым пользуется `DOCKER_HOST`, смонтирован только у воркера. У сервиса API этого сокета нет. В файлах nginx нет отдачи сокета Docker и нет `proxy_pass` на registry. Прокси, которые описывает контракт, остаются: `/api/` кабинета на API и зона приложения на `app-<id>:<container_port>` (адрес задан переменной `$dump_upstream`).

### S-15. Два контейнера не монтируют один каталог

Уровень: сценарий compose.

Предусловие. Два приложения одного владельца запущены, как в S-07. У них разные `app_id`.

Шаги.

1. Осмотреть монтирования контейнеров `app-<app_id>`.
2. Сравнить источники между собой и с `VOLUMES_ROOT/<ad_object_guid>`.

Наблюдаемый результат. У каждого контейнера ровно одно монтирование каталога приложения. Источник — `<VOLUMES_ROOT>/<ad_object_guid>/<app_id>` этого приложения, назначение — его `data_path`. Источники различны. Ни один не монтирует корень тома пользователя, каталог другого приложения и `VOLUMES_ROOT` целиком.

### S-16. Неверный файл nginx не заменяет рабочую конфигурацию

Уровень: сценарий compose.

Предусловие. nginx уже обслуживает кабинет на `CABINET_DOMAIN` известным ответом. Воркер выполняет `nginx.reload` по одной. Каталог приложений nginx — `NGINX_APPS_DIR`.

Шаги.

1. Запомнить ответ кабинета.
2. Положить в `NGINX_APPS_DIR` файл, который `nginx -t` отвергает.
3. Поставить в таблицу `jobs` одну задачу `nginx.reload` со `status=pending`. Нового HTTP-маршрута для этого нет.
4. Дождаться, пока воркер возьмёт задачу.
5. Повторить запрос к кабинету.

Наблюдаемый результат. Воркер запускает `nginx -t`, получает ненулевой код, сигнал перезагрузки не отправляет. Задача завершается `status=failed`, текст ошибки записан. Ответ кабинета остаётся прежним. Конфигурация, которая отвечала до задачи, остаётся загруженной.

### S-17. Сети compose и registry

Уровень: модульный тест.

Предусловие. Читаются `docker-compose.yml`, `.env.example` и `nginx/nginx.conf`. Контейнеры не запускаются.

Шаги.

1. Найти сети compose и сервисы в каждой из них.
2. Прочитать публикацию портов registry и его переменные окружения.
3. Прочитать монтирование `VOLUMES_ROOT` у `api` и `worker`.

Наблюдаемый результат. Сетей две: `platform` и `apps`, имя `apps` в Docker равно `PLATFORM_NETWORK`. В сети `apps` состоят только `nginx` и `worker`; `postgres`, `registry` и `api` в ней нет. Порт registry опубликован только на `127.0.0.1`. У registry есть `REGISTRY_STORAGE_DELETE_ENABLED=true`. `VOLUMES_ROOT` смонтирован в `api` и `worker` по тому же пути, что и на хосте. У `worker` одна реплика.

### S-18. Брошенная загрузка освобождает слот

Уровень: API-тест на pytest.

Предусловие. Владелец вошёл. Он создал `max_images` образов, последний в `uploading` без новых байт: `updated_at` на 25 часов старше текущего момента. Файл `UPLOADS_ROOT/<id>` частично записан.

Шаги.

1. `POST /api/images`.
2. Выполнить проход уборщика.
3. `GET /api/images/{id}` брошенного образа.
4. `DELETE /api/images/{id}` этого образа, дождаться задачи `image.delete`.
5. `POST /api/images`.

Наблюдаемый результат. Шаг 1 — `409` `quota_exceeded`. После шага 2 образ в `rejected`, `error_code` пуст, `error_message` «Загрузка не завершена в срок», файл удалён, в журнале есть `image.rejected`. Шаг 4 — `202`, строка исчезает. Шаг 5 — `201`. Образ в `uploading` моложе суток уборщик не трогает.

### S-19. Пустой пароль и перебор

Уровень: API-тест на pytest.

Предусловие. Каталог LDAPS испытания считает соединения. Учётная запись `alice` существует.

Шаги.

1. `POST /api/session` с `username=alice` и `password=""`.
2. Пять раз `POST /api/session` с `username=alice` и неверным паролем.
3. `POST /api/session` с `username=alice` и верным паролем.
4. `POST /api/session` с `username=bob` и верным паролем.

Наблюдаемый результат. Шаг 1 — `401` `unauthenticated`, соединений с каталогом не было, `details.reason=invalid_body`. Шаг 2 — пять `401` с `reason=invalid_credentials`. Шаг 3 — `401` с тем же сообщением о неверном пароле, соединений с каталогом на этом шаге нет, `reason=throttled`. Шаг 4 — `204`.

## Критерии приёмки

- S-01. Первый успешный `POST /api/session` пользователя AD даёт `204` и cookie `platform_session` с атрибутами контракта, одну строку пользователя с `ad_object_guid`, назначение единственного профиля `default` и пустой каталог `VOLUMES_ROOT/<ad_object_guid>`. `GET /api/me` отвечает `200`, `quota.limits` совпадают с числами этого профиля, `quota.used.disk_bytes` равен 0. Пароль не хранится. Повторный вход каталог и строку не дублирует. Уровень: API-тест на pytest.
- S-02. `docker save` архитектуры `linux/amd64`, переданный по tus 1.0.0, заканчивается `status=ready`. Поле `digest` совпадает с digest манифеста в репозитории `REGISTRY_NAMESPACE/<image_id>`. Временный файл удалён, на публикации контейнер не создаётся. Уровень: сценарий compose.
- S-03. Архив с архитектурой не `linux/amd64` получает `status=rejected` и `error_code=architecture_unsupported`. Файл, который не tar и не tar.gz, получает `status=rejected` и `error_code=invalid_archive`. `GET` отвечает `200`, `digest` пуст, `skopeo copy` не вызывается. Уровень: API-тест на pytest.
- S-04. После `POST /api/apps` и до start у карточки `desired_state=stopped` и `runtime_status=pending`, задачи `app.start` нет, контейнера `app-<app_id>` нет. Уровень: сценарий compose.
- S-05. После start `runtime_status=running`, запрос `url` без сессии возвращает ответ приложения, контейнер в `PLATFORM_NETWORK` без порта на хосте, с одним монтированием своего каталога в `data_path` и с пределами профиля `default`. Уровень: сценарий compose.
- S-06. После stop каталог приложения и файл в нём на месте, `url` прежний, ответ `503` телом `nginx/stopped.html` с текстом «приложение остановлено», `runtime_status=exited`. Уровень: сценарий compose.
- S-07. Второе приложение того же пользователя не видит файл первого. Оба каталога увеличивают один `quota.used.disk_bytes`. При `QUOTA_ENFORCEMENT=xfs` запись второго сверх этого предела не проходит. Уровень: сценарий compose.
- S-08. `PUT /api/apps/{id}/image` на свой образ `ready` меняет `image_id` и оставляет `slug`, `url`, `app_id` и файлы каталога. Уровень: сценарий compose.
- S-09. Пять завершений за 300 секунд при `RESTART_MAX_FAILURES=5` дают `runtime_status=failed` и прекращают автоперезапуск. `desired_state` остаётся `running`. Новый запуск появляется только после `POST /api/apps/{id}/restart`. Уровень: сценарий compose.
- S-10. Чужой образ и чужое приложение для владельца на чтении, в списках и на изменении выглядят как HTTP `404` `not_found` и не меняются. Уровень: API-тест на pytest.
- S-11. `POST /api/admin/apps/{id}/stop` останавливает чужое приложение. `POST /api/apps/{id}/start` от администратора отвечает `404` `not_found` и не создаёт `app.start`. Административного маршрута запуска нет, и вызов такого пути приложение не запускает. Уровень: сценарий compose.
- S-12. `overrides.disk_bytes` ниже `quota.used.disk_bytes` даёт HTTP `409` `quota_shrink_rejected`, прежний предел остаётся. Уровень: API-тест на pytest.
- S-13. Каждый изменяющий маршрут контракта и `PATCH` tus без `X-Requested-With: platform` даёт HTTP `403` `forbidden` и не применяется. `GET /api/me` без заголовка отдаёт профиль. Уровень: API-тест на pytest.
- S-14. В `docker-compose.yml` сокет Docker есть только у сервиса `python -m app.worker`. Сервис API его не имеет. Файлы nginx не отдают сокет и не проксируют registry. Уровень: модульный тест.
- S-15. Два запущенных контейнера монтируют разные каталоги `<том пользователя>/<app_id>` и не монтируют один и тот же путь. Уровень: сценарий compose.
- S-16. Задача `nginx.reload` при ненулевом `nginx -t` завершается `status=failed`, сигнал перезагрузки не уходит, прежний ответ кабинета сохраняется. Уровень: сценарий compose.
- S-17. В `docker-compose.yml` две сети: `platform` и `apps` (имя в Docker равно `PLATFORM_NETWORK`). В `apps` состоят только `nginx` и `worker`. Порт registry привязан к `127.0.0.1`, `REGISTRY_STORAGE_DELETE_ENABLED=true`, `VOLUMES_ROOT` смонтирован по тому же пути в `api` и `worker`. Уровень: модульный тест.
- S-18. Образ в `uploading` старше 86400 секунд без новых байт после прохода уборщика — `rejected` с пустым `error_code`, файл удалён; `DELETE` работает, слот `max_images` освобождается. Уровень: API-тест на pytest.
- S-19. Пустой пароль даёт `401` без обращения к каталогу. Пять неудач с `invalid_credentials` за 300 секунд закрывают вход под этим именем: шестая попытка с верным паролем — `401` без обращения к каталогу, другое имя входит. Уровень: API-тест на pytest.

## Образ результата

Сдача этапа — зелёные S-01–S-19 и отсутствие новых имён в контракте. Продуктовые процессы, миграции и таблицы не появляются. Проверки читают строку пользователя, профиль квоты, образ, приложение, задачу в `jobs` и запись журнала.

Файлы и функции:

- `backend/tests/test_acceptance_api.py` — `test_s01_first_login`, `test_s03_reject_archive`, `test_s10_foreign_is_not_found`, `test_s12_quota_shrink_rejected`, `test_s13_missing_requested_with`, `test_s18_stale_upload_released`, `test_s19_login_throttle`.
- `backend/tests/test_acceptance_layout.py` — `test_s14_socket_and_registry`, `test_s17_networks_and_registry`. Модуль не поднимает compose и не открывает сокеты сервисов.
- `backend/tests/test_acceptance_compose.py` — `test_s02_ready_digest`, `test_s04_create_does_not_start`, `test_s05_slug_without_host_port`, `test_s06_stop_keeps_data_and_503`, `test_s07_second_app_quota`, `test_s08_replace_image_keeps_slug`, `test_s09_five_failures`, `test_s11_admin_stop_cannot_start`, `test_s15_distinct_mounts`, `test_s16_nginx_test_keeps_config`. Эти функции исполняются при поднятом `docker-compose.yml` репозитория.

API-тесты и модульный тест запускаются pytest по своим файлам. Сценарии compose запускаются pytest по `backend/tests/test_acceptance_compose.py`, когда проект compose уже работает: registry, воркер с сокетом Docker, nginx, PostgreSQL и API.

Пройденный прогон выглядит так. Первый вход AD оставляет одного пользователя, профиль `default` и пустой том. Верный архив становится `ready` с digest в registry. Чужой архив остаётся `rejected`. Новое приложение молчит, пока не вызван start. После start `url` отдаёт приложение и не публикует порт контейнера. Stop сохраняет файл и включает страницу «приложение остановлено» с кодом `503`. Второе приложение файлов первого не видит и пишет в ту же дисковую квоту. Замена образа не меняет адрес и каталог. Пять падений переводят `runtime_status` в `failed` до явного restart. Чужое скрыто ответом `404`. Администратор чужое останавливает и не запускает. Сжатие диска ниже занятого места возвращает `409`. Изменение без заголовка возвращает `403`. У API нет сокета Docker, nginx registry не публикует, два контейнера не делят каталог, битый файл nginx рабочую конфигурацию не сменяет.

## Противоречия контракту

Противоречий нет.

Принятые уточнения:

- Имя контейнера — `app-<uuid с дефисами>`.
- Тег `imported` у образа в registry допустим. Приёмка его не требует: запуск идёт по digest.


