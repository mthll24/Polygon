# Спайк. Адрес registry на Docker Desktop

Проверено на этой машине 1 декабря 2026. Docker был доступен. Демон стянул образ из временного registry.

## Итог

Skopeo и `images.pull` на Docker Desktop ходят по разным адресам.

| Кто | Адрес |
|---|---|
| skopeo в контейнере на сети, где DNS-имя сервиса — `registry` | `registry:5000` |
| ссылка, которую воркер передаёт в Docker SDK `images.pull` | `127.0.0.1:5000` |

`REGISTRY_URL` для skopeo остаётся `registry:5000`. Хост ссылки pull — `127.0.0.1:5000`.

Спецификация этапа 1 задаёт один `REGISTRY_URL=registry:5000` и строку hosts `127.0.0.1 registry` (`docs/stages/01-foundation.md`, тот же абзац в итоге ревью `docs/platform-implementation-plan.md`). На этом Docker Desktop демон именем `registry` образ не тянет. Строка hosts положение не меняет: dialer Docker Desktop её не читает.

Демон стянул образ. Skopeo записал `registry:5000/dump/skopeo:imported`, затем `docker pull 127.0.0.1:5000/dump/skopeo:imported` завершился строкой `Downloaded newer image`. Digest `sha256:01cfb6cc66d037d4c2cebefba328a1ec1533a3a3d91886caf8a69d00a95a05f4` совпал с `skopeo inspect`. До этого, после удаления локального тега, демон так же стянул `127.0.0.1:5000/dump/spike:imported`, digest `sha256:d1a8d0a4eeb63aff09f5f34d4d80505e0ba81905f36158cc3970d8e07179e59e`.

`host.docker.internal:5000` в этом прогоне образ не стянул. Демон дошёл до HTTP-ответа и отверг его: `http: server gave HTTP response to HTTPS client`. Хост в `insecure-registries` не добавлялся. Файл `%USERPROFILE%\.docker\daemon.json` не менялся.

Это отклонение dev-среды Docker Desktop. Оркестратор записывает его фактом `platform/constraint/dev-registry-url`.

Текст факта: на Docker Desktop для Windows один `REGISTRY_URL` не обслуживает skopeo и `images.pull`. Skopeo в контейнере воркера использует `registry:5000`. Ссылка `images.pull` — `127.0.0.1:5000` (pull выполнен, digest `sha256:01cfb6cc66d037d4c2cebefba328a1ec1533a3a3d91886caf8a69d00a95a05f4`). Имя `registry` демон не резолвит, строка `127.0.0.1 registry` в hosts ВМ на dialer не действует. `host.docker.internal:5000` требует `insecure-registries` и в этом прогоне образ не стянул.

## Среда

- Клиент Docker 29.9.3, `windows/amd64`, контекст `desktop-linux`.
- Сервер Docker Desktop 4.99.0 (245822), engine 29.9.3, `linux/amd64`.
- `wsl -l -v`: `docker-desktop` Running 2 (дистрибутив по умолчанию), `Ubuntu` Running 2.
- `wsl -e docker version` в `docker-desktop` не выполняется: дистрибутив просит вызывать CLI из Windows или из другого дистрибутива WSL.
- `wsl -d Ubuntu -e docker version` отвечает тем же engine 29.9.3.
- `docker info`: небезопасные сети registry — `127.0.0.0/8` и `::1/128`. В `daemon.json` есть только сборщик и `"experimental": false`.
- В hosts Windows строки `registry` нет.

## Прогон

Временная сеть `dump-spike-net`, контейнер `dump-spike-registry` из `registry:2`, псевдоним DNS `registry`, публикация `127.0.0.1:5000:5000`. Привязка порта та же, что у сервиса `registry` в этапе 1. Имя `registry` на пользовательской сети — тот же механизм, что DNS compose. Файла `docker-compose.yml` в репозитории нет, compose не запускался. Образ воркера платформы ещё не собран: skopeo 1.25.1 запускался из `quay.io/skopeo/stable` на сети `dump-spike-net`.

