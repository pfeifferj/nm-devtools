---
name: specdoc
description: "Choose and use SpecDoc CLI, local context, stdio MCP, board and editor APIs. Use for finding specs, pinning requirements, tracing implementation history, comparing revisions, generating trailers, editing raw notes or reviewing as a bot."
---

# SpecDoc

## Select the interface

Honor the requested interface and identity. Otherwise use the first applicable
route below. Do not run the same query through several transports unless
diagnosing a discrepancy.

| Need | Use | Boundary |
|---|---|---|
| Current public metadata, text, revision, change or publication reference | CLI `spec` commands | Board snapshots can be ahead of merged Git. No login or code index needed. |
| Requirements for implementation, acceptance or handoff | Verify the merged Git revision and paths, then CLI `context pin` and strict manifest retrieval | Only the CLI creates the manifest. Never substitute a board query on failure. |
| Interactive code and spec navigation, build declarations or change preview | Use an advertised, correctly scoped MCP read tool. Otherwise use its CLI equivalent. | Use CLI for scripts, JSON capture, explicit checkout selection or a missing capability. |
| Actual implementation, exact diffs, untracked files, merge state or checks | Selected checkout, Git, forge and project runners | Graph edges and declared targets cannot answer these questions. |
| Planning data, HTTP integration, transport diagnosis or unavailable public CLI read | Documented public HTTP GET routes | Context runs locally. There is no board `/api/context` or hosted MCP endpoint in this interface. |
| Private source or an author edit | CLI `note` with editor authorization | Preserve raw source and the original version guard. |
| General discussions, shared findings and revision requests | CLI `discussion get` when supported, otherwise the board's review GET route or Discussion panel | Use the versioned discussion workflow below for authorized resolution or reopening. |
| Inline bot review | CLI `review`, or the explicitly configured and scoped MCP bot tools below | Bot identity is separate from an author. |
| Approval, accepting suggestions, reopening a spec or roadmap changes | Signed-in editor or board workflow with the required role | Do not simulate these by editing metadata or calling internal routes. |

Before relying on a command, check the selected executable with `specdoc --help`
and `specdoc schema GROUP.COMMAND --format json` (for example `context.query`).
Use `node /absolute/specdoc/cli/bin/specdoc.js` in place of `specdoc` for an
explicit source checkout with its dependencies. CLI requires Node 22 or newer.
Identical version strings can cover different commands and behavior. Check the
actual schema, adapter tool list and deployment capabilities. A server file on
disk does not mean the current agent has an MCP connection.

Get the board, editor and exact `owner/repo` namespace from project configuration.
CLI URL flags override the environment (`SPECDOC_BOARD_URL`, `SPECDOC_EDITOR_URL`)
and saved `--profile`. Check the origins before using credentials. Never guess
one service from the other. Read `/.well-known/specdoc` on each service for
advertised capabilities, including device login, admin edits and durable receipts.
Keep credentials out of argv, logs, config examples and handoffs. JSON success
goes to stdout, structured CLI errors to stderr. Check the exit status.

## Read current public material

- Use `specdoc spec list --namespace "$NS" --limit 20 --format json` for metadata.
  Inspect `at`, `stale`, `page.complete` and pass `page.nextCursor` unchanged
  with `--cursor` until complete when collecting a set. Include retired notes
  when tracing replacements. Use `--fields` only for fields the client supports.
- Use `specdoc spec get "$ID" --format markdown` for publication-ready text.
  Use `spec revisions "$ID"` for saved times and `spec get "$ID" --revision TIME`
  for raw history (`current` for the board copy). Raw revisions may lag live
  edits. Missing history does not establish that nothing changed.
- Use `spec changes "$ID" --format json` to discover snapshots. If several
  approvals exist, match the requested reviewer and time or identify the
  ambiguity. Compare with `--from` and `--to` using returned IDs or anchors like
  `approval:LOGIN`, `status:PHASE`, `published:rN` or `current`. Inspect both
  anchors, changed requirement IDs and actual diff. Check Git for what landed.
