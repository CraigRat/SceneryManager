#!/usr/bin/env bash
# Launch the X-Plane 12 Scenery Manager Tkinter desktop UI.
#
# Usage:
#   ./launch_ui.sh [path/to/scenery_packs.ini] [--backup]
#
# Any arguments passed to this script are forwarded directly to main.py.

set -euo pipefail

# Resolve the directory containing this script (following symlinks if invoked via one).
scriptPath="$(readlink -f "${BASH_SOURCE[0]}")"
scriptDir="$(dirname "${scriptPath}")"
mainScript="${scriptDir}/main.py"

# Locate Python 3 and verify the entrypoint script exists.
pythonBin="$(command -v python3 || true)"
if [[ -z "${pythonBin}" ]]; then
    echo "Error: python3 was not found in PATH." >&2
    exit 1
fi

if [[ ! -f "${mainScript}" ]]; then
    echo "Error: could not find main.py at ${mainScript}" >&2
    exit 1
fi

# Launch the Tkinter UI, forwarding any optional CLI arguments (e.g. custom INI path).
exec "${pythonBin}" "${mainScript}" "$@"
