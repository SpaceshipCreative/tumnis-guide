#!/bin/sh
# Folder backup (P0-28, REL-1): copy one project folder to a backup remote. P1-15 schedules
# it nightly for every Tumnis-made folder.
#
#   folders-backup.sh SRC REMOTE:PATH
#
# A removed file stays in the current copy. Before replacing a file, rclone moves
# its previous contents to a sibling history tree on the same remote. Use a B2
# key without deleteFiles and leave hard delete disabled.
set -eu

if [ "$#" -ne 2 ]; then
  echo "usage: $0 SRC REMOTE:PATH" >&2
  exit 2
fi

# Some object stores implement a move with a delete. A versioned bucket
# can instead retain overwritten data itself, without delete permission.
case ${TUMNIS_FOLDER_HISTORY-directory} in
  native) exec rclone copy --checksum --create-empty-src-dirs "$1" "$2" ;;
  directory) ;;
  *) echo "TUMNIS_FOLDER_HISTORY must be directory or native" >&2; exit 2 ;;
esac

# Give retries in the same second different paths. The source and destination
# names never supply the history suffix, even when a project contains hidden files.
dest=${2%/}
stamp=$(date -u +%Y%m%dT%H%M%SZ)
nonce=$(mktemp -d)
rmdir "$nonce"
history="$dest.history/$stamp-${nonce##*/}"
exec rclone copy --checksum --create-empty-src-dirs --backup-dir "$history" "$1" "$dest"