- Use `spec trailers "$SPEC_PATH" --namespace "$NS"` for a contribution.
  Add `--complete` only for a completing feature, or `--check-ref "$REF"` to
  validate an existing completion (implies completion). Verify the original
  publication PR merged and added that exact path. Stop on stale, ambiguous,
  incomplete or missing mapping. Never infer a PR from a filename or use a
  later revision PR. Top-level specs and code traits have no completion line.

Use note IDs from metadata. Board CLI reads also resolve qualified publication
references like `owner/repo#17`. Display numbers such as `SPEC-017` are neither
note IDs nor publication numbers. For HTTP use a URL-encoded note ID, alias or
`urlId`, never the graph ID. Use the board origin for these public routes.

| GET route | Use |
|---|---|
| `/api/specs?ns=owner%2Frepo` | Filter by `path` or `status`, page with `limit` and `cursor` from `next` until null. |
| `/api/specs/<id>` | Metadata and publishable body, or body only with `Accept: text/markdown`. |
| `/api/specs/<id>/revisions`, `/api/specs/<id>/revisions/<time>` | Saved history and one raw version. |
| `/api/specs/<id>/changes?from=...&to=...` | Snapshot diff. Omit both parameters to discover anchors. |
| `/api/note/<id>/review` | General discussions, approval activity and review summary. Use `after`, `threadId` with `messageAfter`, or `activityAfter` for the corresponding cursor. |
| `/api/roadmap`, `/api/milestones`, `/api/milestones/<id>` | Readiness, blockers, assignments and milestone progress. Scope with `ns`, start at `page=0` and follow `nextPage` until null. Inspect `incomplete`. |

Respect HTTP failures and rate limits. Report stale, hidden or missing data and
partial pagination. Planning readiness does not establish merge or test status.

## Use local context

Start a stdio adapter only for an MCP client or a requested adapter check.
Use `node /absolute/specdoc/mcp/server.js` with `SPECDOC_REPO` set to the
implementation root, `SPECDOC_URL` to the board and `SPECDOC_NAMESPACE` to the
spec repository. Verify the server's tools and returned scope. For reads outside
that checkout, the server needs `SPECDOC_ALLOWED_ROOTS` as a JSON array of
specific real directories covering the manifest or bundle, referenced files,
repositories and Git metadata. Keep access narrow. Respect denied paths and
project access restrictions. Never widen roots to the filesystem or home directory.

| CLI after `specdoc context` | MCP | Select for |
|---|---|---|
| `query TASK` | `context(task, anchors?, seen?, max_docs?, require_complete?)` | Task requirements and known anchors. Start here for task context. |
| `brief` | `brief()` | Broad orientation to an unfamiliar codebase. |
| `search QUERY` | `search(query, kind?, level?, limit?)` | Unknown symbol or spec IDs, by name, path fragment, title or abstract. |
| `get ID` | `get(id)` | A returned section, symbol source, file outline or spec body. Whole bodies and symbol text can be clipped. |
| `neighbors ID` | `neighbors(id, direction?)` | Direct dependencies, supersession, callers or references. Use `in`, `out` or `both`. |
| `trace ID` | `trace(id)` | File-level history connecting specs, commits and code. Check actual diffs for symbol changes. |
| `build [ID]` | `build(id?, repo?)` | Offline tracked Cargo, npm, Make, shell tags and CI declarations. A returned node ID narrows to one hop. |
| `preview --config BUNDLE` | `preview(config, require_valid?)` | Offline structural checks on a proposed change, split or transfer. Check dispositions and unresolved obligations. |

