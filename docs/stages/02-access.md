# Этап 2. Доступ

Дата: 2026-12-01. Контракт: `docs/00-locked-contract.md`, разделы 3, 6, 7, 13, 14 и граница §16 пункт 2. Пространство Loom: `col-dump-platform`. Имена, коды и запреты контракта этот документ не меняет.

Граница этапа: сессии, LDAPS, аварийный вход, создание пользователя и каталога тома, `GET /api/me`. Занятая квота и лимиты профиля в этом ответе — нули. Журнал аутентификации пишет функция `audit.record`; таблица `audit_events` создаётся здесь.

## Назначение

Этап даёт вход в API платформы.

Пользователь группы `AD_USERS_GROUP` и администратор группы `AD_ADMINS_GROUP` получают сессию. Один человек может состоять в обеих группах; сессия хранит оба флага, снятые в момент входа. Аварийная локальная учётная запись администратора входит без AD, только когда `BREAK_GLASS_ENABLED` равен `true`.

Первый успешный вход создаёт строку пользователя и пустой каталог тома. Повторный вход того же человека обновляет ту же строку. `GET /api/me` возвращает имя, отображаемое имя, флаги сессии и объект квоты из нулей.

События `auth.login_succeeded`, `auth.login_failed` и `auth.logout` сохраняются сразу: их нельзя отложить до этапа журнала.

## Что этап не делает

- Профили квот, начальный профиль `default` и назначение профиля создаёт этап 3.
- Числа лимитов из §8 и расчёт занятого места подставляет этап 3. Здесь `limits` и `used` равны нулю.
- `GET /api/admin/audit` и события квот остаются этапу 3. Таблицу `audit_events` этап 3 заново не создаёт.
- Образы, приложения, очередь `jobs`, Docker, registry, skopeo и nginx этот этап не вызывает.
- Экран `/login` относится к этапу 7. Здесь только HTTP API.
- `SESSION_SECRET` не входит в значение cookie и не проверяется при чтении сессии.
- Вложенные группы и `primaryGroupID` не читаются.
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
| `is_user` | `boolean` | NOT NULL | Членство в `AD_USERS_GROUP` на последнем успешном входе |
| `is_admin` | `boolean` | NOT NULL | Членство в `AD_ADMINS_GROUP` на последнем успешном входе. У аварийной строки true |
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

`GET /api/me` берёт `username` и `display_name` из `users`, а `is_user` и `is_admin` из `sessions`. Повторное чтение групп AD на `GET /api/me` не выполняется.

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

`reason` неуспешного входа — одно из значений: `invalid_body`, `invalid_credentials`, `not_in_group`, `break_glass_disabled`, `ad_unavailable`, `ambiguous_directory`, `throttled`.

У `invalid_body` поле `username` — пустая строка, если в теле не было строкового `username`. В остальных неуспешных записях `username` — отправленная строка. Других ключей в `details` этих трёх действий нет.

### Пакет `app.auth` и функция `audit.record`

Импорты стоят в начале модуля.

| Функция | Файл | Поведение |
| --- | --- | --- |
| `audit.record(db, *, actor_id, action, object_type, object_id, details) -> UUID` | `backend/app/audit.py` | Вставляет строку `audit_events` в переданную сессию SQLAlchemy и возвращает `id`. Транзакцию не фиксирует. Если среди ключей верхнего уровня `details` есть `password`, `filter` или `bind_password`, строку не вставляет и возбуждает ошибку |
| `directory.authenticate(username, password) -> DirectoryUser` | `backend/app/auth/directory.py` | Полный сценарий AD ниже. `DirectoryUser`: `dn`, `object_guid`, `display_name`, `is_user`, `is_admin`. Исключения: `DirectoryUnavailable`, `AmbiguousDirectory`, `InvalidCredentials`, `NotInGroup` |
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
| Bind успешен, членства в `AD_USERS_GROUP` и в `AD_ADMINS_GROUP` нет | 403 | `forbidden` | `Нет членства в группе платформы.` |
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
   - `NotInGroup` — 403, сообщение о членстве, `reason=not_in_group`; строку `users` не вставлять и не обновлять, сессию и каталог тома не создавать.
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

