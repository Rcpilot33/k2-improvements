#!/bin/sh
# Open the current checkout without changing the caller's directory.
cd /mnt/UDISK/root/k2-improvements || exit 1
exec /bin/sh ./menu.sh "$@"
