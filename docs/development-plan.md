# План разработки платформы DUMP с параллельными субагентами

Рабочая копия плана от 2026-12-01. Требования продукта — docs/platform-implementation-plan.md и docs/stages/. Файл плана в Cursor этим документом не заменяется.


## Исходные условия

- Источник требований: [docs/platform-implementation-plan.md](docs/platform-implementation-plan.md) (раздел «Итог ревью» главнее текста этапов), файлы этапов [docs/stages/01-foundation.md](docs/stages/01-foundation.md) … [docs/stages/09-acceptance.md](docs/stages/09-acceptance.md), контракт [docs/00-locked-contract.md](docs/00-locked-contract.md). Имена, коды и запреты контракта не меняются.
- Loom: пространство `col-dump-platform`. Правило [.cursor/rules/loom-first.mdc](.cursor/rules/loom-first.mdc): первым действием каждого агента и субагента `loom_context_pack` с этим пространством и чтение ключей этапа; решения, ограничения и смены состояния записываются сразу как `platform/decision/<id>`, `platform/constraint/<id>`, `platform/status/<id>`. Секреты и содержимое образов не записываются.
- Состояние репозитория: кода нет, только `docs/`, `prototypes/` (три концепции кабинета) и навыки в `.agents/skills`. Папка не git-репозиторий.
- Решения пользователя: интеграционные проверки идут в WSL2 и Docker Desktop на этой машине, режим `QUOTA_ENFORCEMENT=stat`, проверка жёсткого лимита XFS (S-07) отложена. Визуальная концепция выбирается позже: перед экранами этапов 7 и 8 стоит точка решения D.
- Постоянные правила для каждого промта: нет импортов внутри функций; в TypeScript `switch` по объединениям и перечислениям заканчивается проверкой `never`; имена из контракта не переименовывать; docs не править без явного решения (см. протокол ревью).

## Принципы параллельной работы

- Контракт-первым. В документах этапов уже заданы сигнатуры (`audit.record`, `effective_limits`, `RoutingPort`, `claim_next_job(kinds)`, формы ответов админ-API). Дорожки пишут код против этих сигнатур и не ждут друг друга.
- Опережающие дорожки. Чистые модули без БД и Docker (разбор архива, шаблоны nginx, расчёт задержек, сборка параметров контейнера, логика кабинета) стартуют в первых волнах. В `main` они вливаются после гейта предыдущего этапа, ревьюятся в гейте своего этапа.
- Не больше пяти одновременных реализаторов: больше не успевает вливать оркестратор.
- Владение файлами. Каждая дорожка получает список каталогов и файлов, которые она может создавать и править. Общие точки правит только оркестратор:
  - `backend/pyproject.toml` (зависимости по этапам), `backend/app/main.py` (роутеры и middleware, порядок `PlatformHeaderMiddleware`), `backend/tests/conftest.py`;
  - `docker-compose.yml`, `.env.example`, `nginx/nginx.conf` (владелец дорожки T1.2, дальнейшие правки по этапам вливает оркестратор);
  - `backend/app/worker.py` (владельцы по очереди: T1.1, T4.D, T5.C);
  - `frontend/src/router.tsx` (T7.A, затем одна строка от T8.A).
- Цепочка миграций Alembic заранее зарезервирована: `0001_empty`, `0002_access`, `0003_quotas`, `0004_images`, `0005_apps`, `0006_nginx_reload`. `down_revision` фиксирован, файлы разных дорожек не конфликтуют.
- Изоляция. Дорожки с непересекающимися каталогами пишут в общее дерево. Дорожки, которым нужны общие файлы, идут в git worktree (`best-of-n-runner`) и вливаются оркестратором по возрастанию номера этапа.
- Сквозная трассируемость. Имя каждого теста содержит идентификатор критерия: `test_e2_17_...`, `test_s12_...`. Для этапов 1–8 критерии E*-NN из файлов этапов, для 9 — S-NN. Фикстуры этапа лежат в `backend/tests/support/<имя>.py` и подключаются через `pytest_plugins`.

## Роли субагентов

