# Rough data model (v1)

Status: approved 2026-12-16. Column types and indexes are settled in each migration.

```mermaid
erDiagram
    repositories ||--o{ issues : has
    issues ||--o{ triage_runs : "is triaged by"
    triage_runs ||--o{ run_steps : records
    triage_runs ||--o{ proposed_actions : drafts
    triage_runs ||--o{ audit_events : "is logged in"
    proposed_actions ||--o{ audit_events : "is logged in"
```

| Table | One row is | Main columns | Key constraint |
|---|---|---|---|
| `repositories` | A repo we may triage | owner, name, `actions_allowed` (default false) | Unique owner + name |
| `issues` | Our latest copy of a GitHub issue | repository, number, title, body, state, GitHub update time, fetch time | Unique repository + number |
| `triage_runs` | One attempt to triage an issue | issue, status, issue snapshot, commit SHA, model, category, confidence, duplicate-of number, reasoning, error, timestamps | Category required when completed |
| `run_steps` | One LLM call or tool call | run, sequence number, kind, name, input, output, error, token counts, duration | Unique run + sequence number |
| `proposed_actions` | One drafted change | run, type, payload, status, decided by/at, result URL, error | Status must be a known value |
| `audit_events` | One thing that happened | run, action (optional), actor, event type, old status, new status, details, time | Insert only |

Action types: `add_labels`, `post_reply`, `open_fix_plan_pr`.

## Run status

```mermaid
stateDiagram-v2
    [*] --> queued
    queued --> running
    running --> completed
    running --> failed
    queued --> failed
    completed --> [*]
    failed --> [*]
```

`queued --> failed` was added on 2026-12-19: a run abandoned before it started, for example
because the app restarted, must be closed too.

## Action status (the approval gate)

```mermaid
stateDiagram-v2
    [*] --> pending
    pending --> approved
    pending --> rejected
    approved --> executing
    executing --> succeeded
    executing --> failed
    rejected --> [*]
    succeeded --> [*]
    failed --> [*]
```

There is no path from `pending` to `executing`, so unapproved work cannot run.

## Choices worth questioning

- **A run keeps its own snapshot of the issue.** The `issues` row changes when someone edits the issue
  on GitHub. Without a snapshot, we couldn't tell what the agent actually saw.
- **A payload is frozen once drafted.** Approval covers that exact content. A different reply means a
  new proposed action, not an edit to an approved one.
- **`run_steps` and `audit_events` are separate.** Steps explain how the agent reached its answer. Audit
  events show who changed what state. Each status change and its audit event are saved in one
  transaction, so neither can exist without the other.
- **Payloads, inputs and outputs are JSON; statuses and categories are real columns.** JSON suits data
  whose shape varies. Anything we filter on or constrain gets a column.
- **A failed action is final.** Retrying means a new proposal and a new approval.

## Enforced by the database

- `audit_events` rows can't be updated or deleted: a trigger refuses it.
- A proposed action's `payload` can't change once drafted: a trigger refuses it.
- An issue has at most one unfinished (`queued` or `running`) run.
- An action that isn't `pending` must record who decided and when.

Who may approve (v1): anyone holding the single `APPROVAL_KEY` from `.env`, recorded under
`APPROVER_NAME`. One shared key can't tell people apart; the grown-up version gives each person
their own login.

## Not stored as a change of status

- An action refused before it starts (repository not allowed, or the issue was edited since the run)
  stays `approved`. Only the logs record the refusal.
- If opening a pull request fails halfway, the action's error names the branch that was left behind.

## If the app stops while an action is `executing`

We can't know whether GitHub received the change, so we never retry it. At the next start the action
becomes `failed`, with a note to check the issue on GitHub. Timeouts and GitHub `5xx` answers are
treated the same way. Trying again takes a new proposal and a new approval.
