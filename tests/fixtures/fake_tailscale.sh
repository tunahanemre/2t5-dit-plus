#!/bin/sh
# A stand-in for the `tailscale` CLI, for tests/test_macs.py only. Logs every argument list it is given, prints the JSON in $FAKE_TS_JSON.
echo "$@" >> "$FAKE_TS_LOG"
if [ "$1" = "status" ] && [ "$2" = "--json" ]; then cat "$FAKE_TS_JSON"; exit 0; fi
echo "refused: $@" >&2
exit 2