- Оркестратор (основной агент): запускает дорожки, вливает ветки, правит общие файлы, прогоняет тесты перед ревью, пишет в Loom, решает спорное, при тупике спрашивает пользователя через AskQuestion.
- `explore` (только чтение): предварительная разведка и построение матрицы «критерий → тест → файл» для ревьюеров.
- `generalPurpose`, роль «реализатор»: одна дорожка, свой список файлов. Промт: цель, владение и запреты, документы с разделами, ключи Loom, критерии для приёмки, интерфейсы-зависимости с сигнатурами, постоянные правила, команды проверки, формат отчёта (изменённые файлы, запущенные тесты, отклонения от документов, новые решения для Loom, правки общих файлов, которые должен внести оркестратор).
- `generalPurpose`, роль «ревьюер» (запрещено править файлы): две линзы на каждый гейт, всегда свежие экземпляры.
  - R-spec: соответствие критериям этапа, контракту и ключам Loom, трассируемость, отсутствие лишних имён.
  - R-risk: безопасность, гонки, идемпотентность, обработка сбоев, утечки секретов, соблюдение постоянных правил.
- `browser-use`: линза R-ux на этапах 7 и 8 (скриншоты на трёх ширинах против выбранного прототипа, сценарии входа, загрузки, запуска).
- `thermo-nuclear-code-quality-review`: на итоговом гейте этапа 9.
- `security-review` и `bugbot`: запускаются только по явной просьбе пользователя. Рекомендую security-review на гейтах 2, 4, 5, 6 и итоговом; без вашего подтверждения не запускать.

## Протокол ревью и исправлений (общий для гейтов G0–G9)

1. Вход в гейт. Оркестратор вливает все дорожки этапа в ветку `stage-N`, запускает тесты этапа (WSL) и фиксирует результат. Красные тесты — ревью не стартует.
2. `explore` строит матрицу критериев этапа к тестам и выявляет критерии без теста.
3. Ревьюеры R-spec и R-risk запускаются параллельно. Вход: файл этапа, контракт, список ключей Loom, `git diff` ветки против базы, результаты тестов, матрица. Они сами запускают тесты и ищут, а не верят отчётам реализаторов.
4. Формат замечания: идентификатор, серьёзность (blocker, major, minor, nit), ссылка на критерий, раздел контракта или ключ Loom, файл и строка, наблюдение, ожидаемое поведение, предложенное исправление. Вердикт PASS или FAIL.
   - blocker: нарушен контракт или критерий, утечка секрета, обход проверки прав.
   - major: неверное поведение, гонка, критерий без теста.
   - minor и nit: стиль и ясность.
5. Исправления. Оркестратор склеивает замечания, раздаёт владельцам дорожек, независимые исправления идут параллельно. Каждое исправление добавляет или меняет тест. После исправлений полный прогон тестов этапа и повторное ревью только изменённых файлов теми же линзами (новые экземпляры).
6. Выход: ноль blocker и major, тесты зелёные, критерии покрыты. Minor и nit записываются в Loom `platform/status/stage-N-backlog`. Не больше трёх раундов; при незакрытом blocker оркестратор спрашивает пользователя.
7. Если ревьюер считает, что виноват документ, а не код: код не отклоняется от документа. Оркестратор выносит вопрос пользователю; после согласия правятся stage-файл и общий план тем же способом, что в прошлом проходе, и записывается решение в Loom.
8. Запись и тег. Оркестратор пишет `platform/status/stage-N-gate` (дата, коммит, число замечаний по раундам, ссылка на backlog), мержит `stage-N` в `main`, ставит тег `stage-N-done`.

## Протокол Loom

- Перед этапом: `loom_context_pack(namespace=col-dump-platform, query=<тема этапа>)` у оркестратора. Каждый субагент читает ключи своего этапа через `loom_memory_get`.
- Устаревшее: knowledge `project://dump/stage-04-images` и остальные stage-документы в Loom старше правок второго прохода. До этапа 0 они заменяются содержимым файлов `docs/stages`; пока не заменены, верен текст файлов.
- Конфликтные факты (в очереди Review на панели Loom около 29): не блокируют работу, но снижают ранг в поиске; пользователю стоит разобрать очередь до гейта G1.
- Новые решения во время работы записываются в момент принятия, по одному на ключ.

