#!/usr/bin/env bash
#
# Build the help site into manual/dist. The setup scripts and the service unit run this file; it
# needs nothing outside manual/.
#
# The dependencies are installed only when they are missing or older than package-lock.json, so a
# restart of the service needs no network. A failed build leaves the previous dist in place.
#
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

if ! command -v npm >/dev/null 2>&1; then
    export NVM_DIR="${NVM_DIR:-$HOME/.nvm}"
    # shellcheck source=/dev/null
    [ -s "$NVM_DIR/nvm.sh" ] && . "$NVM_DIR/nvm.sh"
fi

INSTALLED=node_modules/.package-lock.json
if [ ! -e "$INSTALLED" ] || [ package-lock.json -nt "$INSTALLED" ]; then
    npm ci --include=dev
fi
npm run build
