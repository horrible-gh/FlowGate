#!/bin/sh
exec "$FLOWGATE_ASKPASS_PYTHON" "${0%/*}/askpass.py" "$@"