## Схема зависимостей

```mermaid
flowchart TD
  P0["P0 Preparation and spikes"] --> P1["P1 Foundation"]
  P1 --> P2["P2 Access"]
  P2 --> P3["P3 Quotas and journal"]
  P3 --> P4["P4 Images"]
  P4 --> P5["P5 Runtime"]
  P5 --> P6["P6 nginx routes"]
  P0 -.-> T4A["T4.A archive and skopeo pure"]
  P0 -.-> T6A["T6.A render and templates pure"]
  T4A --> P4
  T6A --> P6
  P1 --> T7A["T7.A cabinet logic layer"]
  P1 --> T8A["T8.A admin logic layer"]
  DesignGate["Design Gate D concept choice"] --> T7B["T7.B cabinet screens"]
  DesignGate --> T8B["T8.B admin screens"]
  T7A --> T7B
  T8A --> T8B
  T7B --> P7["P7 Cabinet gate"]
  T8B --> P8["P8 Admin gate"]
  P5 --> P7
  P3 --> P8
  P6 --> P9["P9 Acceptance"]
  P7 --> P9
  P8 --> P9
```

Волны (в скобках число одновременных реализаторов):

- Волна 1 (5): T1.1, T1.2, T1.3, T4.A, T6.A.
- Волна 2, после G1 (5): T2.A, T2.B, T3.pure, T5.pure, T7.A.
- Волна 3, после G2 (3–4): T3.A, T3.B, T8.A; T7.B и T8.B стартуют в любом свободном слоте волн 3–6 после решения D.
- Волна 4, после G3 (3): T4.B (миграция и модели первыми, около 15 минут), затем T4.C и T4.D параллельно.
- Волна 5, после G4 (4): T5.A (миграция первой), затем T5.B, T5.C, T5.D параллельно.
- Волна 6, после G5 (3): интеграция T6.A, T6.B, T6.C.
- Волна 7, после G6–G8 (3–4): T9.A–T9.D.

## Этап 0. Подготовка и спайки

- Документы: [docs/platform-implementation-plan.md](docs/platform-implementation-plan.md) (раздел «Итог ревью»), [.cursor/rules/loom-first.mdc](.cursor/rules/loom-first.mdc).
- Loom: `platform/status/loom-namespace`, `platform/status/authoritative-contract`, `platform/status/spec-review-2`, `platform/artifact/implementation-plan`.
- Оркестратор, последовательно:
  - сохранить этот план как `docs/development-plan.md`, записать указатель `platform/artifact/development-plan`;
  - `git init`, `.gitignore` (`node_modules`, `.venv`, `__pycache__`, `dist`, `.env`, каталоги данных), базовый коммит, ветки `stage-N`, `stage-N/track-X`;
  - зафиксировать цепочку миграций и соглашение об именах тестов; в конфигурации линтера включить правило import-outside-top-level (ruff PLC0415), для TypeScript `strict`;
  - согласовать frontend-имена между документами: этап 7 называет клиент `apiJson` и `apiTus`, этап 8 использует `apiRequest` и `useCabinetSession()` с полями `ready` и `isAdmin`; правка stage-файлов и общего плана, решение `platform/decision/frontend-api-client`;
  - заменить устаревшие stage-документы в Loom (подобрать операцию через `loom_op help knowledge`);
  - проверить WSL2: Python 3.12, Node, Docker Desktop с интеграцией WSL, `docker compose`, PostgreSQL 16 из compose. Каталоги данных и временные файлы тестов держать на ext4 внутри WSL, не на `/mnt/c`: проверки режимов `0700` и `0777` там не работают. `VOLUMES_ROOT`, `UPLOADS_ROOT` и `NGINX_APPS_DIR` монтировать по тому же пути, что на хосте.
