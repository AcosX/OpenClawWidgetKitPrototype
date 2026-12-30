#!/bin/sh
set -eu
umask 077

target_dir="${HOME}/Library/LaunchAgents"
app_path="${OPENCLAW_APP_PATH:-/Applications/OpenClawWidgetKitPrototype.app}"
exec python3 -I -B "$(dirname "$0")/refresh_launch_agent.py" install "$target_dir" "$app_path"
