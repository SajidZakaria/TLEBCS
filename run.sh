#!/bin/bash
cd "$(dirname "$0")" || exit 1
if [ -f environment ]; then
    . ./environment || exit 1
fi
export FONTCONFIG_FILE="$PWD/extra/fonts.conf"
while true; do
    poetry run python -m tle "$@"
    status=$?
    (( status == 42 )) || exit "$status"
    # A command restart runs the same build without repeating a command sync.
    set --
done
