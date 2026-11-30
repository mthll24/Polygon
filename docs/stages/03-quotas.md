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
