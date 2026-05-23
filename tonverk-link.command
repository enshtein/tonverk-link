#!/bin/zsh

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

if [ -x "$SCRIPT_DIR/.venv/bin/python" ]; then
  PYTHON_BIN="$SCRIPT_DIR/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON_BIN="$(command -v python3)"
else
  osascript -e 'display alert "tonverk-link" message "Python 3 was not found." as critical'
  exit 1
fi

"$PYTHON_BIN" "$SCRIPT_DIR/tonverk_link.py"
STATUS=$?

if [ "$STATUS" -ne 0 ]; then
  echo
  echo "tonverk-link exited with status $STATUS"
  echo "Press Enter to close this window."
  read
fi

exit "$STATUS"
