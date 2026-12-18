# Find and use an executable oracle

`nm-tools` describes the available checks without running them. It needs Python
3.9+; it does not need a VM, Cargo, Quint or network access to list an unavailable
oracle. Put this checkout's `bin/` on `PATH`, or symlink `bin/nm-tools` into a PATH
directory. A copied executable needs `NM_DEVTOOLS` pointing at its source checkout.

```sh
nm-tools list
nm-tools --netfyr /path/to/netfyr search "core shell" --json
nm-tools --netfyr /path/to/netfyr describe core.shell --json
nm-tools --netfyr /path/to/netfyr check core.shell --json
```

`NM_DEVTOOLS` takes precedence over the executable's real checkout. Netfyr is
always selected explicitly with `--netfyr`; discovery never guesses a sibling
checkout. Use the absolute path of the implementation under test.
Search is case-insensitive: every space-separated word must occur in an oracle's
ID, title, description or intent terms. An empty result is explicit.

| ID | Evidence | Execution context |
|----|----------|-------------------|
| `core.rust` | Rust unit, public API and documentation tests | Host, `cargo test` |
| `core.shell` | Build and host shell checks | Host, `make test` |
| `executor.saved` | Saved model scenarios replayed against Rust | Host, no Quint |
| `executor.generated` | Newly simulated Quint traces replayed against Rust | Host, Quint 0.33.0 |
| `transitions.measure` | Observed state and connectivity around an action | Rootless network namespaces |
| `transitions.selftest` | Two reproducible measurements plus any declared expectations | Rootless network namespaces |
| `backend.acceptance` | Full integration suite, including engine cases when present | Root inside a disposable VM |
| `engine.acceptance` | Only cases marked `engine`, with independent Linux observations | Root inside a disposable VM |

For the full host shell suite use the catalog environment. It clears inherited
`TAGS`, `TESTS_DIR`, `SKIP_BUILD`, `MAKEFLAGS` and `GNUMAKEFLAGS` so a parent
make invocation cannot reapply its filters. For a focused run use the checkout's
`make test TAGS=...` directly and inspect the selected scripts. The runner can
exit successfully with zero matches. For engine and executor checks first
confirm the selected checkout contains the cases, scripts and Make targets
the entry needs. A missing entry or prerequisite never selects another checkout.

## Discovery JSON

All four commands support `--json`. The schema-v1 envelope contains `catalog`
and `oracles`; a bad ID, parameter or catalog produces `error` and exit 2.
`list`, `search` and `describe` exit 0 even when a tool is unavailable.
`check` exits 1 if prerequisites are missing or invocation inputs remain unbound;
otherwise it exits 0. That status means inspection completed, not that a test ran.

Each oracle exposes:

- Stable `id`, purpose, intent terms, evidence kind and limitations.
- Canonical `checkout`, execution `context`, source documentation and shared skills.
- `parameters` and a literal `invocation` containing cwd, argv and environment.
- `unresolved_inputs` and `invocation_bound`; placeholders are not runnable arguments.
- Individual prerequisites marked `found`, `missing` or `unknown`, plus effects and evidence contracts.

Checks inspect local paths and executable presence only. Versions, namespace
support, Rust dependency availability and VM readiness remain unknown until the
selected workflow checks them. No discovery command runs another executable,
contacts a VM, installs dependencies, creates namespaces, or generates traffic.

## Inspect the selected workspace

Workspace inspection requires Git 2.45 or later. Older Git is reported as
`unsupported`, and every checkout as missing.

Copy `tools/workspace.example.json` and edit every checkout, source path and
capability for the task. Invoke the doctor with its absolute config path:

```sh
nm-tools doctor --config /absolute/workspace-tools.json --json
```

