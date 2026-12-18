---
name: netfyr
description: "Work on netfyr core, TUI and Cockpit specs or implementation. Select the owning project, retrieve merged requirements with SpecDoc, map code to specs, choose tests and prepare contribution references."
---

# netfyr development

Read the target checkout's `AGENTS.md` and `CONTRIBUTING.md` where present.
Check its actual files, branch, changes and intended base before choosing
commands. A local branch can lag the default branch. Keep the selected checkout
and report missing capabilities. Never create or switch to a worktree to find a tool.

## Choose the source and tool

| Question | Required route |
|---|---|
| Who owns this feature, what blocks it or what is planned? | Use the owning board's roadmap or `GET /api/roadmap`. Verify dependencies in the implementation. |
| What is on the board or changed since approval? | Use CLI `spec list`, `spec get`, `spec revisions` or `spec changes`. Treat the result as a proposal until verified in Git. |
| What is still open in Discussion? | Use `discussion get` if present, otherwise board `GET /api/note/<id>/review`. Check all pages and linked specs. Bot `review get` covers inline comments. |
| Which requirements govern implementation or review? | Resolve the merged publication commit, inherited rules and dependencies. Use CLI `context pin` and strict manifest retrieval for acceptance. |
| Which files, symbols or commits relate to a requirement? | Use a scoped SpecDoc MCP read tool if connected, otherwise CLI `context`. Start with task `context` (CLI `query`) and known anchors. Inspect source and Git diffs for actual behavior. |
| What checks are declared? | Use `context build` or MCP `build` for tracked declarations and the target runner for exact semantics. |
| Which check can I run and where? | Use the selected nm-devtools `nm-tools` catalog below, then the project runner. |
| Does a proposed split transfer all obligations? | Run CLI `context preview --config BUNDLE --require-valid` or MCP `preview` with `require_valid`. Review old and new contracts manually for meaning and gaps. |
| Is the goal to change a note or comment on it? | Use the authorized author or bot workflow in the [SpecDoc skill](../specdoc/SKILL.md). A request to inspect, draft or review alone grants no permission to post. |

Use [netfyr SpecDoc access](references/specdoc.md) for project selection,
examples and handoffs. Core code in `netfyr/netfyr` uses `netfyr/specs`.
Terminal and Cockpit work use `netfyr/tui` and `netfyr/cockpit` respectively.
Read cross-project contracts where the behavior crosses a boundary. Resolve
each source in its own namespace. Never promote legacy copies, a local proposal,
current board status or a branch name to merged authority.

If the graph is unavailable, continue from the selected merged Git files,
history and code. Report the exact revision and missing evidence. Do not claim
strict retrieval or complete conformance with unresolved sources. For design
work follow the [TUI](../netfyr-tui-design/SKILL.md) or
[web](../netfyr-web-design/SKILL.md) skill for shared components and interactions.

## Write or revise a spec

Use the owning project's template and roles. Keep stable requirement and
success criterion IDs, measurable outcomes and acceptance scenarios. Preserve
review attribution. Read the complete changed sections and governing contracts,
resolve inconsistencies and proofread before submitting. Keep ticket keys,
links and status out of specs. Compare dependencies and supersession against
the merged files before retiring any responsibility.

