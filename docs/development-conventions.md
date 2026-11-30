# Соглашения разработки DUMP

Дата: 2026-12-01. Источник порядка работ — `docs/development-plan.md`. Имена продукта — `docs/00-locked-contract.md` и `docs/platform-implementation-plan.md`.

## Цепочка миграций Alembic

`down_revision` фиксирован. Идентификатор ревизии равен имени файла без `.py`. Новую ревизию между ними не вставлять.

| Файл | revision | down_revision | Этап |
| --- | --- | --- | --- |
| `0001_empty.py` | `0001_empty` | `None` | 1 |
| `0002_access.py` | `0002_access` | `0001_empty` | 2 |
| `0003_quotas.py` | `0003_quotas` | `0002_access` | 3 |
| `0004_images.py` | `0004_images` | `0003_quotas` | 4 |
| `0005_apps.py` | `0005_apps` | `0004_images` | 5 |
| `0006_nginx_reload.py` | `0006_nginx_reload` | `0005_apps` | 6 |

Каталог: `backend/migrations/versions/`.

## Имена тестов

Имя теста содержит идентификатор критерия в нижнем регистре: `test_e1_01_env_example_has_contract_names`, `test_s12_quota_shrink_rejected`.

Критерии этапов 1–8 — `E*-NN` из `docs/stages/`. Сквозные — `S-NN` из этапа 9. Фикстуры этапа лежат в `backend/tests/support/` и подключаются через `pytest_plugins`.

## Линтеры

- Python: Ruff, правило `PLC0415` (импорт только в начале модуля). Конфигурация в `backend/pyproject.toml`.
- TypeScript: `strict: true` в `frontend/tsconfig.json`. `switch` по объединениям и перечислениям заканчивается проверкой `never`.

## Общие файлы

Их правит оркестратор, не параллельные дорожки: `backend/pyproject.toml`, `backend/app/main.py`, `backend/tests/conftest.py`, `docker-compose.yml`, `.env.example`, `nginx/nginx.conf`, `backend/app/worker.py`, `frontend/src/router.tsx`.
