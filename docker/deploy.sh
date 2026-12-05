#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Использование: bash docker/deploy.sh [параметры]

Обновить код из Git, собрать компактный Docker-образ, проверить его и запустить API через Compose.
Перед запуском создайте и настройте .env по образцу .env.example.

Параметры:
  --skip-pull             Не обновлять код из Git перед сборкой.
  --no-cache              Пересобрать образ без кэша слоёв.
  --skip-smoke            Пропустить проверку образа без сети.
  --wait-timeout SECONDS  Таймаут ожидания готовности API (по умолчанию 300).
  -h, --help              Показать справку.
EOF
}

die() {
    printf 'Ошибка: %s\n' "$*" >&2
    exit 1
}

no_cache=false
skip_pull=false
skip_smoke=false
wait_timeout=300

while [[ $# -gt 0 ]]; do
    case "$1" in
        --skip-pull)
            skip_pull=true
            shift
            ;;
        --no-cache)
            no_cache=true
            shift
            ;;
        --skip-smoke)
            skip_smoke=true
            shift
            ;;
        --wait-timeout)
            [[ $# -ge 2 && "$2" =~ ^[1-9][0-9]*$ ]] \
                || die "--wait-timeout требует целое число больше нуля."
            wait_timeout="$2"
            shift 2
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            die "Неизвестный аргумент: $1. Используйте --help."
            ;;
    esac
done

project_dir="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
# Git Bash must not rewrite container paths such as /app/venv/bin/python.
if [[ "${OSTYPE:-}" == msys* || "${OSTYPE:-}" == cygwin* ]]; then
    project_dir="$(cygpath -m "$project_dir")"
    export MSYS_NO_PATHCONV=1
fi
[[ -f "$project_dir/.env" ]] \
    || die "Создайте $project_dir/.env из .env.example и настройте ключи (README.md)."

if [[ "$skip_pull" == false ]]; then
    if [[ -d "$project_dir/.git" ]]; then
        command -v git >/dev/null 2>&1 || die "Установите Git или запустите деплой с --skip-pull."
        if [[ -n "$(git -C "$project_dir" status --porcelain --untracked-files=no)" ]]; then
            die "В репозитории есть незакоммиченные изменения. Закоммитьте или отложите их, либо запустите с --skip-pull."
        fi
        upstream="$(git -C "$project_dir" rev-parse --abbrev-ref --symbolic-full-name '@{upstream}' 2>/dev/null)" \
            || die "У ветки нет upstream. Настройте его или запустите с --skip-pull."
        printf 'Обновление кода из Git (%s)...\n' "$upstream"
        git -C "$project_dir" fetch --prune
        if ! git -C "$project_dir" merge --ff-only "$upstream"; then
            die "Не удалось выполнить fast-forward до $upstream. Текущая версия не изменена."
        fi
    else
        printf 'Каталог не является Git-репозиторием; обновление кода пропущено.\n'
    fi
fi
if [[ "$skip_smoke" == false && ! -f "$project_dir/tests/docker_smoke.py" ]]; then
    die "Не найден tests/docker_smoke.py. Скачайте полный проект или используйте --skip-smoke."
fi

command -v docker >/dev/null 2>&1 || die "Установите Docker и плагин Compose (README.md)."
docker_os="$(docker info --format '{{.OSType}}' 2>/dev/null)" \
    || die "Docker Engine недоступен. Запустите его и проверьте права доступа к Docker."
[[ "$docker_os" == linux ]] || die "Компактный образ требует Docker в режиме Linux-контейнеров."
docker compose version >/dev/null 2>&1 || die "Установите плагин Docker Compose."
up_help="$(docker compose up --help)"
[[ "$up_help" == *--wait-timeout* ]] || die "Обновите Docker Compose: нужен параметр --wait-timeout."

compose=(docker compose --project-directory "$project_dir" \
    --file "$project_dir/docker-compose.yml" --env-file "$project_dir/.env")
"${compose[@]}" config --quiet
image="$("${compose[@]}" config --images)"
[[ -n "$image" && "$image" != *$'\n'* ]] || die "Ожидался один образ сервиса web в docker-compose.yml."

build_flags=(--pull)
if [[ "$no_cache" == true ]]; then
    build_flags+=(--no-cache)
fi
printf 'Сборка компактного образа %s…\n' "$image"
if ! "${compose[@]}" build "${build_flags[@]}" web; then
    die "Сборка не удалась. Текущий контейнер не изменён."
fi

if [[ "$skip_smoke" == false ]]; then
    printf 'Проверка браузера, парсеров и API без доступа к сети…\n'
    if ! docker run --rm --init --network none --shm-size 256m \
        --mount "type=bind,src=$project_dir/tests/docker_smoke.py,dst=/tmp/docker_smoke.py,readonly" \
        --entrypoint /app/venv/bin/python "$image" /tmp/docker_smoke.py; then
        die "Проверка образа не пройдена. Текущий контейнер не изменён."
    fi
fi

# Bind mounts hide the directories owned by appuser in the image. Fix only
# their top-level ownership; never recursively change existing user data.
mkdir -p -- "$project_dir/data" "$project_dir/screenshots"
docker run --rm --network none --user 0:0 \
    --mount "type=bind,src=$project_dir/data,dst=/app/data" \
    --mount "type=bind,src=$project_dir/screenshots,dst=/app/screenshots" \
    --entrypoint /bin/sh "$image" \
    -c 'chown 10001:10001 /app/data /app/screenshots'

printf 'Запуск API; ожидание готовности до %s секунд…\n' "$wait_timeout"
if ! "${compose[@]}" up --detach --no-build --pull never --force-recreate \
    --wait --wait-timeout "$wait_timeout" web; then
    "${compose[@]}" ps --all web >&2 || true
    "${compose[@]}" logs --no-color --tail 100 web >&2 || true
    die "API не запустился или не прошёл /health. Проверьте логи выше; автоматического отката нет."
fi

"${compose[@]}" ps web
docker image ls "$image"
printf 'Деплой завершён: API прошёл проверку /health.\n'
