#!/bin/zsh
# Start the app on http://127.0.0.1:4410 (local only).
#   run.sh [--open] [--data FOLDER]
#   run.sh --check        only the start-up check: the machine, ffmpeg, the helper (one line each; exit 2 if any fails)
# The data folder (library, projects, caches) is FOLDER, else $OSAD_DATA, else the one recorded in the pointer file (written by the first-run screen).
# Python is $OSAD_PYTHON, else <repo>/.venv/bin/python, else python3; ffmpeg is $OSAD_FFMPEG, else the one on PATH.
set -e
APP="${0:A:h}"
PORT="${OSAD_PORT:-4410}"
OPEN=0
CHECK=0
while (( $# )); do
  case "$1" in
    --open) OPEN=1 ;;
    --check) CHECK=1 ;;
    --data) [[ -n "$2" && "$2" != -* ]] || { echo "run.sh: --data needs a folder" >&2; exit 2; }; d=${~2}; export OSAD_DATA="${d:A}"; shift ;;
    *) echo "run.sh: unknown option $1 (use --open, --data FOLDER, --check)" >&2; exit 2 ;;
  esac
  shift
done
source "$APP/common.zsh"
osad_python
cd "$APP"
if (( CHECK )); then
  osad_build_helper
  "$PY" -m osad.preflight || exit 2
  exit 0
fi
# Keep stdout (build progress) on the terminal via fd 3. Capture stderr and the
# helper's exit in a subshell so the server can show the same failure on the page.
unset OSAD_START_ERROR
if ! problems=$({ osad_build_helper && "$PY" -m osad.preflight --quiet; } 2>&1 >&3); then
  if (( ${#problems} > 4000 )); then
    export OSAD_START_ERROR="${problems[1,4000]}… See Terminal for the full error."
  else
    export OSAD_START_ERROR="${problems:-Start-up check failed. Run app/run.sh --check in Terminal.}"
  fi
fi 3>&1
[[ -z "$problems" ]] || print -r -- "$problems" >&2
if nc -z 127.0.0.1 "$PORT" 2>/dev/null; then
  echo "Something is already running at http://127.0.0.1:$PORT, perhaps this app in another window. Stop it, or use another port: OSAD_PORT=$((PORT + 1)) app/run.sh" >&2
  exit 2
fi
NAME="$(sed -n 's/^APP_NAME = "\(.*\)".*/\1/p' osad/config.py 2>/dev/null || true)"
echo "${NAME:-Editor}: http://127.0.0.1:$PORT   (Control-C stops it)"
# Open the page once the server answers (exec keeps this shell's process id, so $$ is the server's).
(( OPEN )) && (repeat 120; do sleep .25; kill -0 $$ 2>/dev/null || exit; nc -z 127.0.0.1 "$PORT" 2>/dev/null && { open "http://127.0.0.1:$PORT"; exit; }; done) &
exec "$PY" -m uvicorn osad.server:app --host 127.0.0.1 --port "$PORT" --log-level warning