В ВМ `docker-desktop` порт 5000 слушает `127.0.0.1` (`/proc/net/tcp`, адрес `0100007F:1388`).

Команда публикации совпадает с формой этапа 4: `copy --dest-tls-verify=false docker-archive:/img.tar docker://registry:5000/dump/skopeo:imported`. Архив получен `docker save` из образа, уже лежавшего в этом registry. Дальше `inspect --tls-verify=false --format {{.Digest}}`.

## Что ответил каждый адрес

| Адрес | Откуда | Результат |
|---|---|---|
| `registry:5000` | skopeo в контейнере на `dump-spike-net` | copy, код 0; inspect `sha256:01cfb6cc66d037d4c2cebefba328a1ec1533a3a3d91886caf8a69d00a95a05f4` |
| `127.0.0.1:5000` | тот же контейнер skopeo | `dial tcp 127.0.0.1:5000: connect: connection refused` |
| `127.0.0.1:5000` | `docker pull` демона | `Downloaded newer image` для `dump/skopeo:imported`, тот же digest |
| `host.docker.internal:5000` | контейнер на `dump-spike-net`, `GET /v2/` | HTTP 200, тело `{}` |
| `host.docker.internal:5000` | `docker pull` демона | `Head "https://host.docker.internal:5000/v2/dump/spike/manifests/imported": http: server gave HTTP response to HTTPS client` |
| `registry:5000` | `docker pull` демона | `lookup registry: no such host` |
| `registry:5000` после строки `127.0.0.1 registry` в `/etc/hosts` ВМ `docker-desktop` | `docker pull` демона | снова `lookup registry: no such host`. `getent hosts registry` внутри ВМ возвращал `127.0.0.1`. Строка после прогона удалена |

`wget` из дистрибутива `docker-desktop` открыл `http://127.0.0.1:5000/v2/` (HTTP 200). Тот же `wget` резолвил `host.docker.internal` в `192.168.1.121` и получил connection refused: порт опубликован на loopback, LAN-адрес хоста его не слушает. С Windows `http://127.0.0.1:5000/v2/` открылся, `http://host.docker.internal:5000/v2/` — нет. `docker pull host.docker.internal:5000/...` при этом получил HTTP-ответ registry: резолвер демона другой, чем `getent` в оболочке ВМ. Контейнер с `--network host` резолвил `host.docker.internal` в `192.168.65.254` через DNS `192.168.65.7`.

## Как устроены два пути

Skopeo открывает TCP из сетевого пространства контейнера. Имя `registry` разрешает DNS сети, в которой стоят воркер и registry. `127.0.0.1` в этом пространстве — сам контейнер, опубликованный порт демона оттуда закрыт.

`images.pull` выполняет демон, и строку ссылки резолвит демон. Имя `registry` для него отсутствует. Hosts Windows демон не читает: процесс демона в ВМ. Строка в `/etc/hosts` ВМ видна `getent` и не видна dialer-у Docker Desktop.

`127.0.0.1:5000` демон открывает, потому что прокси публикации слушает loopback внутри ВМ. Сеть `127.0.0.0/8` уже числится небезопасным registry, отдельная правка `daemon.json` для HTTP не понадобилась. Pull по этому адресу выполнен.

`host.docker.internal` для демона лежит вне loopback, поэтому клиент registry идёт по HTTPS на HTTP-сервер. Чтобы pull прошёл, хост нужно внести в `insecure-registries` и перезапустить демон. Спайк этого не делал: перезапуск задел бы уже запущенные контейнеры. Образ по `host.docker.internal` не стянут.

## Уборка

Контейнер `dump-spike-registry` и сеть `dump-spike-net` удалены. Удалены образы `registry:2`, `quay.io/skopeo/stable` и теги `127.0.0.1:5000/dump/spike:imported`, `127.0.0.1:5000/dump/skopeo:imported`. Временный tar удалён. В `/etc/hosts` ВМ строки `dump-spike` нет. `daemon.json` не менялся. Спецификация, контракт и код платформы не менялись.
