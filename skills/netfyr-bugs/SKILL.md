---
name: netfyr-bugs
description: "Diagnose and fix a netfyr regression or incorrect behavior using a reproducing test and the spec requirement it violates."
---

# netfyr bug fixes

Use the [netfyr workflow](../netfyr/SKILL.md) for project conventions and
[SpecDoc access](../netfyr/references/specdoc.md) to find requirements and history.

## Reproduce and locate the requirement

Capture the reported input, observed result, and relevant environment. Build a
focused test that fails on the reported behavior before applying a fix. A build
failure or missing prerequisite does not demonstrate the reported bug.

For Linux network evidence use the network-diagnostics skill when installed.
Analyze an existing sos report before requesting fresh collection. Keep its
source and capture time, preserve guest evidence before rollback and collect
any missing state on the affected system and namespace. A diagnostic finding
guides reproduction. It cannot establish a violated requirement or a passing test.

For a known path or symbol, use scoped MCP `trace` or CLI `context trace`
and inspect the introducing diff. Use `neighbors` for dependencies and
supersession. For a behavior with no known anchor start with task context.
Check the owning namespace and merged Git sources. Pin the governing requirements
and use strict `context query` or MCP `context` before judging conformance.
Pass the same manifest to subsequent graph reads, including `get` for omitted
sections. Use `spec changes` only to investigate board revisions. If the graph
is unavailable, use source and Git history and record the coverage gap.

If no requirement covers the behavior, identify the specification gap and any
existing documented contract. Continue diagnosis without inventing a requirement
or silently changing the intended behavior.

## Fix and verify

Use `nm-tools --netfyr "$REPO" describe ID --json` to check the runner and
its effects. Use `core.rust` for isolated logic and crate APIs, `core.shell`
for the host shell suite and the [testvm workflow](../testvm/SKILL.md) for
live backend or engine acceptance. Never run the guest pytest command on the
host. Assert observable output or state. Check that the reproducer ran even
when the command exited successfully.

Fix the cause, rerun the regression test, and run the affected suite. Check that
the test fails with the correction removed when this has not already been
established by the reproduction. Keep the test with the fix.

For intermittent failures, preserve the failing evidence and test for shared
state, lifecycle races, and environmental dependence. A retry is not evidence
that the cause was fixed. Use repeated runs when needed to assess stability.

Commit descriptions name the violated requirement and explain the behavior
change. Follow the project's `Spec:` and, when applicable, `Fixes:` trailers.
An ordinary regression fix does not close a spec again. Only use
`specdoc spec trailers PATH --namespace netfyr/specs --complete` for a
core feature that this change actually completes.
Do not add a user-facing changelog entry for internal test or tooling changes.
