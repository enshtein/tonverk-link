#!/bin/zsh

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR" || exit 1

IMAGE_PATH="$SCRIPT_DIR/tonverk-sd-backup.img"
SHADOW_PATH="$SCRIPT_DIR/tonverk-sd-backup.shadow"

if [ ! -f "$IMAGE_PATH" ]; then
  osascript -e 'display alert "tonverk-link" message "tonverk-sd-backup.img was not found in the project folder." as critical'
  exit 1
fi

if hdiutil info | grep -q "$IMAGE_PATH"; then
  echo "The Tonverk image is already mounted."
  exit 0
fi

hdiutil attach -shadow "$SHADOW_PATH" -imagekey diskimage-class=CRawDiskImage "$IMAGE_PATH"
STATUS=$?

if [ "$STATUS" -ne 0 ]; then
  echo
  echo "Mount failed with status $STATUS"
  echo "Press Enter to close this window."
  read
fi

exit "$STATUS"
