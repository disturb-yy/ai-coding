# Information routing

Follow project conventions and requested output formats. When passing work to another stage, distinguish required product copy from implementation notes.

| Reader | What to keep | Where |
| --- | --- | --- |
| Product user | Actions, state, consequences, unusual input rules, error recovery and material data limitations | At the decision or control, with accessible labels and feedback |
| Code maintainer | A surprising invariant, compatibility constraint or reason a simpler alternative would break behavior | Near the affected code or in required API documentation |
| Future contributor | A confirmed decision that spans components or could be lost during later changes | Existing feature doc or decision record, otherwise a scoped shadow document |

Keep temporary exploration in the session. Discard filler, decorative headings and explanations that repeat a control or statement. Preserve user-supplied wording unless revision is in scope. Keep evidence and unresolved checks in the delivery report or requested handoff.

## When to persist a decision

1. Respect read-only, file and output boundaries. Skip routine edits and disposable prototypes unless documentation is requested. If a material decision cannot be saved within scope, mention it briefly in the handoff.
2. Check the project documentation index and relevant feature notes. Update the authoritative entry in place. Link to it from other notes only when useful.
3. Create a shadow document only when a future change could plausibly violate a confirmed constraint, existing docs lack a suitable home and writing is in scope. Follow the project layout, for example `docs/<project>/shadow/<feature>.md`. Group by feature. Avoid per-component sidecars.
4. Record the decision, its reason, affected behavior and a way to check it. Link to stable source paths where helpful. Exclude secrets, transcripts, discarded drafts and speculative requirements.
5. On later edits, compare relevant notes with current requirements and implementation. Replace superseded guidance and fix affected links. Flag unresolved discrepancies. Avoid copying the same rule across documents.

## Delivery check

For each added subtitle, tooltip, helper line or comment, identify what would be lost without it. Remove redundant text within scope. Confirm required warnings are visible before the action, controls remain identifiable, and any updated note matches the delivered behavior.

Example: omit “Manage your strategies” below “Strategy management”. If deletion keeps historical runs, tell the user in the confirmation dialog. Record the retention constraint and its reason once in the feature docs. A comment beside a deletion query is useful only if it explains a subtle dependency.