- Три параллельных спайка (`generalPurpose`, без продуктового кода, отчёт в Loom):
  - A, тестовый сервер LDAPS: способ имитировать каталог для E2-17…24, E2-61, E2-64 со счётчиком соединений и порядком bind (контейнер OpenLDAP с собственным CA или ldap3 MOCK плюс TLS-обёртка). Результат: прототип `backend/tests/support/ldap_server.py` или рекомендация.
  - B, путь pull образа на Docker Desktop: какое значение `REGISTRY_URL` работает одновременно для skopeo из контейнера воркера и для `docker pull` демоном (`registry:5000` с записью hosts, либо `host.docker.internal:5000` с `insecure-registries`). Результат: `platform/constraint/dev-registry-url` и dev-файл compose-override.
  - C, необязательный: loopback-образ XFS с `prjquota` в WSL2. Успех — S-07 прогоняется локально, иначе остаётся отложенным (`platform/constraint/xfs-acceptance-deferred`).
- Гейт G0: R-spec проверяет правки документов и согласованность имён; R-risk проверяет воспроизводимость спайков. Исправления, повтор по протоколу.

## Этап 1. Каркас

- Документы: [docs/stages/01-foundation.md](docs/stages/01-foundation.md), контракт разделы 4, 5, 6. Критерии E1-01…E1-10.
- Loom: `platform/decision/stack`, `networks-and-registry`, `volume-layout`, `threat-model`, `status/authoritative-contract`.
- T1.0 (оркестратор): `backend/pyproject.toml` без зависимостей поздних этапов, пакет `app`, пустой `tests`.
- Дорожки (параллельно):
  - T1.1 backend: `config.py`, `main.py` с `GET /api/health`, `worker.py` (только сон и проверка БД), `Dockerfile`, Alembic с `0001_empty`, тесты config, health, миграции, воркер. Критерии E1-02…06, E1-09.
  - T1.2 инфраструктура: `docker-compose.yml` (две сети `platform` и `apps`, registry на `127.0.0.1`, `REGISTRY_STORAGE_DELETE_ENABLED`, healthcheck, logging, одна реплика воркера, одинаковый путь `VOLUMES_ROOT`), `.env.example` со всеми именами раздела 6, кабинет `nginx/nginx.conf` с `client_max_body_size 1m` на `/api/`, `nginx/Dockerfile` со сборкой фронтенда, тест раскладки compose. Критерии E1-01, E1-07, E1-08, E1-10.
  - T1.3 frontend: Vite, React, TypeScript, одна страница «Платформа», Vitest, `npm run build`.
  - Опережающие: T4.A (`images/archive.py`, `images/skopeo.py`, генератор тестовых архивов, двойник skopeo) и T6.A (`nginx/app.conf.template`, `stopped.html`, `render.py`, `body_limit.py`; `nginx.conf` не трогает).
- Гейт G1: R-spec (матрица E1-01…10, контракт §4–6); R-risk (сокет Docker только у воркера, registry привязан к loopback, секреты пусты в примере, `QUOTA_ENFORCEMENT` и `TLS_MODE` отвергают чужие значения). Выход: `docker compose up --build` здоров в WSL, тесты этапа зелёные, `alembic upgrade head` проходит.
- Loom: `platform/status/stage-1-gate`.

## Этап 2. Доступ

- Документы: [docs/stages/02-access.md](docs/stages/02-access.md), контракт §3, 7, 13, 14. Критерии E2-01…E2-69.
- Loom: `platform/decision/auth-ad`, `stage-2-audit-events`, `stage-2-me-quota-zeros`, `stage-2-profile-assignment`, `threat-model`, `platform/artifact/stage-2-access`.
- Дорожки:
  - T2.A ядро: миграция `0002_access`, модели, `audit.py`, `sessions.py`, `cookies.py`, `csrf.py` (middleware), `throttle.py`, `users.py`, `service.py`, `api/sessions.py`, тесты E2 на стороне БД. Оркестратор подключает роутер и middleware в `main.py`.
  - T2.B каталог: `directory.py` (`CERT_REQUIRED`, экранирование фильтра, порядок bind, objectGUID через `bytes_le`), `break_glass.py` (argon2id), `volumes.py` (`0700`), двойник LDAPS из спайка A, тесты E2-17…24, 46…55, 61, 64.
  - Опережающие в волне: T3.pure (`quotas/effective.py`, `directory_size.py`, `paths.py`, схемы чисел), T5.pure (сборка параметров `containers.create`, расчёт задержек автоперезапуска, `probe.py`, команды `xfs_quota`, протокол сокета логов), T7.A (логика кабинета: `api/client.ts`, `errors.ts`, `types.ts`, `uploadImage.ts`, `poll.ts`, `appPolling.ts`, `RequireSession`; Vitest с подменой fetch и таймеров, имена клиента по решению этапа 0).
