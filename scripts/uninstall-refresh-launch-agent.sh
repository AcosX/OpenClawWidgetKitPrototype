#!/bin/sh
set -eu
umask 077

target_dir="${HOME}/Library/LaunchAgents"
exec python3 -I -B "$(dirname "$0")/refresh_launch_agent.py" uninstall "$target_dir"
