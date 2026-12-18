# SpecDoc for netfyr

Use the [SpecDoc skill](../../specdoc/SKILL.md) for the CLI and MCP operation
table, public API routes, manifest format, write guards and recovery. The
following choices apply to this deployment. Keep them out of SpecDoc defaults.

## Select the project

| Behavior | Implementation | Board namespace and publication repository | Roles |
|---|---|---|---|
| Core engine, state, policy, backend and shared core requirements | `netfyr/netfyr` | `netfyr/specs` | `roles.yml` |
| Terminal interface | `netfyr/tui` | `netfyr/tui` | `.specs/roles.yml` |
| Cockpit interface | `netfyr/cockpit` | `netfyr/cockpit` | `.specs/roles.yml` |

Check the [development guide](https://netfyr.io/development/) and the selected
publication repository's roles and `specs-dir`. Use `specPath` from metadata
for the actual file. For core, the requirements checkout is usually `specs/`.
The old `netfyr-specs/` directory and unpublished design maps are not baselines.
For cross-project work resolve each contract separately. Keep the implementation
checkout distinct from its publication repository.

## Read the board

The board is `https://specs.netfyr.io`, the editor is `https://md.netfyr.io`.
Use `https://specdoc.josie.cloud` for product documentation only. Check both
services' `/.well-known/specdoc` responses before relying on login or receipt
support. Use a matching CLI profile or supply explicit URLs. These examples
assume a selected CLI named `specdoc`, an absolute implementation root in
`REPO` and the core namespace.

```sh
export SPECDOC_BOARD_URL=https://specs.netfyr.io
export SPECDOC_EDITOR_URL=https://md.netfyr.io
NS=netfyr/specs
specdoc spec list --namespace "$NS" --fields id,title,kind,specPath,pr,prState,status --format json
specdoc spec get "$NOTE_ID" --format markdown
specdoc spec revisions "$NOTE_ID" --format json
specdoc spec changes "$NOTE_ID" --format json
specdoc spec changes "$NOTE_ID" --from "$SNAPSHOT" --to current --format json
```

Use the returned note ID for public reads, including draft notes. Inspect
`dependsOn`, `supersedes`, replacement PR state and the actual merged paths.
If `specPath` is missing, inspect publication Git history for `Spec-Id` and
`Reviewed-on` and verify the original PR. Keep unresolved mappings explicit.
Even an approved replacement may still have an open PR.

For planning, use `GET https://specs.netfyr.io/api/roadmap?ns=netfyr%2Fspecs&page=0`
or `/api/milestones` on that board. Use the selected namespace. Follow
`nextPage` for these endpoints. Use the CLI's `page.nextCursor` for `spec list`
and the public API's `next` cursor for `/api/specs`. Follow the
[API contract](https://specdoc.josie.cloud/api/) for direct HTTP clients.
Never send editor credentials to the board or use internal approval routes.

## Trace code and requirements

For an interactive session, prefer the matching MCP tools if advertised and
correctly scoped. Otherwise use the CLI. A read-only stdio server can be
configured in a client supporting this JSON format. Replace all paths with
the selected real directories. Omit extra roots when unnecessary.

```json
{
  "mcpServers": {
    "specdoc": {
      "command": "node",
      "args": ["/absolute/specdoc/mcp/server.js"],
      "env": {
        "SPECDOC_REPO": "/absolute/netfyr",
        "SPECDOC_URL": "https://specs.netfyr.io",
        "SPECDOC_NAMESPACE": "netfyr/specs",
        "SPECDOC_ALLOWED_ROOTS": "[\"/absolute/specs\",\"/absolute/task-directory\"]",
        "SPECDOC_ALLOW_WRITES": "false"
      }
    }
  }
}
```

For board exploration supply known anchors. The file below is a core example.
Use returned IDs for subsequent calls and keep the same repository and scope.

```sh
specdoc context query 'backend namespace binding' --repo "$REPO" --namespace "$NS" \
  --anchors 'file:crates/netfyr-backend/src/lib.rs' --format json
specdoc context search NetworkBackend --kind symbol --repo "$REPO" --namespace "$NS"
specdoc context neighbors "$GRAPH_ID" --repo "$REPO" --namespace "$NS"
specdoc context trace "$GRAPH_ID" --repo "$REPO" --namespace "$NS"
specdoc context get "$SECTION_ID" --repo "$REPO" --namespace "$NS" --max-tokens 8000
```

`spec:netfyr/specs#N` uses the original publication PR. `spec:<shortid>`
addresses an unnumbered note. `file:`, `sym:` and `commit:` anchors discover
requirements via history. `Spec:` records a contribution and `Implements:`
claims completion. A path needs a unique namespace and path mapping in the
selected sources. Inspect unresolved paths, scope warnings, actual source and
diffs. Traces cannot demonstrate that a symbol satisfies a requirement.

## Establish acceptance evidence

Select the intended Git revision explicitly. Check local freshness against
the requested baseline or upstream before treating a remote-tracking ref
as current. Read the merged feature, active top-level rules, dependencies
and applicable published traits. Verify which dependencies landed in code.
A pending revision stays separate from this baseline.

```sh
git -C "$SPECS" rev-parse --verify "$MERGED_REF^{commit}"
git -C "$SPECS" show "$MERGED_REF:$SPEC_FILE"
specdoc schema context.pin --format json
specdoc context pin --config "$SELECTION" --output "$MANIFEST"
specdoc context query "$TASK" --repo "$REPO" --manifest "$MANIFEST" \
  --require-complete --max-tokens 20000 --format json
specdoc context trace "$GRAPH_ID" --repo "$REPO" --manifest "$MANIFEST"
specdoc context get "$SECTION_ID" --repo "$REPO" --manifest "$MANIFEST" --max-tokens 8000
```

Use a fresh private task directory and the
[selection schema and example](https://specdoc.josie.cloud/context-graph/#pinned-task-context).
A selection must include all governing sources and their dependencies. Do not
reuse a prior task's completeness claims. Strict mode belongs on `query` only.
Keep the manifest on every related graph read, including MCP `context`, `get`,
`neighbors` and `trace`. Use IDs from that baseline. Check strict errors and
omissions before a verdict. Preserve the same manifest and retrieve fresh text
after a handoff or compaction.

For build, test and CI declarations use `specdoc context build --repo "$REPO"
--format json` or MCP `build`. Pass a returned node ID to narrow the result.
Use [nm-tools](../../../docs/tools.md) for execution context and evidence.
For proposed responsibility transfers, use a separate
[change bundle](https://specdoc.josie.cloud/change-preview/). A successful
preview cannot establish that a receiving spec still covers every obligation.

## Publish or review

For general discussions check `specdoc schema discussion.get --format json`.
If available use `specdoc discussion get "$NOTE_ID" --format json`. Otherwise
read the board's `GET /api/note/<id>/review` or the Discussion panel. The editor
must advertise `discussionActions` before CLI resolution or reopening.
Use `specdoc note checkout` for authorized author work and `specdoc review get`
for inline bot review. The publishable body lacks raw review markup. Never write that
body back as a note. For a public comment, name the failing case and requested
decision, reread the exact wording against the note, and send only the text
authorized for that spec. Use the [SpecDoc workflow](../../specdoc/SKILL.md)
for ETags, hashes, permissions, retries and approval boundaries.

Use the Git filename including `.md` for `SPEC_FILE`. For core contribution
references use `specdoc spec trailers "${SPEC_FILE%.md}" --namespace netfyr/specs`.
The CLI also accepts the published filename but emits the canonical path
without the suffix. Check the
[merged reference rules](https://github.com/netfyr/specs/blob/main/workspace/009-spec-references-in-commits-and-pull-requests.md)
and the [netfyr workflow](../SKILL.md) before adding completion. Distinguish
required policy from installed enforcement.
