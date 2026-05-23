#!/usr/bin/env sh

SCRIPT_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
  PYTHON_BIN="$SCRIPT_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  echo "Python 3 was not found."
  exit 1
fi

"$PYTHON_BIN" "$SCRIPT_DIR/tonverk_link.py"
STATUS=$?

if [ "$STATUS" -ne 0 ]; then
  echo
  echo "tonverk-link exited with status $STATUS"
fi

exit "$STATUS"

