# Спайк C. Loopback XFS с prjquota в WSL2

Дата проверки: 2026-12-01.
Дистрибутив: Ubuntu 26.04.1 LTS (Resolute Raccoon) в WSL2, имя машины `SNV`.
Вопрос: может ли WSL2 на этой машине держать loopback-файловую систему XFS с `prjquota`, чтобы сценарий S-07 из `docs/stages/09-acceptance.md` шёл локально.

## Вывод

`deferred`

Жёсткая проверка предела XFS для S-07 остаётся отложенной. Ключ Loom: `platform/constraint/xfs-acceptance-deferred`.

Образ loopback не создавался. Файловая система не монтировалась. Project quota не выставлялась. Запись сверх лимита не выполнялась, поэтому отказ такой записи не наблюдался. Итог прогона — `deferred`.

## Дистрибутивы

`wsl -l -v`:

| Имя | Состояние | Версия |
| --- | --- | --- |
| docker-desktop (по умолчанию) | Running | 2 |
| Ubuntu | Running | 2 |

Дальше команды шли в Ubuntu: `wsl -d Ubuntu`. Дистрибутив `docker-desktop` для монтирования не использовался.

## Ядро

`uname -a`:

```text
Linux SNV 6.6.87.2-microsoft-standard-WSL2 #1 SMP PREEMPT_DYNAMIC Thu Jun  5 18:30:46 UTC 2025 x86_64 GNU/Linux
```

В `/proc/config.gz` этого ядра: `CONFIG_XFS_FS=y`, `CONFIG_XFS_QUOTA=y`, `CONFIG_QUOTA=y`, `CONFIG_BLK_DEV_LOOP=y`. В `/proc/filesystems` есть `xfs`. Устройства loop на месте: `/dev/loop-control` и `/dev/loop0`, владелец `root:disk`, режим `0660`.

Ядро WSL2 на этой машине собрано с XFS и проектными квотами. Этого мало для S-07: нет утилит и нет права монтировать loopback.

## Утилиты и права

Пользователь сессии: `nikita`, uid 1000. Группы: `nikita`, `docker`. В `disk` его нет. Группы `sudo` (gid 27) и `admin` (gid 104) пустые.

`command -v mkfs.xfs` и `command -v xfs_quota` ничего не находят. Пакет `xfsprogs` не установлен (`dpkg -l`). Кандидат в архиве Ubuntu: `6.18.0-3` из `resolute/main`. Пакет во время спайка не ставился.

`sudo -n true` сразу завершился с кодом 1, пароль не спрашивал. Текст: `sudo: I'm sorry nikita. I'm afraid I can't do that`.

`sudo -n -l` тоже код 1: `sudo: Sorry, user nikita may not run sudo on SNV.`

Интерактивного запроса пароля не было. Условие попытки на 64 МБ — наличие `mkfs.xfs` и `sudo` без пароля — не выполнено, поэтому образ не создавался.

## Что это значит для S-07

S-07 требует `QUOTA_ENFORCEMENT=xfs`, project quota на каталоге `VOLUMES_ROOT/<ad_object_guid>` и отказ записи второго приложения сверх выставленного `disk_bytes`. План разработки (`docs/development-plan.md`, спайк C) считает локальный прогон успешным только в этом случае. Здесь квота на loopback не включалась, так что сценарий в режиме `xfs` локально не подтверждён.

Режим `QUOTA_ENFORCEMENT=stat` эта проверка не меняет.

Чтобы снять отложение, нужен повторный прогон, в котором на loopback не больше 64 МБ реально выставлена project quota и запись сверх неё не проходит. Для этого на машине должны появиться `xfsprogs` и право монтировать loopback без интерактивного пароля. После такого прогона точку монтирования и образ нужно снять. В этом прогоне снимать было нечего: путей `/tmp/dump-xfs-spike.img` и `/tmp/dump-xfs-spike-mnt` нет, `findmnt -t xfs` ничего не показал.
