# AGENTS.md

## Code Review Rules

Review what the pull request changes, including its effect on existing callers. Read the surrounding code before reporting a problem: the callers, the module the change lives in, and any similar code elsewhere in the repo.

A review answers two questions, and both count:

1. Is the change correct and safe?
2. Is it the right design, or does it only make the symptom go away?

CLAUDE.md holds the project's code style. A change that breaks one of its rules is a finding.

### Severity

- **P0:** Must not merge. Exploitable security hole, data loss or corruption, leaked secret, or an outage in a main flow.
- **P1:** Fix before merge. A bug that realistic input can trigger, a missing permission check, or a design problem as defined under "Design and architecture".
- Do not report anything below P1.

### Design and architecture

The goal is a clean design that solves the problem at its source. Flag a change as P1 when any of these holds, and name the concrete cost (which bug it leaves open, which next change it makes harder):

- **Symptom patch.** The change handles one failing case where the cause still exists: a special case for one input, a guard or `try/except` around a call that should not have failed, a retry or sleep that hides a race, a value corrected after it was computed wrong. Trace the problem back to where it starts. If the same cause can still produce the bug through another path, say which path.
- **Wrong place.** Logic sits in a module that does not own it: parsing in an endpoint, storage details in the UI layer, one feature reaching into another's internals. Each module has one job and is used through its public functions.
- **Duplication.** The change copies logic that already exists, or adds a second way to do something the repo already does. Code shared by two features moves to a common module; one feature does not import from the other.
- **Scattered knowledge.** One rule or format is now encoded in several places that must be changed together (the same field list, the same string format, the same state check). It needs one source of truth.
- **Incomplete change.** The fix covers the reported case but not its siblings: the other input forms, the other callers, the other endpoint with the same pattern. Check them and list the ones that are missed.
- **Unneeded complexity.** A layer, option, flag, or abstraction with one user and no stated need; framework indirection where plain code would do; a parameter that only exists to switch between two behaviours that should be two functions.
- **Unclear state.** New state without a clear owner, or two copies of the same state that can disagree. Invalid states should be impossible to build, not checked for afterwards.

Do not flag a design only because you would have written it differently. A design finding needs a concrete cost and a better structure that you can describe.

When the root cause lies in code the pull request did not touch, report it anyway, once, and say that the right fix is there.

### Security and data

- Every new or changed endpoint, job, or query that touches user data must check that the caller may access that specific record. Being signed in is not enough. Endpoints documented as public are exempt.
- Untrusted input must not reach shell commands, file paths, HTML, queries, or outbound URLs without parameterization, escaping, or an allowlist. Text from a model or a transcript is untrusted input.
- Secrets, tokens, and personal data must not appear in code, logs, error messages, or analytics. Log an internal ID instead. Obviously fake test values are fine.

### Correctness

- Failures must not be reported as success. Flag swallowed errors and missing `await`s that hide a failed operation. Deliberate best-effort work is fine if a comment explains it.
- Operations that can be retried or run concurrently must not apply their effect twice.
- Related writes that must succeed together need one transaction or a recovery path. A failure halfway must not leave data that looks complete.

### Compatibility

Nothing is published yet, so there are no outside consumers to protect. Do not ask for backward-compatibility shims, deprecated aliases, or migration steps. Flag the opposite: old and new forms kept side by side, or dead code left behind after a change. The change should update every user of the old form in the same pull request.

### Tests

- Treat missing tests as P1 when a change affects authorization, stored data, or deletion, or fixes a bug without a regression test.
- A regression test should fail because of the root cause, not only for the one reported input.
- Flag tests that were deleted, skipped, or weakened to make the change pass, unless the behavior was intentionally removed.

### Writing findings

- Give the file and line, the input or state that triggers the problem, the impact, and the fix.
- Propose the fix that removes the cause. If that is much larger than the pull request, give both: the root fix, and the smallest safe step for now, and say what the small step leaves open.
- Report each root cause once. If something depends on an assumption you could not verify, say so.
- Do not comment on formatting, lint, naming, or personal style. Do not report unrelated problems that existed before this pull request.
- If there are no P0 or P1 issues, say so. Do not invent findings.