- Гейт G2: R-spec (E2-01…69); R-risk (пароль нигде не оседает, одинаковый 401 для разных отказов, флаги cookie, точное сравнение `X-Requested-With`, отсутствие `CERT_NONE`, пустой пароль, окно перебора и `throttled`, подстановка фильтра, объём логов). Рекомендуемое расширение: security-review после согласия.
- Loom: `platform/status/stage-2-gate`.

## Этап 3. Квоты и журнал

- Документы: [docs/stages/03-quotas.md](docs/stages/03-quotas.md), контракт §8, 13, 14. Критерии E3-01…E3-50.
- Loom: `platform/decision/jobs-schema`, `admin-api-shapes`, `quotas-admin`, `stage-2-profile-assignment`, `volume-layout`, `me-response`.
- Дорожки:
  - T3.A данные и сервисы: миграция `0003_quotas` (профили, переопределения, **единственное определение `jobs`**, `users.quota_profile_id`, `users.xfs_project_id` из последовательности), модели, `service.py` (`assign_default_profile(db, user_id, *, audit)`), `quotas/jobs.py`, вызов назначения профиля при первом входе (правка файла этапа 2 принадлежит T3.A).
  - T3.B админ-API: `admin_gate.py`, `admin_quotas.py`, схемы, журнал с `limit`, `offset`, `actor_username`, `GET /api/me` через `quota_view`. Пишется против сигнатур T3.A.
  - T8.A (опережающая): `admin/AdminGate.tsx`, `numbers.ts`, `redactDetails.ts`, `adminApi.ts`, `routes.tsx`, Vitest.
- Гейт G3: R-spec (E3-01…50, формы ответов совпадают с `admin-api-shapes`); R-risk (FOR UPDATE и advisory-блокировки, атомарность отказа сжатия, идемпотентность `jobs_one_active`, порядок слоя `admin_gate`: 401, 403, заголовок, 404, миграция поверх данных этапа 2 по E3-02 и E3-32).
- Loom: `platform/status/stage-3-gate`.

## Этап 4. Образы

- Документы: [docs/stages/04-images.md](docs/stages/04-images.md), контракт §9, 11. Критерии E4-01…E4-26.
- Loom: `platform/decision/image-contract`, `upload-body-limit`, `upload-janitor-and-archive-limits`, `jobs-schema`, `platform/constraint/image-in-use-until-stage-5`, `platform/artifact/stage-04-images` (после замены knowledge).
- Дорожки:
  - T4.A разбор архива и skopeo (с волны 1): без извлечения содержимого, лимит распаковки, платформа OCI из конфигурации, каталоги и ссылки `docker save` допустимы.
  - T4.B данные и API: миграция `0004_images`, модели, роутер, админ-список `{items}`, `image_in_use` (возвращает ложь), `image_usage` в `GET /api/me`.
  - T4.C tus: `images/tus.py`, потоковая запись, `411` и `413`, `fsync`, `updated_at`.
  - T4.D воркер: `images/worker.py` (publish и delete), `images/janitor.py`, `app/jobs.py` (`enqueue_once`, `claim_next_job(kinds)`, `release_stuck_jobs`), цикл тяжёлых задач, `TMPDIR` skopeo.
- Гейт G4: R-spec (E4-01…26); R-risk (бомба и обход путей в архиве, исполнение содержимого невозможно, гонки смещений tus, argv skopeo без оболочки, переходы состояний и уборщик, удаление файла после публикации). Рекомендуемое расширение: security-review.
- Loom: `platform/status/stage-4-gate`.

## Этап 5. Рантайм