Библиотека `ldap3`. Оба соединения идут на `AD_URL`. Понижения до `ldap://` и StartTLS нет. Оба соединения создаются с `ldap3.Tls(validate=ssl.CERT_REQUIRED)`: цепочка сертификата сервера проверяется по хранилищу доверия образа `backend`, имя хоста из `AD_URL` сверяется с сертификатом. Значение `ldap3` по умолчанию, `CERT_NONE`, не допускается: при нём пароль пользователя отдаётся любому, кто подменил каталог. Корпоративный центр сертификации попадает в хранилище при сборке образа (файл в `/usr/local/share/ca-certificates` и `update-ca-certificates`) или через стандартную переменную OpenSSL `SSL_CERT_FILE` процесса; новой переменной платформы это не добавляет. Сертификат, не прошедший проверку, — `DirectoryUnavailable`. Таймаут соединения и таймаут операции — 5 секунд. Ошибка сети, TLS, таймаута и служебного bind — `DirectoryUnavailable`.

Порядок внутри `directory.authenticate`:

1. Bind служебной учётной записи: пользователь `AD_BIND_DN`, пароль `AD_BIND_PASSWORD`, простой bind.
2. Поиск записи. База `AD_BASE_DN`, область subtree, предел размера 2. Атрибуты: `distinguishedName`, `objectGUID`, `displayName`. Фильтр — `AD_USER_FILTER`, где единственное `{username}` заменено на `ldap3.utils.conv.escape_filter_chars(username)`. Экранирование выполняется до подстановки, подстановка однократная.
3. Ноль записей — `InvalidCredentials`. Bind с паролем пользователя не выполняется. DN из имени пользователя не собирается.
4. Две записи или отказ каталога из-за предела выборки — `AmbiguousDirectory`. Bind с паролем пользователя не выполняется.
5. Одна запись — простой bind на `AD_URL` с DN этой записи и паролем запроса. Неуспешный bind — `InvalidCredentials`.
6. После успешного bind пользователя служебная учётная запись читает `memberOf` этой же записи (поиск base по её DN). Это чтение групп стоит позже успешного bind.
7. `object_guid` считается так: сырые 16 байт `entry['objectGUID'].raw_values[0]`, затем `uuid.UUID(bytes_le=...)`. В строке и в пути тома — `str(uuid)` в нижнем регистре.
8. `display_name` — строка атрибута `displayName`. Если ldap3 отдал список, берётся первый элемент. Если атрибута нет или строка пустая, `display_name` равен `username`.
9. `is_user` истинен, когда какое-либо значение `memberOf` равно `AD_USERS_GROUP` сравнением `casefold` всей строки DN. `is_admin` считается так же по `AD_ADMINS_GROUP`. Вложенные группы не раскрываются, правило `1.2.840.113556.1.4.1941` не используется, `primaryGroupID` не читается.
10. Оба флага ложны — `NotInGroup`.

`AD_USERS_GROUP` и `AD_ADMINS_GROUP` задаются полными DN.

### Аварийный вход

Ветка начинается только из `break_glass.matches`. Соединения с `AD_URL` нет.

`BREAK_GLASS_ENABLED` включён только при точном значении `true`. `TRUE`, `True`, `1` и `false` выключены. При выключенном флаге `authenticate` возбуждает `BreakGlassDisabled` и хеш не проверяет. Верный пароль в этом состоянии даёт тот же HTTP 401, что и неверный пароль.

При включённом флаге библиотека `argon2-cffi` проверяет PHC-строку. Импорт модуля — `argon2`. Проверка: строка `BREAK_GLASS_PASSWORD_HASH` начинается с `$argon2id$`, затем `argon2.PasswordHasher().verify(hash, password)`. Любой другой тип PHC, в том числе `argon2i` и `argon2d`, — `InvalidCredentials` до вызова `verify`. Исключение библиотеки при неверном пароле — тоже `InvalidCredentials`.

Успех даёт локального администратора: `is_user` false, `is_admin` true, `ad_object_guid` NULL, `display_name` равен `username`.

### Пользователь, каталог тома, сессия

