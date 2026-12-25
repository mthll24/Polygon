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