- Документы: [docs/stages/05-runtime.md](docs/stages/05-runtime.md), контракт §8, 10, 11, 13, 14. Критерии E5-01…E5-38.
- Loom: `platform/decision/runtime`, `container-name`, `container-limits-and-probe`, `worker-threads`, `volume-layout`, `threat-model`, `jobs-schema`, `platform/constraint/image-in-use-until-stage-5` (после гейта записывается, что функция стала живой).
- Дорожки:
  - T5.A приложения: миграция `0005_apps` (первой, остальные ждут её слияния), `api/apps.py`, правила полей, проверка квоты запуска под `pg_advisory_xact_lock`, администраторские stop и delete со списком `{items}`, живой `image_in_use`, занятость в `GET /api/me`.
  - T5.B обработчики: `containers.py`, `handlers.py` (шесть видов), `probe.py`, `routing.py` с `RoutingPort` и `MemoryRouting`, локальный кэш образов, расширение `image.delete`.
  - T5.C воркер и супервизор: `worker.py` из трёх потоков (`general`, `heavy`, `logs`), `supervisor.py`, `janitor.py`, ремонт `running` при старте, `HANDLERS`, слот для прохода сверки маршрутов.
  - T5.D логи и квота: `logs.py` (unix-сокет и токен), `quota_job.py` (`xfs` и `stat`, проверка `xfs` при старте), `GET /api/apps/{id}/logs`.
- Docker в тестах подменяется; один дымовой тест на настоящем Docker в WSL (отдельный маркер).
- Гейт G5: R-spec (E5-01…38); R-risk (параметры контейнера точно по списку, нет привилегий и портов, условный `UPDATE` записи `running`, безопасность потоков и соединений, права и токен сокета, значения `env` не попадают в журнал и логи, защита пути при удалении каталога приложения). Рекомендуемое расширение: security-review.
- Loom: `platform/status/stage-5-gate`.

## Этап 6. Маршруты nginx

- Документы: [docs/stages/06-nginx.md](docs/stages/06-nginx.md), контракт §12. Критерии E6-01…E6-25.
- Loom: `platform/decision/nginx`, `routing-reconcile`, `upload-body-limit`, `cabinet-client-max-body-size`, `container-name`, `nginx-upstream-host`, `url-scheme`, `published-apps-open`, `networks-and-registry`.
- Дорожки:
  - T6.A шаблон и конфигурация: чистая часть уже готова с волны 1; интеграция: `nginx/nginx.conf` (карта WebSocket, `resolver`, `worker_shutdown_timeout`, `location /api/tus/`), проверка настоящим `nginx -t` в контейнере.
  - T6.B маршрутизация и сверка: `routing.py` (атомарная запись), `reconcile.py`, `jobs.py`; сверка раз в 5 секунд подключается к потоку `general`.
  - T6.C перезагрузка: `handler.py`, `control.py`, advisory-блокировка, отпечаток каталога, `.reload-ok`, повтор через 60 секунд, миграция `0006_nginx_reload`, регистрация в `HANDLERS`.
- Гейт G6: R-spec (E6-01…25); R-risk (подстановка маркеров не допускает инъекции директив, `nginx -t` и reload без оболочки, остановка цикла отпечатков, ответ 503 с `Cache-Control: no-store`, WebSocket, сокет Docker и registry недоступны через nginx). Дымовая проверка: страница остановки, проксирование, `Upgrade`. Рекомендуемое расширение: security-review.
- Loom: `platform/status/stage-6-gate`.

## Этап 7. Кабинет

- Документы: [docs/stages/07-cabinet.md](docs/stages/07-cabinet.md), контракт §15. Критерии E7-01…E7-24.
- Loom: `platform/decision/me-response`, `url-scheme`, `quotas-admin`, `container-limits-and-probe`, `upload-body-limit` (чанк 16 МиБ).
- Дорожки:
  - T7.A логика: сделана в волне 2; работает на моках, построенных по документам.
  - Точка решения D: пользователь выбирает концепцию из `prototypes/` (Precision, Editorial или Swiss). После выбора `explore` извлекает токены и компоненты выбранного прототипа.
  - T7.B экраны: `LoginPage`, `ImagesPage`, `AppsPage`, `AppPage`, `CabinetLayout`. Опорные навыки: `.agents/skills/design-taste-frontend`, `frontend-design`, `animate`, `emil-design-eng`, `mobile-native`, `break-ui`.