Пользователь AD записывается так: `INSERT` по `ad_object_guid`, при конфликте индекса `users_ad_object_guid_key` обновляются `username`, `display_name`, `is_user`, `is_admin`, `last_login_at`. Не обновляются `id`, `ad_object_guid`, `volume_path`, `created_at`.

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
5. **Группы.** Сравниваются полные DN без учёта регистра, только прямые значения `memberOf`. Вложенность и основная группа AD в членство не входят. Группы платформы должны присутствовать в `memberOf` сами.
6. **Один ответ на разные отказы пароля.** Неразобранное тело, неверный пароль, неизвестное имя, выключенная аварийная учётка и чужой тип PHC возвращают один и тот же 401 `unauthenticated`. Различие остаётся в `audit_events.details.reason`. Новый код для кривого тела не вводится.
7. **Несколько записей фильтра.** Больше одной записи даёт уже существующий 503 `ad_unavailable`. В журнале при этом `reason=ambiguous_directory`. Ноль записей даёт 401 и не проверяет пароль bind-ом пользователя.
8. **Фильтр.** В `AD_USER_FILTER` требуется ровно одна подстрока `{username}`. Иначе 503 до сетевого вызова.
9. **Аварийный флаг и имя.** Включено только точное `true`. Совпадение имени посимвольное. Пустой `BREAK_GLASS_USERNAME` не включает аварийную ветку ни для какого имени.
10. **Аварийная строка.** `is_user=false`, `is_admin=true`, `ad_object_guid` NULL, том в `VOLUMES_ROOT/<user_id>`. Это локальный администратор, не член `AD_USERS_GROUP`.
11. **Cookie и срок.** В cookie лежит только UUID сессии. `SESSION_SECRET` на этом этапе в сессию не входит. Срок абсолютный, от `created_at`, без продления.
12. **Повторный вход.** Вторая строка `users` не создаётся. Обновляются `username`, `display_name`, `last_login_at` и флаги строки пользователя. Прежние сессии сохраняют свои флаги до срока или отзыва. После смены имени старая сессия видит новое имя, потому что имя читается из `users`, а флаги — из `sessions`.
13. **Пустой `displayName`.** Подставляется `username`.
14. **Каталог тома.** Режим ровно `0700`, выставляется `chmod`. `VOLUMES_ROOT` уже существует.
15. **Черновик `d.md`.** Стек и коды этого этапа берутся из контракта и из решения Loom `platform/decision/auth-ad`: прямой bind по LDAPS, затем своя сессия в PostgreSQL, пароль AD не хранится. Черновик со стеком Go этап не задаёт.
16. **Простой bind.** Пароль AD проверяется простым bind ldap3 по DN найденной записи. Служебный bind только ищет запись и группы.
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

E2-24. Bind пользователя успешен, `memberOf` не содержит ни DN `AD_USERS_GROUP`, ни DN `AD_ADMINS_GROUP`: HTTP 403, `error.code` = `forbidden`, `error.message` = `Нет членства в группе платформы.`, `error.details` = `{}`. Строк `users` и `sessions` нет. Журнал: `auth.login_failed`, `details.reason` = `not_in_group`. Текст `details` не содержит пароль и не содержит значение `AD_USER_FILTER`.

E2-25. Пользователь уже вошёл из группы пользователей. Следующий успешный bind приходит без обеих групп платформы. Прежние `username`, `display_name`, `is_user`, `is_admin`, `last_login_at` и `id` строки `users` те же. Новой строки `sessions` нет. Ответ HTTP 403 с сообщением о членстве. `actor_id` новой строки журнала NULL.

E2-26. Сессия выдана при членстве только в `AD_USERS_GROUP`. Затем обе группы платформы из `memberOf` исчезают, и новый `POST /api/session` возвращает 403. `GET /api/me` со старой cookie возвращает HTTP 200, `is_user` = true, `is_admin` = false.

E2-27. Успешный вход только из `AD_USERS_GROUP` при `TLS_MODE=off`: HTTP 204, тело пустое. `Set-Cookie` содержит имя `platform_session`, значение, равное каноническому нижнему регистру `sessions.id`, `HttpOnly`, `Path=/`, `SameSite=Lax`, `Max-Age`, равный десятичной записи `SESSION_TTL_SECONDS`. В этом заголовке нет `Secure` и нет `Domain`.

E2-28. Успешный вход при `TLS_MODE=on`: `Set-Cookie` содержит `Secure`.

E2-29. После успешного входа из `AD_USERS_GROUP` разность `sessions.expires_at` и `sessions.created_at` равна `SESSION_TTL_SECONDS` секунд.

E2-30. После входа пользователя AD строка `users` одна. `ad_object_guid` равен нижнему регистру `str(uuid.UUID(bytes_le=<16 сырых байт objectGUID>))`. `volume_path` равен `{VOLUMES_ROOT}/{ad_object_guid}`. Каталог существует, пуст, режим `0700`.

E2-31. В записи каталога `displayName` = `Алиса`: `users.display_name` = `Алиса`.

E2-32. В записи каталога атрибута `displayName` нет: `users.display_name` равен отправленному `username`.

E2-33. `GET /api/me` с cookie входа только из группы пользователей и без заголовка `X-Requested-With` возвращает HTTP 200. `is_user` = true, `is_admin` = false. `quota.limits` состоит из `max_apps`, `max_running_apps`, `cpu_millicores_per_app`, `memory_bytes_per_app`, `cpu_millicores_total`, `memory_bytes_total`, `disk_bytes`, `max_images`, `max_image_bytes`, каждое равно числу 0. `quota.used` состоит из `apps`, `running_apps`, `cpu_millicores`, `memory_bytes`, `disk_bytes`, `images`, `image_bytes`, каждое равно числу 0. Верхние ключи тела: `username`, `display_name`, `is_user`, `is_admin`, `quota`. У `quota` ключи `limits` и `used`.

