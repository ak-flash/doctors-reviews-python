import json
import os
import runpy
import shutil
import subprocess
from pathlib import Path
from unittest.mock import Mock

import pytest
import yaml

from app.config import get_port


PROJECT_DIR = Path(__file__).resolve().parents[1]


@pytest.mark.parametrize("value, expected", [
    (None, 9000),
    ("", 9000),
    ("9000", 9000),
    ("9100", 9100),
    ("1", 1),
    ("65535", 65535),
])
def test_port_defaults_and_valid_values(monkeypatch, value, expected):
    if value is None:
        monkeypatch.delenv("PORT", raising=False)
    else:
        monkeypatch.setenv("PORT", value)
    assert get_port() == expected


@pytest.mark.parametrize("value", ["0", "-1", "65536", "invalid", "9000.5"])
def test_invalid_port_is_rejected(monkeypatch, value):
    monkeypatch.setenv("PORT", value)
    with pytest.raises(ValueError, match="PORT must be an integer between 1 and 65535"):
        get_port()


def test_main_starts_uvicorn_with_configured_port(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.syspath_prepend(str(PROJECT_DIR))
    monkeypatch.setenv("PORT", "9100")
    monkeypatch.setenv("AI_API_KEY", "server-port-test")
    monkeypatch.setattr("dotenv.load_dotenv", lambda: None)
    run_server = Mock()
    monkeypatch.setattr("uvicorn.run", run_server)

    runpy.run_module("main", run_name="__main__")

    run_server.assert_called_once_with("main:app", host="0.0.0.0", reload=False, port=9100)


@pytest.mark.parametrize("source", ["Dockerfile", "docker-compose.yml"])
@pytest.mark.parametrize("value, expected", [(None, 9000), ("", 9000), ("9100", 9100)])
def test_healthcheck_uses_configured_port(monkeypatch, source, value, expected):
    if value is None:
        monkeypatch.delenv("PORT", raising=False)
    else:
        monkeypatch.setenv("PORT", value)
    if source == "Dockerfile":
        text = (PROJECT_DIR / source).read_text(encoding="utf-8")
        healthcheck = text.split("HEALTHCHECK", 1)[1]
        line = next(line.strip() for line in healthcheck.splitlines() if line.strip().startswith("CMD "))
        command = json.loads(line.removeprefix("CMD "))
    else:
        config = yaml.safe_load((PROJECT_DIR / source).read_text(encoding="utf-8"))
        command = config["services"]["web"]["healthcheck"]["test"]

    urlopen = Mock()
    monkeypatch.setattr("urllib.request.urlopen", urlopen)
    assert command[-2] == "-c"
    exec(command[-1], {})
    urlopen.assert_called_once_with(f"http://127.0.0.1:{expected}/health", timeout=3)


@pytest.fixture(scope="module")
def compose_cli():
    docker = shutil.which("docker")
    if not docker:
        pytest.skip("Compose configuration tests need the Docker CLI, not a running daemon")
    version = subprocess.run([docker, "compose", "version"], capture_output=True, timeout=20)
    if version.returncode != 0:
        pytest.skip("Compose configuration tests need the Docker Compose plugin")
    return docker


@pytest.mark.parametrize("file_port, environment_port, expected", [
    (None, None, 9000),
    ("", None, 9000),
    ("9100", None, 9100),
    ("9100", "9200", 9200),
    ("65535", None, 65535),
])
def test_compose_keeps_published_and_application_ports_in_sync(
    compose_cli, tmp_path, file_port, environment_port, expected,
):
    # Use only fixture settings, never the project's real .env or credentials.
    compose_file = tmp_path / "docker-compose.yml"
    shutil.copyfile(PROJECT_DIR / "docker-compose.yml", compose_file)
    settings = "AI_API_KEY=compose-port-test\n"
    if file_port is not None:
        settings += f"PORT={file_port}\n"
    env_file = tmp_path / ".env"
    env_file.write_text(settings, encoding="utf-8")
    environment = os.environ.copy()
    if environment_port is None:
        environment.pop("PORT", None)
    else:
        environment["PORT"] = environment_port

    result = subprocess.run(
        [compose_cli, "compose", "--project-directory", str(tmp_path),
         "--file", str(compose_file), "--env-file", str(env_file), "config", "--format", "json"],
        env=environment,
        capture_output=True,
        encoding="utf-8",
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    web = json.loads(result.stdout)["services"]["web"]
    assert web["ports"][0]["published"] == str(expected)
    assert web["ports"][0]["target"] == expected
    assert web["environment"]["PORT"] == str(expected)