- Гейт G7: R-spec (E7-01…24 через Vitest и тесты компонентов); R-risk (значения `env` и логи рисуются как текст, нет сборки адреса на клиенте, `X-Requested-With` только на изменяющих запросах, условия опроса и приостановка скрытой вкладки, `never`-проверки в `switch` по статусам); R-ux через `browser-use` (три ширины, сравнение с прототипом, сценарии входа, загрузки, запуска) и проверка худшими данными `break-ui`.
- Loom: `platform/status/stage-7-gate`.

## Этап 8. Админка

- Документы: [docs/stages/08-admin.md](docs/stages/08-admin.md), контракт §3, 8, 13, 14, 15. Критерии E8-01…E8-21.
- Loom: `platform/decision/admin-api-shapes`, `quotas-admin`, `platform/artifact/stage-08-admin`, `threat-model`.
- Дорожки: T8.A логика (волна 3), T8.B экраны после решения D (`QuotasPage`, `UsersPage`, `UserCardPage`, `AppsPage` с двумя таблицами, `AuditPage`), визуальная проверка.
- Гейт G8: R-spec (E8-01…21); R-risk (без прав нет ни одного запроса к `/api/admin/*`, `redactDetails`, нет `input type="password"`, регулярное выражение чисел, обработка `quota_shrink_rejected` без перечитывания); R-ux через `browser-use`.
- Loom: `platform/status/stage-8-gate`.

## Этап 9. Сквозная приёмка

- Документы: [docs/stages/09-acceptance.md](docs/stages/09-acceptance.md). Сценарии S-01…S-19.
- Loom: все `platform/decision/*`; `platform/constraint/xfs-acceptance-deferred`, `dev-registry-url`.
- Дорожки (параллельно):
  - T9.A `test_acceptance_api.py`: S-01, S-03, S-10, S-12, S-13, S-18, S-19.
  - T9.B `test_acceptance_layout.py`: S-14, S-17.
  - T9.C `test_acceptance_compose.py` на живом compose в WSL: S-02, S-04, S-05, S-06, S-08, S-09, S-11, S-15, S-16. S-07 в режиме `xfs` отложен, если спайк C не удался.
  - T9.D необязательная: сквозной прогон кабинета и админки в браузере против живого стека (вход, загрузка, создание, запуск, остановка, админ-экраны).
- Гейт G9, итоговый: R-spec по всей матрице E1–E8 и S; R-risk по всему репозиторию; `thermo-nuclear-code-quality-review` по полному diff; рекомендуемое security-review по всему репозиторию после согласия. Исправления и повторное ревью по протоколу.
- Результат: тег `v1-acceptance`, Loom `platform/status/acceptance`, список отложенного (S-07 на XFS, backlog minor).

## Вне плана

- Жёсткая проверка предела XFS (S-07), пока нет Linux-хоста с XFS и `prjquota`.
- Нерешённые вопросы второго ревью спецификации: блочный учёт диска и кэш занятого объёма, короткий TTL сессии администратора, вывод пользователей из эксплуатации при отключении в AD, вариант без registry.
- CI и промышленное развёртывание.
- Security-review и bugbot без явного согласия пользователя.

## Риски

- Docker Desktop: демон работает в своей ВМ, поэтому адрес registry для `docker pull` может не совпасть с адресом для skopeo из контейнера. Закрывается спайком B до этапа 1.
- Файловая система `/mnt/c` в WSL не хранит режимы: проверки `0700` и `0777` проходят только на ext4.
- Тестовый LDAPS-сервер с проверкой сертификата: сложный артефакт; закрывается спайком A, иначе критерии E2-61 и E2-64 останутся без теста.
- Общие файлы (`main.py`, `worker.py`, `nginx.conf`, compose): единственный источник конфликтов слияния, правит оркестратор.
- Ревью-цикл: до трёх раундов на гейт. При бесконечных правках оркестратор спрашивает пользователя, а не расширяет цикл.