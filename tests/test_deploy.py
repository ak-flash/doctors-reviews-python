import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml


PROJECT_DIR = Path(__file__).resolve().parents[1]
IMAGE = "doctors-reviews-web:latest"
FAKE_DOCKER = r'''#!/usr/bin/env bash
set -eu
printf '%s\t' "$@" >> "$MOCK_LOG"
printf '\n' >> "$MOCK_LOG"

fail_if() {
    if [[ "${MOCK_FAIL:-}" == "$1" ]]; then
        printf 'mock failure: %s\n' "$1" >&2
        exit 9
    fi
}

case "$1" in
    info)
        fail_if info
        printf '%s\n' "${MOCK_OS:-linux}"
        ;;
    compose)
        shift
        while [[ "$1" == --project-directory || "$1" == --file || "$1" == --env-file ]]; do
            shift 2
        done
        if [[ "$1" == up && "${2:-}" == --help ]]; then
            if [[ "${MOCK_OLD_COMPOSE:-false}" == true ]]; then
                printf '%s\n' '--detach'
            else
                printf '%s\n' '--wait-timeout'
            fi
            exit 0
        fi
        fail_if "$1"
        case "$1" in
            config)
                if [[ "$2" == --images ]]; then
                    printf '%s\n' 'doctors-reviews-web:latest'
                fi
                ;;
            logs)
                printf '%s\n' 'mock deployment logs'
                ;;
        esac
        ;;
    run)
        if [[ "$*" == *docker_smoke.py* ]]; then
            fail_if smoke
        else
            fail_if permissions
        fi
        ;;
esac
'''


@pytest.fixture(scope="module")
def bash():
    if os.name == "nt":
        git = shutil.which("git")
        candidate = Path(git).parent.parent / "bin" / "bash.exe" if git else None
        if candidate and candidate.is_file():
            return str(candidate)
        pytest.skip("Deployment script tests need Git Bash on Windows")
    executable = shutil.which("bash")
    if not executable:
        pytest.skip("Deployment script tests need Bash")
    return executable


@pytest.fixture
def deployment(tmp_path, bash):
    # Run from outside the project and include spaces to exercise path quoting.
    project = tmp_path / "project with spaces"
    (project / "docker").mkdir(parents=True)
    (project / "tests").mkdir()
    shutil.copyfile(PROJECT_DIR / "docker" / "deploy.sh", project / "docker" / "deploy.sh")
    shutil.copyfile(PROJECT_DIR / "docker-compose.yml", project / "docker-compose.yml")
    (project / ".env").write_text("AI_API_KEY=test-key\n", encoding="utf-8")
    (project / "tests" / "docker_smoke.py").write_text("# smoke fixture\n", encoding="utf-8")

    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    docker = bin_dir / "docker"
    docker.write_text(FAKE_DOCKER, encoding="utf-8", newline="\n")
    docker.chmod(0o755)
    log = tmp_path / "docker.log"

    def run(*args, **overrides):
        log.write_text("", encoding="utf-8")
        env = {
            **os.environ,
            "PATH": str(bin_dir) + os.pathsep + os.environ.get("PATH", ""),
            "MOCK_LOG": log.as_posix(),
            "MOCK_FAIL": "",
            "MOCK_OS": "linux",
            "MOCK_OLD_COMPOSE": "false",
            **overrides,
        }
        result = subprocess.run(
            [bash, str(project / "docker" / "deploy.sh"), *args],
            cwd=tmp_path,
            env=env,
            capture_output=True,
            encoding="utf-8",
            timeout=20,
        )
        calls = [line.split("\t")[:-1] for line in log.read_text(encoding="utf-8").splitlines()]
        return result, calls

    return project, run


def compose_commands(calls):
    commands = []
    for call in calls:
        if call[0] != "compose":
            continue
        args = call[1:]
        while args[0] in {"--project-directory", "--file", "--env-file"}:
            args = args[2:]
        commands.append(args)
    return commands


def test_compose_uses_compact_runtime():
    config = yaml.safe_load((PROJECT_DIR / "docker-compose.yml").read_text(encoding="utf-8"))
    web = config["services"]["web"]
    assert web["image"] == IMAGE
    assert web["build"]["target"] == "runtime"
    assert web["healthcheck"]["start_period"] == "180s"
    assert web["ports"] == ["${PORT:-9000}:${PORT:-9000}"]
    assert "PORT=${PORT:-9000}" in web["environment"]