The first six take `--manifest FILE` (MCP `manifest`) for pinned reads. Otherwise
they use the board and tracked working files. Pass `--repo "$REPO" --namespace "$NS"`
on CLI exploration. Inferred scope can include other projects. Automatic selection
uses active approved or implemented specs. Inspect explicit draft, supersession
and scope warnings. Check index HEAD, dirty state and coverage. Inspect untracked
files directly and resolve ambiguous Rust symbol matches in source.
If native parsers are missing (`CONTEXT_UNAVAILABLE`), use Git and source directly.
CLI `pin`, `build`, `preview` and remote reads work without those parsers.
The MCP server loads its own package's parsers at startup, even for `build`.
Neither `build` nor `preview` takes a manifest. Inspect gaps, limits and omissions.
`--require-valid` checks declared structure only. Review meaning and authority
separately. Neither tool runs tests or grants approval.

Copy returned IDs exactly, including any line suffix or section hash.
Use repeated CLI `--anchors` for spec, section, file, symbol or commit IDs
and repeated `--seen` for receipts. MCP uses arrays and snake_case arguments.
Use `--max-tokens` (`max_tokens`) to expand whole omitted sections with `get`.
Refresh changed section IDs using the same source selection. Read ancestor
conditions via `ancestors`, `supportingText` and section ranges. Optional Laya
ranking sends task text and candidate excerpts to a configured local service.
Keep it off for material that cannot be shared there.

## Pin and retrieve acceptance requirements

