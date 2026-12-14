"""Фразы падения без базы и демона."""

from types import SimpleNamespace

from app.runtime.failure_text import crash_message, launch_message
from app.runtime.supervisor import exit_info


def test_registry_refusal_hides_the_docker_api_url() -> None:
    raw = (
        "500 Server Error for http+docker://localhost/v1.56/images/create?fromImage=x: "
        'Internal Server Error ("dial tcp 127.0.0.1:15000: connect: connection refused")'
    )
    phrase = launch_message(raw)
    assert phrase == "Не удалось скачать образ: реестр 127.0.0.1:15000 не принимает соединения."
    assert "http+docker" not in phrase


def test_plain_launch_error_keeps_one_cause_line() -> None:
    phrase = launch_message("daemon down")
    assert phrase == "Не удалось запустить контейнер. daemon down"


def test_exit_info_keeps_daemon_error_and_exit_code() -> None:
    missing = exit_info(
        SimpleNamespace(
            attrs={
                "State": {
                    "ExitCode": 127,
                    "Error": "executable file not found in $PATH",
                    "OOMKilled": False,
                }
            }
        )
    )
    assert missing[0] == 127 and missing[1] == "exit"
    assert missing[2] == "Не удалось запустить контейнер. executable file not found in $PATH"
    silent = exit_info(SimpleNamespace(attrs={"State": {"ExitCode": 1, "Error": "", "OOMKilled": False}}))
    assert silent[2] == "Процесс завершился с кодом 1."
    assert crash_message("missing", "", None) == "Контейнер не найден."
