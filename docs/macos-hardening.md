# macOS verification and Swift follow-up

These items are open against `4dcd904e`. The script changes leave Swift
behavior unchanged. Line numbers refer to [the worker](../OpenClawRefreshWorker/main.swift)
unless a different file is named. Use temporary directories, synthetic account
data, short dummy values and a local HTTP stub. Never use a live account or
a production queue for these checks.

## Native verification for the scripts

- [ ] Run the offline suite and full Swift probe on macOS, then build Debug
  and Release for the containing app, extension and embedded worker.
- [ ] With an isolated test user and a dummy worker, install, upgrade and
  uninstall. Check final XML with `plutil -lint`, file modes, paths with
  spaces and XML metacharacters, and the 60-second schedule.
- [ ] Verify the actual service-absent diagnostics on supported macOS versions.
  The helper currently accepts only the paired exit code and diagnostic for
  code 3 (no such process) or 113 (specified service missing). Unknown output,
  permission errors and domain failures must leave the plist in place.
- [ ] Verify failed registration restores the file and previously loaded job.
  Check an unloaded prior job, a disabled job and a failed rollback separately.
  File replacement and launchd registration cannot be one atomic operation.
  Check persisted enablement separately if a failure follows `enable`.
- [ ] In a signed test build, compare all three targets' App Group resolution.
  Exercise the fallback without writing to the legacy directory.

## P1 — prevent actions on the wrong configuration or account

- [ ] **P1-01 · Configuration identity** (319–339, 637–669, 824–860, 1885–2030).
  Bind baselines and pending restores to the backend and resolved account.
  Bind queued messages and receipts to the intended workspace and channel.
  Exclude authentication material from stored identifiers. Switch profiles
  with identical names and IDs. Expect a new baseline, no cross-profile
  clear or delivery, and preserved unmatched history.
- [ ] **P1-02 · Strict CLI** (319–369, 2380–2388). Reject a missing or empty
  argument, options used as values, unknown flags, duplicate flags and
  conflicting modes. Expect exit 64 before file changes or requests.
  Retain both path-printing operations and documented valid combinations.
- [ ] **P1-03 · Restore identity** (1219–1273, 1500–1527, 1568–1583).
  Exclude direct-usage accounts. For mutations require a positive ID or
  a unique exact match from a complete lookup. Test duplicate IDs, partial
  matches, ambiguous names and missing pages. Expect no mutation on uncertainty.

## P2 — correctness, persistence and concurrency

- [ ] **P2-01 · Optional delivery** (425–482, 521–524, 839–860, 1989–1999).
  Distinguish absent, incomplete and enabled ClickUp settings. With no
  integration, an increase must not create a new message or fail refresh.
  Preserve existing queues without delivering them to another destination.
- [ ] **P2-02 · Versioned validation** ([configuration](../OpenClawWidgetConfiguration.swift)
  77–117). Align v1 semantic checks with the schema. Preserve flat legacy
  reads and define mixed-field handling. Reject future versions before I/O
  beyond reading input. Test nulls, wrong types and path-only diagnostics.
- [ ] **P2-03 · Selection** (610–623). Normalize names, check uniqueness and
  positive IDs, and make truncation explicit. Test whitespace, duplicate
  names, duplicate IDs and limits of 1, 2 and 8 in all three targets.
- [ ] **P2-04 · Endpoints** (1303–1318, 1611–1628, 2399–2413).
  Centralize URL parsing and allowed transport and origin policies. Review
  redirect handling, the app transport exception, Widget links and endpoint
  display. Invalid destinations must fail before sending requests. Keep
  sensitive fields out of UI, logs and the Widget's configuration projection.
- [ ] **P2-05 · Private writes** (2357–2378). Require 0700 directories and
  0600 staged files before atomic publication. Simulate write, permission and
  rename errors. Preserve valid previous data and report the failing stage.
- [ ] **P2-06 · External input** (418–424). Treat explicit and legacy files
  as read-only. Verify contents and mode remain unchanged on both decoding
  success and failure. Keep runtime writes in the shared directory.
- [ ] **P2-07 · Legacy success** (946–954, 1655–1676). Count valid direct
  responses as successful while retaining their source label. Verify exit
  status, summary counts and Widget display for direct and mixed results.
- [ ] **P2-08 · Pending recovery** (681–744, 1141–1146, 1405–1464).
  Preserve prior identity and baseline until fresh data confirms a change.
  Test missing accounts, stale quotas, unknown scheduling state and a later
  recovery. Expect no premature deletion, duplicate clear or missed event.
- [ ] **P2-09 · Lock and logs** (385–414, 600–607, 2557–2587).
  Reserve exit 75 for contention. Distinguish lock I/O failures. Coordinate
  append and rotation, including losing processes. Run simultaneous workers
  and assert one writer, complete log records and no overwritten test receipt.

## Related regression checks

- [ ] Reconcile an ambiguous response before retrying a state-changing
  request (1275–1291, 1706–1732). Test timeout, cancellation and server errors.
- [ ] Validate finite numbers, pagination arithmetic and time bounds before
  conversion (1509–1514, 2423–2433, 2497–2511).
- [ ] Anchor relative resets to each account's last successful observation
  (937–944, 1849–1869). Consecutive failures must not move the displayed
  reset time. Reload configuration and report cache decode failures in the app.
