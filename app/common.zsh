# Sourced by run.sh, render and check, each with APP set to this folder. Not run on its own.

# osad_newer_python: prints the path of an installed Python 3.11 or later, if there is one.
osad_newer_python() {
  local p
  for p in $(whence -p python3 python3.{19..11}) /opt/homebrew/bin/python3 /usr/local/bin/python3; do
    [[ -x "$p" ]] && "$p" -c 'import sys; sys.exit(sys.version_info < (3, 11))' &>/dev/null && { print -r -- "$p"; return 0; }
  done
  return 0
}

# osad_python: sets PY to the Python to use: $OSAD_PYTHON, else <repo>/.venv/bin/python, else python3 on PATH.
# Call it before changing folder (a relative OSAD_PYTHON is made absolute here).
# Exits 2, with the one command that fixes it, when that Python is too old or lacks Starlette, uvicorn or Pillow.
osad_python() {
  local repo="${APP:h}" fix ver
  local venv="python3 -m venv ${(q)repo}/.venv && ${(q)repo}/.venv/bin/python -m pip install -e ${(q)repo}"
  local old="Install Python 3.11 or later (brew install python), then run this again."
  local newer="$(osad_newer_python)"   # one that is installed, though not first on PATH
  if [[ -n "$newer" ]]; then
    old="A newer Python is installed. Make this project's own environment with it:"
    venv="${venv/#python3/${(q)newer}}"
  fi
  if [[ -n "$OSAD_PYTHON" ]]; then
    PY="$OSAD_PYTHON"
    # a relative path is relative to where the command was typed; the launchers change folder later
    [[ "$PY" == */* && "$PY" != /* ]] && PY="$PWD/$PY"
    fix="${(q)PY} -m pip install -e ${(q)repo}"
    old="Point OSAD_PYTHON at a Python 3.11 or later, or unset it and make this project's own environment:"
    if ! whence -p "$PY" >/dev/null; then
      echo "OSAD_PYTHON is set to $OSAD_PYTHON, which is not a program. Unset it, or point it at a Python 3.11 or later." >&2
      exit 2
    fi
  elif [[ -x "$repo/.venv/bin/python" ]]; then
    PY="$repo/.venv/bin/python"
    fix="${(q)PY} -m pip install -e ${(q)repo}"
    venv="${venv/ -m venv / -m venv --clear }"   # an environment made by an old Python keeps it unless it is made afresh
  elif PY="$(whence -p python3)"; then
    fix="$venv"
  else
    echo "No Python found. Install Python 3.11 or later (brew install python), then run:" >&2
    echo "  $venv" >&2
    exit 2
  fi
  if ! ver="$("$PY" -c 'import sys; print("%d.%d" % sys.version_info[:2]); sys.exit(sys.version_info < (3, 11))' 2>/dev/null)"; then
    echo "$PY is Python ${ver:-(could not be run)}; 3.11 or later is needed." >&2
    echo "$old" >&2
    if [[ -n "$OSAD_PYTHON" || -n "$newer" ]]; then echo "  $venv" >&2; fi
    exit 2
  fi
  if ! "$PY" -c 'import starlette, uvicorn, PIL' 2>/dev/null; then
    echo "$PY cannot import Starlette, uvicorn and Pillow, which the app needs. Install them with:" >&2
    echo "  $fix" >&2
    exit 2
  fi
}

# osad_build_helper: builds bin/osadav (the AVFoundation helper) when it is missing or older than its source.
# Exits 2 when there is no compiler or the build fails; the compiler's own messages are shown.
osad_build_helper() {
  [[ -x "$APP/bin/osadav" && ! "$APP/swift/osadav.swift" -nt "$APP/bin/osadav" ]] && return 0
  if ! whence -p swiftc >/dev/null; then
    echo "swiftc was not found. Install the Xcode command line tools: xcode-select --install" >&2
    exit 2
  fi
  local sdk
  sdk="$(xcrun --sdk macosx --show-sdk-version 2>/dev/null)" || sdk=""
  if [[ -z "$sdk" ]]; then   # without the tools, swiftc is only a stand-in that offers to install them
    echo "The Xcode command line tools are not ready. Install them, then run this again: xcode-select --install" >&2
    exit 2
  fi
  if [[ "${sdk%%.*}" != <26-> ]]; then
    echo "Building the helper needs the macOS 26 SDK or newer. Update Xcode or Command Line Tools, then select the updated tools in Xcode Settings → Locations." >&2
    exit 2
  fi
  echo "Building osadav (AVFoundation helper)..."
  mkdir -p "$APP/bin"
  if ! xcrun --sdk macosx swiftc -target arm64-apple-macosx26.0 -O -swift-version 5 -o "$APP/bin/osadav" "$APP/swift/osadav.swift"; then
    echo "Building the helper failed; the compiler's messages are above." >&2
    echo "If they say the tools are missing, install the Xcode command line tools: xcode-select --install" >&2
    exit 2
  fi
}
