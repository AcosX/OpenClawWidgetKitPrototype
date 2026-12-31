#!/bin/sh
set -eu

root=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd)

case "$#" in
    0) ;;
    1) [ "$1" = "--source-only" ] || exit 64 ;;
    *) exit 64 ;;
esac

# Only grep status 1 means the forbidden identifiers were absent.
if grep -E 'defaultAdminBaseURL|alternateAdminBaseURL|installedWorkerFallbackURL' \
    "$root/OpenClawRefreshWorker/main.swift" "$root/OpenClawWidgetKitPrototype/ContentView.swift" >/dev/null; then
    echo "forbidden legacy worker fallback found" >&2
    exit 1
else
    status=$?
    if [ "$status" -ne 1 ]; then
        echo "worker fallback check failed (exit $status)" >&2
        exit "$status"
    fi
fi

if [ "$#" -eq 1 ]; then
    exit 0
fi
command -v swiftc >/dev/null 2>&1 || {
    echo "swiftc required for the Swift configuration probe" >&2
    exit 127
}

tmp=$(mktemp -d "${TMPDIR:-/tmp}/openclaw-widget-config.XXXXXX")
trap 'rm -rf "$tmp"' EXIT

cp "$root/OpenClawWidgetConfiguration.swift" "$tmp/"
cp "$root/scripts/config-probe.swift" "$tmp/main.swift"

swiftc -module-cache-path "$tmp/module-cache" "$tmp/OpenClawWidgetConfiguration.swift" "$tmp/main.swift" -o "$tmp/config-probe"
"$tmp/config-probe" "$root/config.example.json"
