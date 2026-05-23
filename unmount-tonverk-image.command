#!/bin/zsh

MOUNT_POINT="/Volumes/TONVERK"

if [ ! -d "$MOUNT_POINT" ]; then
  echo "TONVERK image is not mounted."
  exit 0
fi

DISK_ID="$(diskutil info "$MOUNT_POINT" 2>/dev/null | awk -F': +' '/Device Identifier/ {print $2; exit}')"

if [ -z "$DISK_ID" ]; then
  echo "Could not determine mounted disk for $MOUNT_POINT"
  echo "Press Enter to close this window."
  read
  exit 1
fi

hdiutil detach "/dev/$DISK_ID"
STATUS=$?

if [ "$STATUS" -ne 0 ]; then
  echo
  echo "Detach failed with status $STATUS"
  echo "Press Enter to close this window."
  read
fi

exit "$STATUS"