There is no default config, sibling checkout search, branch switch or inferred
merged baseline. Named checkouts require explicit absolute paths and a
`required` boolean. Configured capabilities name a checkout, required/optional
status and checkout-relative files or executable names. All `files` and
`commands` must be present. A nonempty `any_files` list additionally requires
at least one of those paths. Use it for alternative implementations such as
`scripts/spec-refs.py` and `scripts/check-spec-ref.sh`. Check hooks and CI for
the supported command and flags. The doctor only displays `guidance`.
Do not treat the sample's branch-specific files as present on another branch.

The schema-v1 `workspace-doctor` report contains:

- Canonical checkout roots, full HEADs, branch or explicit detached state,
  tracked changes and untracked paths.
- File and command presence, required versus optional missing prerequisites,
  and `unknown` runtime/version support. Optional missing capabilities do not
  make the doctor fail.
- Configured merged-spec ref, resolved commit, Git blob and content SHA256 per
  source. An optional `expected_commit` must match the full resolved commit.
  This is a caller-selected authority assertion; local Git does not prove
  remote freshness or forge merge status. No fetch occurs.
- With `specdoc` configured, entrypoint and runtime hashes, Node presence,
  parser package metadata and the comparisons below. Default inspection
  loads no JavaScript, native module or package script.
- With `task_manifest` set to an absolute path, the file SHA256, identity,
  source selection and declared gaps. The default `verification` is
  `identity-only`. A matching ID leaves `content_verified` false.

Exit 1 means a required prerequisite is missing, a configured commit or
manifest identity differs, or requested manifest verification failed.
Exit 0 leaves runtime readiness unknown. Invalid config returns exit 2.
JSON preserves full detail and human output is compact.

By default the doctor checks `git --version` and reads local repositories
with filter drivers, fsmonitor, replacement objects, lazy fetching and
optional index locks disabled. It skips submodules. It reads regular files
of at most 16 MiB for capabilities, config and package inspection. Manifests
are limited to 1 MiB. It only looks up executable names in absolute PATH
directories. No commands from project files or the config are executed.

### Verify a task manifest

Use this only for trusted manifests and repositories. Set `task_manifest`
in the config to the absolute path of a pin created by `specdoc context pin`.

```sh
export SPECDOC_CLI=/absolute/specdoc/cli/bin/specdoc.js
nm-tools doctor --config /absolute/workspace-tools.json --verify-manifest --json
```

Verification requires Git 2.45+, Node 22+ and a trusted `specdoc-cli` installation.
Without `SPECDOC_CLI` the `specdoc` launcher on PATH must resolve to the
package's `bin/specdoc.js`. The workspace config never selects executable
code. Check `task_manifest.validator` to confirm which CLI verified the pin.

The doctor passes a private copy of the exact bytes to SpecDoc's
`loadManifest`. It checks the implementation revision, scope, source IDs,
local Git blobs, hashes, section mappings and consistency of required gaps.
A missing validator or invalid pin fails the check. A verified pin reports
`verification: specdoc` and `content_verified: true`. It can still have
required gaps. For acceptance, resolve the merged authority and use
`specdoc context query TASK --manifest FILE --require-complete` with the
same selection. Inspect omissions and evidence separately.

### Choose a SpecDoc copy

Run the doctor from the selected nm-devtools checkout. Keep `NM_DEVTOOLS`
consistent with that executable. Use the `specdoc` config block for a source
checkout containing `cli/` and optionally `mcp/`.

- `specdoc.same_engine_bytes` compares the selected CLI's entire `lib/context/`
  with the CLI package resolved from the MCP directory. `engine_differences`
  names changed, missing or extra files. A matching `runtime.js` alone is
  insufficient. Set `require_mcp` to true only for tasks requiring the local
  adapter. Missing entrypoints, unreadable comparisons and mismatches then fail
  inspection. This cannot establish that the client is connected.
- `specdoc.path_cli` reports the PATH launcher and resolved file. For a
  recognized `specdoc-cli` package it compares `bin/specdoc.js` and `lib/`
  against the selection. `same_cli_bytes` is null for an unavailable comparison,
  including an unknown wrapper. PATH drift is informational. Use
  `node /absolute/specdoc/cli/bin/specdoc.js` for the selected source and
  check its command schema. A matching version alone cannot establish parity.