An in-place revision keeps its publication reference and path. A replacement
has its own reference. Follow the [spec lifecycle](https://specdoc.josie.cloud/spec-lifecycle/)
for approval and publication. Typing a name into frontmatter grants no approval.
Use `python3 .github/validate.py` in the core specifications checkout for
published file changes when present. It cannot approve a draft.

## Reference a core change

Apply the merged [core reference contract](https://github.com/netfyr/specs/blob/main/workspace/009-spec-references-in-commits-and-pull-requests.md)
at the selected revision. Check for drift in contribution examples and hooks.
One feature PR advances one governing spec. Several PRs can advance that spec.

- Generate the final paragraph's `Spec:` line with `specdoc spec trailers PATH
  --namespace netfyr/specs`. Use the published path without `.md`, including
  its directory. The PR description ends with the same declaration.
- For completion only, add `--complete`. Put the resulting `Implements: netfyr/specs#N`
  on the last spec-bearing commit and match it in the completing PR description.
  Check an existing pair with `--check-ref 'netfyr/specs#N'` and independently
  verify that the original merged PR added the path. Never copy a legacy
  colonless closer, quote a completion in prose, or close a partial change,
  top-level rule or trait.
- For maintenance that preserves behavior and implements no requirement,
  use `No-Spec: <reason>` where the selected contract permits it. A maintenance-only
  PR uses that declaration too. Do not combine it with a feature declaration
  or completion in one message. Check the diff against the reason.
- Find the reference checker in the selected checkout's contribution guide,
  hooks and CI. Check the supported flags on that revision. The doctor checks for
  `scripts/spec-refs.py` or `scripts/check-spec-ref.sh`. Neither is universal.
  If no checker exists, inspect the nonempty commit range and PR description
  directly. Report any conflict between policy and tooling. Do not assume a
  reference hook runs. Honor repository sign-off requirements.
- Add `Fixes: HASH12 ("COMMIT SUBJECT")` for a known introducing commit.
  Explain the change and why. Keep verification in chat or review evidence,
  outside commit messages and PR descriptions. Reserve the Unreleased changelog
  for behavior and compatibility users or packagers need to know, citing the
  governing path in parentheses where applicable.

## Select and run checks

Use the same nm-devtools checkout for the executable, catalog and skills.
Set `NM_DEVTOOLS` to its absolute path. For workspace, source or installation
questions, inspect an explicit configuration based on `tools/workspace.example.json`.

```sh
"$NM_DEVTOOLS/bin/nm-tools" doctor --config "$WORKSPACE_CONFIG" --json
"$NM_DEVTOOLS/bin/nm-tools" --netfyr "$REPO" search "core shell" --json
"$NM_DEVTOOLS/bin/nm-tools" --netfyr "$REPO" describe core.shell --json
"$NM_DEVTOOLS/bin/nm-tools" --netfyr "$REPO" check core.shell --json
```

Read the execution context, prerequisites, effects, unresolved inputs, cwd,
argv, environment and evidence contract before running a selected check.
`doctor` inspects checkouts and static tool identity. For a trusted
`task_manifest` use [`doctor --verify-manifest`](../../docs/tools.md#verify-a-task-manifest)
with the selected CLI to check pinned Git objects. Confirm merge authority
and use strict context retrieval separately. `check` inspects presence and
parameter binding. Neither command runs tests. For past executions match the
revision, command, selected cases, environment and artifacts to the claimed run.
If no entry fits, use the selected project's documented runner and state its limits.

| Behavior | Runner and evidence |
|---|---|
| Pure Rust logic and crate APIs | `core.rust`, `cargo test`. Use adjacent unit tests for logic and crate integration tests for public APIs. |
| Core build and shell behavior | `core.shell`, `make test`. For focused runs `TAGS=build,meta` means either and `TAGS=meta+policy` means both. Verify actual selection. Zero matches can exit successfully. |
| Real Linux backend or engine behavior | `backend.acceptance` for the complete guest suite, `engine.acceptance` for engine-only cases where present. Use the [testvm skill](../testvm/SKILL.md) and target `tests/integration/coverage.md`. Run pytest only in a leased disposable VM. Inspect independent kernel observations and retain evidence outside the guest before rollback. |
| Bounded executor model | Only where supported, start with `executor.saved`. Use `executor.generated` for fresh Quint traces. Check the summary and completion receipt. |
| Isolated action and connectivity measurements | Use [transitions](../transitions/SKILL.md) for rootless namespace cases. Reproducibility alone cannot establish a correct outcome. |

For core submissions check `cargo fmt --check`, `cargo test`, `make test` and
`make clippy`. Use shell tags within ten lines, helpers in `tests/lib/` and
`NETFYR_TARGET_DIR` for built binaries. Missing prerequisites must fail.
Match acceptance scenarios, FRs and SCs to actual results. See the
[discovery guide](../../docs/tools.md) for parameters and evidence retention,
[bug fixes](../netfyr-bugs/SKILL.md) for reproduction and
[PR review](../netfyr-review/SKILL.md) for verdicts.
