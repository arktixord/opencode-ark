---
name: systematic-debugging
description: "Use for any bug with an unclear cause — BEFORE fix attempts, and again whenever a fix attempt has failed once. Reproduce → isolate one variable at a time → prove the root cause → minimal fix with a failing-first regression test. For bugs inside a running task the lead dispatches mike, the debugging engineer. Trigger it even when the bug looks obvious or a first fix seems to work — cheap structure now prevents recurring bugs later."
---

# Systematic debugging

Core law: **no fix before a proven root cause.** A fix that works without an
explanation is a coincidence, not a fix — it will come back with interest.

## The loop

1. **Reproduce.** A script or a test that triggers the bug on demand.
   Intermittent → collect the conditions (input, state, timing, environment).
   No reproduction after honest attempts → `NEEDS_INPUT` to the lead with what
   you tried and what you need (logs, access, exact user actions).
2. **Isolate.** One hypothesis at a time; one changed variable per probe.
   Tools: bisect (commits or inputs), minimal input shrink, instrumentation
   (temporary logging — remove it before the fix lands), runtime inspection.
3. **Root cause, not symptom.** Build the cause chain: why → why → why until
   you reach a statement that, if it had been true differently, the bug could
   not have happened. **Prove it**: there must be a probe that turns the bug
   on and off. "Disappears when I change X" is causality; "I rewrote it and
   it works" is not.
4. **Fix minimally + regression test first.** Write the failing test that
   encodes the cause, watch it fail, apply the smallest fix, watch it pass
   (AGENTS.md §3, QA.md QA.4). No drive-by refactors of the buggy area.
5. **Check the surroundings.** Who else hits the same cause (callers of the
   changed code)? Run the affected test set, not just the new test.
6. **Report** (and commit) the cause chain, not just the diff:
```
Cause: <chain of why>
Evidence: repro output before → after the fix
Fix: <what changed and why this is the root cause>
Test: <name> — failed before the fix, passes after
Risks: <what the fix could affect>
```

## Escalation

- 3 failed hypotheses → stop, report what was ruled out, hand upward
  (agent → tech lead → orchestrator; debugging passes through mike).
- The cause is outside the repo (environment, external service, missing data)
  → report; do not patch around an external cause silently.

## Rationalizations (reject)

| Excuse | Reality |
| --- | --- |
| "The fix is obvious, no need to reproduce" | Obvious fixes fix obvious bugs — this one wasn't |
| "I'll add logging and fix it in one pass" | One variable per probe; mixing probe and fix destroys the evidence |
| "It's fixed, the test passes" | Which test? A failing-first regression test is the proof |
| "Root cause is probably upstream" | Prove it with a probe, or mark it a hypothesis |
