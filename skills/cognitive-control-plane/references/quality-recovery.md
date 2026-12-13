# Quality and recovery

Check the requested outcome on the current artifact. Select relevant checks for scope, correctness, integration, regression and visible behavior. For UI interactions inspect the actual result when possible. A build only establishes buildability. Apply [independent review](reviewer-enforcement.md) when required.

| Outcome | Next action |
| --- | --- |
| passed | Advance with evidence tied to the tested version. |
| passed_with_findings | Carry forward nonblocking findings with evidence. Keep optional changes outside the current task. |
| rejected | Identify the failing criterion, concrete evidence, impact and correction. Repair within scope and recheck affected behavior. |
| unverified | Obtain the missing observation. Diagnose tool or environment failures separately from product defects. |
| blocked | Record the indispensable dependency and resume condition. Continue independent work. |

Compare repeated failures by stage, symptom, attempted method and evidence. Before retrying a write, inspect partial effects and reconcile any transaction key. If the same attempt yielded no new evidence, test a competing explanation, change method, or split out the smallest failing case. A transient retry needs a reason to expect change and a bounded stopping condition. Resume the original objective after the fix.

A handoff should identify the latest artifact and evidence, unresolved findings, previous failed approaches and the first useful check. Preserve authorization and outstanding independent review requirements. Report completed actions separately from planned actions.