def test_deploy_checks_image_before_recreating_container(deployment):
    project, run = deployment
    (project / "data").mkdir()
    saved_data = project / "data" / "keep.txt"
    saved_data.write_text("existing data", encoding="utf-8")
    result, calls = run()
    assert result.returncode == 0, result.stderr
    commands = compose_commands(calls)
    assert commands == [
        ["version"],
        ["up", "--help"],
        ["config", "--quiet"],
        ["config", "--images"],
        ["build", "--pull", "web"],
        ["up", "--detach", "--no-build", "--pull", "never", "--force-recreate",
         "--wait", "--wait-timeout", "300", "web"],
        ["ps", "web"],
    ]
    runs = [call for call in calls if call[0] == "run"]
    assert len(runs) == 2
    smoke, permissions = runs
    assert smoke[:7] == ["run", "--rm", "--init", "--network", "none", "--shm-size", "256m"]
    assert smoke[-2:] == [IMAGE, "/tmp/docker_smoke.py"]
    assert "readonly" in smoke[smoke.index("--mount") + 1]
    assert "project with spaces/tests/docker_smoke.py" in smoke[smoke.index("--mount") + 1]
    assert "--env-file" not in smoke
    assert permissions[-2:] == ["-c", "chown 10001:10001 /app/data /app/screenshots"]
    build_index = next(i for i, call in enumerate(calls) if "build" in call)
    up_index = next(i for i, call in enumerate(calls) if "--force-recreate" in call)
    assert build_index < calls.index(smoke) < calls.index(permissions) < up_index
    assert calls[-1] == ["image", "ls", IMAGE]
    assert (project / "data").is_dir() and (project / "screenshots").is_dir()
    assert saved_data.read_text(encoding="utf-8") == "existing data"
    assert (project / ".env").read_text(encoding="utf-8") == "AI_API_KEY=test-key\n"


def test_deploy_options(deployment):
    project, run = deployment
    (project / "tests" / "docker_smoke.py").unlink()
    result, calls = run("--no-cache", "--skip-smoke", "--wait-timeout", "600")
    assert result.returncode == 0, result.stderr
    commands = compose_commands(calls)
    assert ["build", "--pull", "--no-cache", "web"] in commands
    up = next(command for command in commands if "--force-recreate" in command)
    assert up[up.index("--wait-timeout") + 1] == "600"
    assert len([call for call in calls if call[0] == "run"]) == 1


@pytest.mark.parametrize("args", [
    ("--unknown",),
    ("--wait-timeout",),
    ("--wait-timeout", "0"),
    ("--wait-timeout", "-1"),
    ("--wait-timeout", "abc"),
])
def test_invalid_options_do_not_contact_docker(deployment, args):
    _, run = deployment
    result, calls = run(*args)
    assert result.returncode != 0
    assert "--wait-timeout" in result.stderr or "--help" in result.stderr
    assert not calls


def test_non_git_directory_skips_pull(deployment):
    _, run = deployment
    result, calls = run()
    assert result.returncode == 0
    assert "не является Git-репозиторием" in result.stdout
    assert calls


@pytest.mark.parametrize("missing", [".env", "tests/docker_smoke.py"])
def test_missing_files_do_not_contact_docker(deployment, missing):
    project, run = deployment
    (project / missing).unlink()
    result, calls = run()
    assert result.returncode != 0
    assert missing in result.stderr
    assert not calls


@pytest.mark.parametrize("environment", [
    {"MOCK_FAIL": "info"},
    {"MOCK_OS": "windows"},
    {"MOCK_FAIL": "version"},
    {"MOCK_OLD_COMPOSE": "true"},
    {"MOCK_FAIL": "config"},
    {"MOCK_FAIL": "build"},
    {"MOCK_FAIL": "smoke"},
    {"MOCK_FAIL": "permissions"},
])
def test_failure_before_start_does_not_replace_container(deployment, environment):
    _, run = deployment
    result, calls = run(**environment)
    assert result.returncode != 0
    assert not any("--force-recreate" in call for call in calls)
    assert not any(call[0] in {"image", "prune"} or "down" in call for call in calls)


def test_start_failure_reports_status_and_logs_without_cleanup(deployment):
    _, run = deployment
    result, calls = run(MOCK_FAIL="up")
    assert result.returncode != 0
    assert "mock deployment logs" in result.stderr
    commands = compose_commands(calls)
    assert commands[-2:] == [["ps", "--all", "web"], ["logs", "--no-color", "--tail", "100", "web"]]
    assert not any("down" in call or "prune" in call for call in calls)


def test_help_works_without_env_or_docker(deployment):
    project, run = deployment
    (project / ".env").unlink()
    result, calls = run("--help")
    assert result.returncode == 0
    assert "--no-cache" in result.stdout and "--wait-timeout" in result.stdout
    assert not calls
