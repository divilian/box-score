#!/usr/bin/env bash
set -e
cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.."

exec direnv exec . bash -c '
  set -e
  if ( : < /dev/tcp/127.0.0.1/5000 ) 2>/dev/null; then
    echo "Box Score could not start because port 5000 is already in use." >&2
    exit 1
  fi

  umask 077
  export PATH="$PATH:$HOME/.local/bin"
  export BOXSCORE_POPULATION_QUEUE="${BOXSCORE_POPULATION_QUEUE:-${XDG_STATE_HOME:-$HOME/.local/state}/boxscore/population.sqlite3}"
  mkdir -p -- "$(dirname -- "$BOXSCORE_POPULATION_QUEUE")"

  web_pid=
  worker_pid=
  cleanup() {
    trap "" INT TERM
    if [[ -n "$web_pid" ]]; then
      kill -TERM "$web_pid" 2>/dev/null || true
    fi
    if [[ -n "$worker_pid" ]]; then
      kill -TERM -- "-$worker_pid" 2>/dev/null || kill -TERM "$worker_pid" 2>/dev/null || true
    fi
    wait
  }
  trap cleanup EXIT
  trap "exit 130" INT
  trap "exit 143" TERM

  python -m gunicorn \
    --bind 127.0.0.1:5000 \
    --access-logfile - \
    "app:create_app()" &
  web_pid=$!

  setsid python -m population &
  worker_pid=$!

  wait -n "$web_pid" "$worker_pid"
'