- Comparisons cover regular files, with limits of 1,024 directory entries
  and 16 MiB per compared tree. Links inside `lib/` prevent a positive match.
  Dependency versions, parser ABI and server capabilities remain separate checks.
- `require_parsers` defaults to true for Rust graph reads. Set it to false
  for CLI public reads, pinning, build discovery or change preview without
  indexing. Missing parser metadata remains visible. For a remote-only CLI
  installation without source, omit the `specdoc` block and use the CLI's
  offline help and schema. The MCP server loads parsers at startup.
  `specdoc.mcp.parsers` checks them relative to its resolved package.
  When `require_mcp` is true, those packages are required even when CLI
  `require_parsers` is false.

See the [SpecDoc workflow](../skills/specdoc/SKILL.md) for CLI, stdio MCP and
HTTP selection. The [netfyr reference](../skills/netfyr/references/specdoc.md)
maps project namespaces, implementation checkouts and publication repositories.

## Bind parameters

Use `--param NAME=VALUE` with `describe` or `check` to bind declared parameters:

```sh
nm-tools --netfyr /path/to/netfyr describe executor.generated --json \
  --param seed=42 --param samples=1024 --param traces=1024
nm-tools describe transitions.measure --json \
  --param case=nft-drop-peer --param output=/tmp/transition-evidence
```

Arguments and environment values are data; no shell expansion occurs. A caller
should pass `argv` directly to its process API, with the supplied cwd and merged
environment, after checking the execution context and required inputs. Relative
output parameters are relative to that cwd. `QUINT_BIN`, when selected, is
resolved and included in the invocation environment. Its version is not probed
by discovery. The actual runner enforces the pinned version.

The registry is `tools/oracles.json`. Unknown fields, duplicate IDs, malformed
arguments and unsupported schema versions fail rather than producing a partial
catalog. Case names stay in their existing case files:

```sh
nm-transitions list --json
```

This returns `schema_version`, canonical `case_root`, and live `cases`. Each has
a filename-stem ID, source path, description, slice, origin, split, `ceiling`,
and `has_expectations`. It honors `NM_TRANSITIONS_CASES` and excludes TUI cases.
The discovery entry also supplies this command and the resolved case-root
environment. Listing an empty directory returns an empty list; running or
self-testing an empty selection fails. Holdouts without expectations establish
reproducibility only. A measured action can fail while the measurement succeeds;
inspect the record's action status and labels.

## Discover declarations with SpecDoc

Use `specdoc context build --repo /path/to/netfyr --format json` or MCP `build`
for a bounded offline view of tracked Cargo packages/test targets, npm scripts,
Make targets, shell-test tags and GitHub workflow declarations. Copy an ID from
the response into `specdoc context build ID --repo /path/to/netfyr --format json`
to inspect its one-hop relationships. This read stays separate from task-focused
requirements retrieval through `context query`.

Facts retain source path/range, full Git revision and exact source-file SHA256.
Inspect gaps, omissions and extraction limits; untracked files and unsupported
dynamic relationships are not silently treated as resolved facts. `complete`
means the selected declarations fit without recorded gaps. It does not mean a
command is runnable, a test passed or a requirement is covered. The command
executes no project scripts, recipes or checks and contacts no board or runner;
the CLI works without native symbol-index dependencies.

Use this view to find a check's source, then inspect its oracle entry and
execution contract before running it. Pin governing requirements with
`specdoc context pin` and use `context query --manifest FILE --require-complete`
for acceptance retrieval. Trace history separately distinguishes `Spec:`
contributions, resolved by explicit manifest source paths/namespaces, from
`Implements:` completion. A trace, a build declaration and a pinned context are
different evidence; none is a passing verdict. See
[SpecDoc access](../skills/netfyr/references/specdoc.md) for commands and handoffs.

## Executor walkthrough

1. Search for `executor cancellation` and inspect both executor entries in the
   exact netfyr checkout being changed.