1. Verify the selected implementation base and merged spec commits independently.
   Use the [selection format](https://specdoc.josie.cloud/context-graph/#pinned-task-context).
   Name the implementation repository, revision and scope. List every governing
   source, inherited rule and dependency with namespace, Git repository, revision,
   path, role and source ID. Dependencies reference those IDs. Include a verified
   publication `reference` when available. Empty governing `requirements` selects
   the whole document. Map exact FR/SC labels or section numbers for narrower work.
2. Record unresolved questions in `declaredGaps`. Set `caller-selected-merged`,
   `requirementsComplete` and `dependenciesComplete` only when verified by the
   caller. Pinning resolves local objects without fetching, inferring dependencies
   or checking merge policy. Use a new output path per baseline.
3. Run the commands below. Match the implementation root and remove conflicting
   namespace overrides. Verify `authority`, `sources`, `freshness`, `requiredGaps`
   and `omissions`. Pinned requirements stay fixed while code follows the checkout.

```sh
specdoc context pin --config "$SELECTION" --output "$MANIFEST"
specdoc context query "$TASK" --repo "$REPO" --manifest "$MANIFEST" \
  --require-complete --max-tokens 20000 --format json
specdoc context get "$SECTION_ID" --repo "$REPO" --manifest "$MANIFEST" --max-tokens 8000
```

For strict retrieval use `--require-complete` on `query` only, or MCP
`context(manifest=..., require_complete=true, task=...)`. A board-only or
incomplete strict query fails. Inspect the CLI packet under `data` or
`error.details.packet` on incomplete retrieval. MCP returns text plus
`structuredContent` for `context`, `build` and `preview`. Navigation tools such
as `get` return text. Check `isError` on all calls. Diagnose required omissions
and retry within the budget, or report the gap and inspect the pinned Git text
directly. Never count a partial packet as complete. Success covers the declared
selection only.

Keep the manifest bytes and ID, base, owned paths, requirements, dependencies,
gaps and evidence paths through handoffs. A receipt identifies text delivered.
Send it in `seen` only while that text is still available. After delegation or
compaction, fetch it again. Never use receipts as evidence of conformance.

## General discussions

Check `specdoc schema discussion.get --format json` first. Some builds lack
this group. For general threads use `specdoc discussion get "$ID" --format json`.
Follow `data.nextCursor` with `--after`. For a single thread use `--thread ID`
or its `#discussion-ID` link, then `--message-after` with `nextMessageCursor`.
Do not combine thread selection with `--after`. The board GET above also
provides approval activity via `nextActivityCursor`. Check associated notes,
changed evidence and restricted threads. Hidden messages are not empty findings.

Use `discussion resolve` or `discussion reopen` only for an authorized change
to that thread when the command exists, the matching editor advertises
`capabilities.discussionActions`, the account has `discussions:write` and
access covers every linked spec. Use `auth login --discussions` only for
requested authorization and only if the schema and deployment support it.
Otherwise use the permitted signed-in UI or report the limitation.
Check current text first. Resolving a shared thread affects both notes.
Resolving a revision request dismisses it without making the proposed edit.
Use the reviewed `--thread`, `--version` and a saved
`--request-id`. After a lost response, retry only the same action with the
same account, note, thread, version and request ID. Re-read on version conflict.
Never use a bot reply or author operation key to resolve a general discussion.

## Author and bot operations

Read-only work ends before submission. Send only the authorized change, as the
intended identity, to the verified note and service. For exact API contracts
consult the [CLI](https://specdoc.josie.cloud/cli/), [API](https://specdoc.josie.cloud/api/)
and [lifecycle](https://specdoc.josie.cloud/spec-lifecycle/) documentation.

- For editor access use `auth status` (`--offline` checks only local presence).
  Use `auth login` for requested device authorization, with `--read-only` when
  sufficient. `auth logout` revokes credentials by default. Never switch identities
  to get around a denial.
- For CLI note and bot writes, choose a UUID for `--operation-key` before
  sending. Retain it privately with the target, identity, payload and original
  guard. The CLI also records operations under its private config directory.
  If it generated the key, use `operationKey` on success or the key and recovery
  instructions in the `OUTCOME_UNKNOWN` error.
- Read full author source with `note get`. For an edit use `note checkout ID
  --output FILE` in a private temporary directory. Keep the paired
  `FILE.specdoc.json` private. Edit complete raw Markdown including frontmatter,
  review markup and discussion attribution. Read the affected sections and
  governing contracts. Run `note diff --state STATE --body-file FILE` and review
  the exact result before `note update --state STATE --body-file FILE`. Preserve
  the ETag. On conflict, check out again to new paths and reconcile. Use
  `note create --body-file FILE` only for a new note.
- For a locked public note use `note admin-edit` only for an expressly authorized
  administrator correction with the original state, exact content, namespace,
  reason, operation UUID and browser consent. Resume the identical operation on
  interruption. Admin edits grant no approval or publication.
- For a bot use `review get ID` for status, raw content, open threads and hash.
  Restrict comments and inline replies to draft or review status.
  Use `review comment` for an observation, `review suggest` for a quoted
  replacement with rationale, `review reply` for an open inline thread ID.
  Use the returned `--expected-hash` and `--body-file` in the command schema's
  format. On a stale hash reread and re-evaluate the exact outgoing wording.
  Check `placed` and `unanchored`. On approved or implemented specs with board
  sign-in and editor integration, suggestions create Discussion revision
  requests. Other deployments keep inline suggestions. Inspect
  `revisionRequests` and `revisionRequestIds`. Do not reply to them as inline threads.
- MCP `read_note`, `comment`, `suggest_edit` and `reply` require an advertised
  bot tool set, `SPECDOC_BOT_TOKEN`, `SPECDOC_ALLOW_WRITES=true` and exact note IDs
  in `SPECDOC_WRITE_NOTES`. A token alone is insufficient. Use `expected_hash`
  from `read_note`, check for clipping and stay within the allowlist. Prefer CLI
  for full source or explicit operation recovery. Never use another transport to
  bypass a write restriction.
- On an uncertain ordinary note or bot write, recover the original operation with
  `specdoc operation get UUID --identity author` or `--identity bot` using
  the issuing credential. If the key cannot be identified, receipts are
  unavailable or the result remains unknown, stop further writes to that
  target and report the uncertainty. Never retry with a fresh
  key or repeat the write through a second transport.
