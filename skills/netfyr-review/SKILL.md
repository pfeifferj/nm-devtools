---
name: netfyr-review
description: "Review a netfyr implementation or spec PR against its requirements, revision history, tests, and measured behavior. Use for a netfyr PR, branch, or commit review."
---

# netfyr review

Read the [netfyr workflow](../netfyr/SKILL.md) for contribution rules and
[SpecDoc access](../netfyr/references/specdoc.md) for graph and API queries.

## Establish the baseline

Resolve the requested PR, branch or commit and its base. Verify that the
checkout and graph cover the requested revision. Otherwise inspect exact
Git objects and diffs. Read the full commit messages and PR description.
Find the checker used by the selected revision's hooks and CI. Confirm its
arguments before checking the nonempty review range and PR description.
Inspect declarations directly when that revision has no checker.
Check a completion with `specdoc spec trailers PATH --namespace NS --check-ref REF`
and independently verify the original merged PR added that file. Apply the
merged reference rules even when hooks or older examples lag.

For implementation review select the merged spec, applicable top-level rules
and dependencies. Use CLI `context pin` and `context query TASK --manifest FILE
--require-complete` or the equivalent MCP `context` read of the pinned selection.
Check authority, index freshness, omissions and required gaps. Keep the same
manifest for `get` on omitted sections, `trace` on changed files and
`neighbors` on dependencies or replacements. Resolve ambiguous symbols in
source. Traces only connect whole files to commits. Check the actual diff.

Use `spec changes` for board snapshot differences and Git for landed changes.
If tools or evidence are missing, continue useful review against available
sources and explicitly limit the conformance verdict.

## Review the change

Check each affected acceptance scenario, FR, and SC against implementation and
test evidence. Identify unmet requirements, unrelated behavior changes, and
tests that would pass with the bug or missing feature present. Run a focused
regression test against the base when that establishes whether it catches the
change; broad tests can legitimately pass before the change.

Check the implementation's own contribution rules, including the shared
`Spec:` trailer, completing-commit rules, test tags, binary lookup, and failure
on missing prerequisites. Requirement IDs in tests or comments help traceability;
do not invent a mandatory comment format absent from the project.

Size additional code review to the change. Use an available `deep-review` skill
when a broader audit is useful; it is not a prerequisite for reading a small PR.
Style preferences alone do not block a correct change.

For a spec PR compare the generated file with the reviewed publication.
Check requirements, accepted suggestions, path and references. Use
`spec revisions` and `spec get ID --revision TIME` for raw review markup.
For a split or replacement check the change bundle with `context preview`
and verify transferred obligations in both contracts. A pending amendment
does not establish conformance.

Use `discussion get` when available or the board's review GET route for general
threads and shared findings. Read each affected spec. Keep findings local unless
asked to post. For authorized inline bot feedback first use `review get` and follow the
[SpecDoc write rules](../specdoc/SKILL.md). Name the failing case and ask
for the specific change. Recheck the exact outgoing wording against the
target spec. Do not send research notes or expand approved wording.

## Verify and report

Use `nm-tools` to identify the relevant runner. Verify host test selection
and use a disposable VM for backend or engine pytest, following the
[testvm](../testvm/SKILL.md) lease and lifecycle instructions. Account for
other services owning the same links. A build declaration, an empty selection
or a successful prerequisite check supplies no runtime evidence.

Report the spec and revision reviewed, findings with file/line and requirement
references, tests actually run, and unresolved coverage or environment limits.
Separate unmet requirements and failing checks from optional improvements.
If runtime testing was excluded by the user, state that limitation in the verdict.