E2-34. Вход только в `AD_ADMINS_GROUP`: `GET /api/me` возвращает `is_user` = false и `is_admin` = true.

E2-35. Вход в обе группы: `GET /api/me` возвращает `is_user` = true и `is_admin` = true.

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

E2-54. DN в `AD_USERS_GROUP` и значение `memberOf` совпадают по `casefold` и различаются регистром букв: HTTP 204, в `GET /api/me` поле `is_user` = true.

E2-55. В `memberOf` есть только DN вложенной группы, а DN `AD_USERS_GROUP` и DN `AD_ADMINS_GROUP` отсутствуют: HTTP 403 и сообщение о членстве.

E2-56. Второй вход AD с тем же objectGUID, именем `alice2` и `displayName` `Алиса 2`: строка `users` одна, `id` прежний, `created_at` прежний, `volume_path` прежний, `username` = `alice2`, `display_name` = `Алиса 2`, `last_login_at` позже первого входа, строк `sessions` две.

E2-57. Первый вход был только из группы пользователей под именем `alice`. Второй вход того же objectGUID идёт под именем `alice2` при том же членстве. `GET /api/me` со старой cookie возвращает `username` = `alice2`, `is_user` = true, `is_admin` = false.

E2-58. Повторный вход того же objectGUID, когда `memberOf` содержит только `AD_ADMINS_GROUP`: строка `users` одна. У неё `is_user` = false и `is_admin` = true. `GET /api/me` новой cookie возвращает `is_user` = false и `is_admin` = true.

E2-59. Успешный вход пишет одну строку `auth.login_succeeded`: `actor_id` = `users.id`, `object_type` = `session`, `object_id` = `sessions.id`. Ключи `details` ровно `username`, `is_user`, `is_admin`. Текст `details` не содержит пароль запроса и не содержит значение `AD_USER_FILTER`.

E2-60. После успешного входа с паролем `pw-success-7f3a` и после неуспешного входа с паролем `pw-fail-7f3a` текстовое представление строк `users`, `sessions` и `audit_events` не содержит эти пароли и не содержит `AD_BIND_PASSWORD`.

E2-61. Успешный вход на тестовом сервере LDAPS оставляет такой порядок: простой bind `AD_BIND_DN` с `AD_BIND_PASSWORD` на `AD_URL`; поиск в базе `AD_BASE_DN` с областью subtree и фильтром, где единственный `{username}` заменён экранированным именем; простой bind DN найденной записи с паролем запроса на `AD_URL`; затем чтение `memberOf` этой записи от имени `AD_BIND_DN`.

E2-62. `GET /api/admin/audit` возвращает HTTP 404.

E2-63. В `information_schema.tables` нет отношения `quota_profiles`.

E2-64. `backend/app/auth/directory.py` содержит `CERT_REQUIRED` и не содержит `CERT_NONE`. Тестовый сервер LDAPS с сертификатом, которого нет в хранилище доверия, даёт HTTP 503, `error.code` = `ad_unavailable`, `details.reason` = `ad_unavailable`. Bind пользователя на нём не выполнялся.

E2-65. Верный заголовок, `username` непустой, `password` равен `""`, порт `AD_URL` закрыт: HTTP 401, сообщение о неверном пароле, принятых соединений нет. Журнал: `details.reason` = `invalid_body`, `details.username` равен отправленному имени. Тело с пустым `username` и непустым `password` даёт тот же ответ и `details.username` = `""`.

E2-66. Пять неуспешных входов с `invalid_credentials` и тем же `username` за последние 300 секунд, затем шестой вход с верным паролем: HTTP 401, сообщение о неверном пароле, принятых соединений на порту `AD_URL` нет, `sessions` не пополнилась. Журнал шестой попытки: `details.reason` = `throttled`. Вход под другим `username` в тот же момент проходит.

E2-67. Пять строк `invalid_credentials` и десять строк `throttled` для одного `username`, самая поздняя строка `invalid_credentials` старше 300 секунд: вход с верным паролем проходит, HTTP 204. Строки `throttled` окно не продлили.

E2-68. Аварийное имя: пять неуспешных входов с `invalid_credentials` и шестой с верным паролем при `BREAK_GLASS_ENABLED=true` дают HTTP 401 и `details.reason` = `throttled`.

E2-69. После миграции в `pg_indexes` есть `audit_events_login_failed_idx` с условием `action = 'auth.login_failed'`.

## Образ результата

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
