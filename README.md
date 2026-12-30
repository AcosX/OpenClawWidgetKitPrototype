# OpenClawWidgetKitPrototype

A minimal native macOS app + WidgetKit extension prototype generated from the command line.

Run the build check on macOS.

```sh
xcodebuild -project OpenClawWidgetKitPrototype.xcodeproj -target OpenClawWidgetKitPrototype -configuration Debug -destination 'platform=macOS' CODE_SIGNING_ALLOWED=NO build
```

Open in Xcode to run/sign/install the containing app, then add **OpenClaw Widget** from the macOS widget gallery.

## Shared configuration

The app, Widget extension and embedded worker share one local
`openclaw-widget.json` file. Keep the populated file private. Commit only
the [example](config.example.json) and [v1 authoring schema](config.schema.json).
Prefer HTTPS for all network endpoints.

Before signing, set your Apple Developer Team and register the same App Group in
all three provisioning profiles and entitlements. The source placeholder
`group.local.openclaw.WidgetKitPrototype` must also match the shared Swift constant.
The normal runtime location is the group's `Config` directory. Ask the installed
helper for the actual paths instead of guessing the physical container path.

```sh
worker=/Applications/OpenClawWidgetKitPrototype.app/Contents/Helpers/Sub2APIRefreshWorker
"$worker" --print-config-path
"$worker" --print-data-directory
```

### First-time setup

From the repository root, run this block with the installed app in place.
It creates a private copy and stops if the destination already exists. Review
any legacy configuration first. A new file takes precedence on the next run.

```sh
(
    set -eu
    umask 077
    worker=/Applications/OpenClawWidgetKitPrototype.app/Contents/Helpers/Sub2APIRefreshWorker
    data_dir=$("$worker" --print-data-directory)
    case "$data_dir" in
        /?*) ;;
        *) echo "Expected an absolute data directory" >&2; exit 1 ;;
    esac
    test -r config.example.json
    mkdir -p "$data_dir"
    chmod 700 "$data_dir"
    config="$data_dir/openclaw-widget.json"
    if [ -e "$config" ] || [ -L "$config" ]; then
        echo "Configuration already exists. Leaving it unchanged." >&2
        exit 1
    fi
    set -C
    cat config.example.json > "$config"
)
```

Edit the private copy locally before starting the worker. Replace the example
endpoints, account IDs and authentication settings. Omit unused optional sections.
Keep the directory at mode `0700` and the file at `0600`. The current Swift
implementation stores sensitive settings as plain strings. Plan a Keychain
migration before distribution.

### Format and selection

- Use `schemaVersion` 1 for new files. The schema targets JSON Schema Draft
  2020-12. It describes recommended input for editors and offline checks.
  Swift currently decodes directly and does not enforce the schema.
- The backend must be **Sub2API-compatible**. Set `backend.adminBaseURL` to
  its origin. The worker uses fixed `/api/v1/admin/...` routes for account
  lookup, quota, availability and status restoration. An account with no
  `accountID` and its own complete direct-usage settings uses the legacy
  endpoint. Other accounts require the admin backend.
- Use unique nonblank account names and positive, distinct IDs. The worker
  scans `accounts` in array order, skips empty names and subsequent exact name
  duplicates, and takes up to `behavior.maxAccounts` entries (default 2,
  clamped to 1–8). Both refresh and manual restore use this selection.
  The app can show all cached accounts. Small and medium Widgets show the
  **first two cached accounts**, so put the desired accounts first.
- `behavior.refreshIntervalSeconds` sets the Widget timeline request, with
  a default and minimum of 60 seconds. The LaunchAgent has a separate fixed
  60-second interval. WidgetKit controls actual timeline delivery.
- `bridge`, `clickup`, `widget` and `behavior` are optional. The worker can
  fetch quota without ClickUp. A known issue can still queue notifications
  after an increase and report partial success when ClickUp is absent.

### Compatibility and state

If App Group access is unavailable, the runtime falls back to
`~/.config/openclaw-widgetkitprototype`. Sandboxed processes may resolve
different home directories, so sharing is not guaranteed in this mode.

An explicit `--config /path/to/file.json` selects the input file only.
Otherwise the resolver checks `openclaw-widget.json`, then
`sub2api-balance.json`, in the runtime directory and then in the old
per-user `.config/openclaw` location when accessible. Flat legacy files
remain readable. The old directory is a compatibility read source.
The worker may tighten permissions on an explicit input file.

**Keep one backend and notification destination per runtime directory.**
Switching the input file reuses the same quota baseline, pending restores and
notification queue. Avoid switching profiles until the isolation work in the
[macOS checklist](docs/macos-hardening.md) is complete.

The app's **恢复账号状态** button requests `--restore-status` and then a
refresh. Normal refresh can also clear a rate limit after quota recovery.
Use explicit account IDs for administrative actions and avoid manual restore
on mixed direct-usage and admin configurations until account matching is fixed.

## LaunchAgent

The shell entry points require Python 3.8 or later with its standard library.
Run as the logged-in macOS user after installing and configuring the app.
The default app location is `/Applications/OpenClawWidgetKitPrototype.app`.

```sh
./scripts/install-refresh-launch-agent.sh
```

The installer asks the embedded worker for the log directory and uses
`plistlib` to render and re-read the staged XML. It replaces the per-user
plist in `~/Library/LaunchAgents` atomically. On an upgrade it saves the
previous file as `local.openclaw.sub2api-refresh.plist.bak` at mode `0600`.
If registration fails, it attempts to restore the previous file and
re-register a job that it unloaded. A failed first install removes its new
plist. If rollback also fails, inspect the backup and job state before
retrying. Installation and removal share a persistent hidden lock file.

To remove the schedule, run the following command.

```sh
./scripts/uninstall-refresh-launch-agent.sh
```

Uninstall removes the active plist only after a successful unload or an
explicit service-absent result. Other errors preserve the plist and return
a nonzero status. Backups, the lock and runtime data remain in place.

## Runtime files

These files live in the worker's runtime directory, even for an external input.

- `sub2api-widget-data.json` holds the cache and pending restores.
- `sub2api-refresh-status.json` and `sub2api-refresh-worker.lock` track worker runs.
- `sub2api-refresh-worker.log` and its `.1` rotation contain diagnostics.
- `sub2api-refresh-launchd.out.log` and `sub2api-refresh-launchd.err.log` capture job output.
- `sub2api-clickup-outbox.json`, `sub2api-clickup-receipts.json` and
  `sub2api-clickup-test-result.json` hold delivery state.

## Offline checks

Run from the repository root on Linux or macOS. The tests use temporary
directories, a dummy worker and a shell stand-in for `launchctl`.

```sh
./scripts/validate-config.sh --source-only
python3 -B -m unittest discover -s tests -v
git diff --check
```

On macOS with Swift installed, also run `./scripts/validate-config.sh` for the
Swift example and legacy decoding probe. See the [macOS checklist](docs/macos-hardening.md)
for the remaining native checks and open Swift issues.
