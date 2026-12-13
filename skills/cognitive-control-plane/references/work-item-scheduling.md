---
access:
  audience: model
  model_read: true
  model_write: true
  purpose: skill_reference
---
# Work-item Scheduling

Load only when a host actually manages a queue, leases, or fresh-session continuation. Ordinary conversation, a long task, or a user mentioning a ticket does not install a Scheduler.

The host's configured budget and state are authoritative. Do not apply this bundled profile's percentages to unrelated sessions or invent telemetry. For portable contracts use the [contract schema](../adapters/contract.schema.json); [the scheduler](../scripts/work-item-scheduler.js) implements the bundled decision rules. The scripts validate host decisions; this document grants no launch or write permission.

## Work Item Scheduler

The Scheduler is the host-side control process for durable work. It is not a
specialist skill and it is not the Runner. Normalize every accepted `issue`,
`request`, `transaction`, or `ticket` into one **work item**. A **run** is one
session attempt for that same item.

Before a run starts, the Scheduler must:

- confirm dependencies are terminal and accepted where required;
- acquire one live lease for the work item and recover only expired leases;
- resolve overlapping write ownership before dispatch;
- allocate a per-run budget; and
- create a self-contained run contract with its attempt number and any prior
  checkpoint.

The Runner may investigate, plan, execute, validate, and reflect within one
run. It must not claim another item, bypass a lease, or turn a checkpoint into
a new work item. The Scheduler writes the durable transition after reconciling
the run output.

Use these states:

```text
work item active: ready -> leased -> running -> validating
work item terminal: resolved | concluded | duplicate | blocked | escalated | cancelled
run: scheduled | leased | running | checkpointed | completed | expired | cancelled
```

`resolved` requires validation evidence. `concluded` requires evidence for a
no-change or diagnostic conclusion. `blocked` and `escalated` stop automatic
retry until an external dependency, permission, or decision changes. A
`transaction` also needs an idempotency key before a write-capable run.

## Budget And Continuation

Use the actual thresholds configured by the host. The bundled scheduler defaults below are a host profile, not a universal model context limit:

- at **40%**, persist a checkpoint containing completed evidence, artifacts,
  validation, next action, and residual risks;
- at **45%**, stop expanding scope and only finish the current atomic action,
  validate it, or prepare handoff;
- at **50%**, end the run. Do not rely on the session to finish naturally.

On interruption or lease expiry, reconcile the prior runner and its partial
effects before marking it expired. A running session can receive a checkpoint
request while leased. A live lease still blocks a successor. Once the run is
checkpointed or expired, resume from its saved checkpoint even if usage was
below the handoff threshold. It must not duplicate the item or discard the prior run's event
log. If normalized budget telemetry is unavailable, do not claim enforcement;
record the limitation and use a conservative checkpoint/handoff instead.

Completion criterion: a later session can continue the same work item from
explicit state, and no two live runs hold its lease.

## Fresh-Session Dispatch

The host may poll or receive a run-completion event, then run the deterministic
`scripts/work-item-scheduler.js` against the persisted work-item snapshot. Its
output is a decision, not an implicit process launch:

- `dispatch` starts the first fresh session for a ready item;
- `checkpoint` tells the active Runner to persist its handoff before it ends;
- `continue` is allowed only after the previous run is `checkpointed` or
  `expired`, and requires a new run id, a higher attempt number, and a durable
  checkpoint reference. Supply the previous `run.id`, positive `run.attempt`,
  and `run.checkpoint.written: true`. Include `run.checkpoint.ref` when available
  so the loop can compare it to the contract’s `resume_checkpoint_ref`.
  For older snapshots without a reference the host must verify the binding.
  Recover missing checkpoints or run identity before retrying;
- `verify`, `close`, `wait`, and `wait_for_human` never start a worker.

`scripts/work-item-loop.js` binds a `dispatch` or `continue` decision to a
validated portable contract and then invokes the adapter. It is dry-run by
default. With `--execute`, it starts a new `codex exec` or `opencode run`
process. It never uses native resume/continue flags, so a continuation is a
fresh session carrying explicit state rather than a hidden session dependency.

Completion criterion: an active old run cannot overlap a successor run, and a
new process can only start from an accepted scheduler decision and matching
contract.

## Programmatic Tool Calling Boundary

Programmatic Tool Calling (PTC) is an in-run optimization, not the durable
Scheduler. Use it inside one model execution for predictable, bounded tool
batches: repeated read calls, filtering, joining, aggregation, and mechanical
validation. Return a small structured candidate decision to the host.

Do not use PTC as the source of truth for leases, durable work-item state,
session launch, approvals, external writes, or a semantic decision that needs
fresh model judgment. The PTC runtime has no durable filesystem, network, or
process state; the host Scheduler must persist the event/result, evaluate the
deterministic policy, and explicitly launch or withhold a fresh Runner.

Completion criterion: every automatic session launch can be explained by
persisted state plus a deterministic scheduler decision, not by transient
in-run state.

## Optional stage tracking

Use a full installation. The host owns the state file, lease and authorization. Keep the existing work item, budget and run fields. Add a workflow only when durable stage tracking helps. A minimal state for inspecting progress is:

```json
{
  "work_item": {"id":"save","kind":"request"},
  "workflow": {
    "work_item_id":"save",
    "stages":[
      {"id":"api","acceptance":"Read the saved record"},
      {"id":"ui","needs":["api"],"acceptance":"Reload shows the same record"}
    ],
    "events":[]
  }
}
```

List prerequisites before dependents. Keep the definitions stable during replay. Run `node scripts/state-snapshot.js STATE.json` to inspect the current revision, results and next stage. To append an observed result, supply an additional EVENT.json path. Example first event:

```json
{"work_item_id":"save","revision":0,"id":"api-check-1","stage":"api","outcome":"passed","detail":"Read matched the stored record","artifact":"build-17","evidence":"reports/read-17.json"}
```

- Use a stable unique event id and the current revision. Exact replay is idempotent. Conflicting ids and stale revisions fail. Serialize host writes and dispatch against the same state. The CLI uses an exclusive sibling .lock and atomic replacement on a local file. After a crash confirm the writer has stopped and reconcile state before removing an abandoned lock.
- Map checks using [quality and recovery](quality-recovery.md). Both passing outcomes require artifact identity and evidence. The host verifies their contents and required reviews before accepting a result. Record the symptom and attempted method in detail for failed checks. Use ready after a blocked dependency clears. Use changed when an artifact or requirement changes, optionally with a revised acceptance string. This invalidates dependent results. For structural replanning preserve the prior log and explicitly reconcile evidence into a new plan.
- The scheduler reports workflow.next and workflow.action. Use the current skill catalog for the next action. Include relevant evidence and prior attempts in the runner brief. For dispatch or continuation through work-item-loop.js, set task.stage to the selected id, current revision and exact acceptance, e.g. {"id":"ui","revision":1,"acceptance":"Reload shows the same record"}. A stage transition within a run can use the same session. Checkpointing and fresh-session launch follow the run rules above.
- When all stages pass, verify the integrated outcome. Store the observed revision in run.verified_workflow_revision and fingerprint in run.verified_fingerprint alongside final evidence. Older snapshots require a fresh integrated check. See [runtime](runtime.md). Only this revision can close as resolved or concluded. A completed runner with remaining work needs host reconciliation. The host retains authority over the original scope and any required independent review.