2. Start with `executor.saved`. Its invocation is `make test-quint-saved` in that
   checkout. The guarded wrapper requires Make, Bash, Python and Cargo; ordinary
   `cargo test` remains independent of Python and Quint.
3. For fresh traces, inspect `executor.generated`, bind the seed and counts, then
   run its `make test-quint` invocation with the returned environment. Install
   the pinned CLI separately if missing; discovery does not install it.
4. Open `summary.json` in the printed `Quint artifacts` directory. Check
   `outcome`, `exit_code`, `phase`, actual `replayed` counts and provenance.
   Artifact paths are relative to that directory. The summary's `replay` command
   and retained `corpus.json` reproduce a generated failure or success.

A pass requires successful Cargo exit and a fresh Rust completion receipt.
Zero selected tests, a missing/truncated receipt, or a later process failure
cannot produce a pass. Generation retains model traces and per-phase logs;
saved mode clears inherited external-corpus selection. Missing Python or an
unusable output directory fails before a summary can be written. Once started,
an unfinished summary remains `incomplete`; never treat it as passing.

## VM acceptance

Use `backend.acceptance` for the full integration directory. Where
`test_engine.py` exists, `engine.acceptance` selects just `-m engine`.
Both expose a **guest-only** pytest invocation with required
absolute `guest_checkout`, `guest_probe` and `guest_results` parameters.
Apply the returned environment in the guest to clear inherited
`PYTEST_ADDOPTS`. Match JUnit cases against the selected checkout's complete
expected set or the intended engine subset before claiming coverage. Binding
them does not establish VM readiness or acquire a lease. Follow the
[testvm skill](../skills/testvm/SKILL.md), build and deploy the explicitly selected
probe and complete suite, and read netfyr's `tests/integration/coverage.md`.
Use the existing `vm-test` workflow to retain guest results outside the VM before
rollback. The catalog does not provide automatic suite deployment or a host
shortcut to privileged pytest.

For pinned requirements, use a snapshot that already contains the selected
suite and matching probe. The initial rollback removes any later deployments.
In this example the local executable `guest-check` runs the catalog command
in that checkout and writes JUnit to the specified guest path. Deploy the
executable after the reset with `-f` and collect JUnit with `-e`.

```sh
vm-test -m /absolute/task.manifest.json -r backend.acceptance -o /absolute/evidence \
  -s "$PREPARED_SNAPSHOT" -f ./guest-check -e /tmp/netfyr-junit.xml -- guest-check
```

Check `journal_status`, `files_status` and `rollback_status` in `meta`.
A successful guest command can have incomplete evidence. Check the saved
JUnit file against this run and reject missing or stale results.
Use a fresh evidence directory for each run. Choose `-r engine.acceptance`
only for the engine-only selection. Keep probe identity, kernel observations
and JUnit outside the guest. The VM ownership and prerequisite rules still apply.
`VM_TEST_TASK_MANIFEST` and `VM_TEST_ORACLE_ID` provide the same optional defaults;
explicit flags override them. Supply both or neither. The runner checks the
local domain map before creating the evidence directory. Before claiming a
lease or contacting a VM, it validates the whole catalog with the same reader as
`nm-tools`, requires a `vm-test` entry and performs
[SpecDoc verification](#verify-a-task-manifest) on the host. Missing
prerequisites or invalid provenance stop the run. With these flags the host
needs Python 3.9+, Git 2.45+, Node 22+ and the selected SpecDoc CLI.

The runner retains the exact bytes as `task.manifest.json`. Its `meta` records
`oracle_id`, `task_manifest_id`, `task_manifest_sha256`,
`task_manifest_required_gaps`, `task_manifest_verification` and
`task_manifest_validator`. It refuses existing output paths even without a
manifest. Review required gaps before using the results for acceptance.

The catalog's optional `evidence.task_context` records runner support explicitly.
The host, executor and transition runners do not use these flags. Retain
their existing summary/receipts/measurements and an explicit external provenance
link rather than assuming a manifest environment variable is supported.
