# Progress

## Done

- **Milestone 0: spec and data model**, approved 2026-12-16. See `docs/SPEC.md` and `docs/DATA_MODEL.md`.
- **Milestone 1: repo and config**, finished 2026-12-16. `GET /health`, readable logs with a request ID,
  and settings read from environment variables or `.env`.
- **Milestone 2: Postgres and migrations**, finished 2026-12-17. Postgres 18 in Docker (port 5433),
  `GET /ready`, the `repositories` and `issues` tables with their migrations, and code organized into
  `api`, `core`, `db`, `models` and `schemas`.

## In progress

**Milestone 3: models and schemas**
- [x] `triage_runs` table, with a snapshot of the issue
- [ ] Remaining tables (`run_steps`, `proposed_actions`, `audit_events`), each added when its feature needs it
- [ ] Request and response schemas, added with the first endpoints

**Milestone 4: read-only API** (started early, so each schema has an endpoint using it)
- [x] `GET /repositories`, through the new `services` layer
- [x] Clear error responses: `503` when the database is unavailable, `500` for bugs
- [x] `GET /repositories/{id}/issues`, with input checks and `404`

**Milestone 5: GitHub read tools** (done)
- [x] Read-only GitHub client that fetches one issue: 10-second time limit, clear errors, one log line per call
- [x] Save a fetched issue: inserts or updates, never duplicates, never goes backwards
- [x] `POST /repositories/{id}/issues/{number}/fetch`, with an optional read-only `GITHUB_TOKEN`
- [x] Retries: up to 3 attempts for timeouts, network errors and GitHub `5xx`; rate limits never retried
- [x] Recent commits and one commit's changed files, with size limits and no author details
- [x] Local copy of a repository (`.checkouts/`), cloned once and then kept up to date
- [x] Search code (`git grep`) and read file excerpts, with limits and no way out of the checkout
- [x] Agent tools: four read-only tools with checked arguments and size-limited results

**Milestone 6: agent loop** (done, apart from trying it with a real LLM)
- [x] LLM client: OpenRouter through the OpenAI SDK, 60-second limit, retries, one log line per call
- [x] `run_steps` table: each LLM and tool call of a run, in order
- [x] Run states enforced in code, safe when two workers race; the agent's answer is checked by `TriageResult`
- [x] Agent loop: tools until `submit_triage`, at most 8 LLM calls, bad answers sent back for correction
- [x] `POST /issues/{id}/triage-runs` and `GET /triage-runs/{id}`: runs the agent and shows every step
- [x] Startup marks abandoned runs as failed; shutdown closes connections

**Milestone 7: approval gate** (done, apart from trying it on real GitHub)
- [x] `proposed_actions` table; a completed run drafts pending actions in the same transaction; `GET /proposed-actions`
- [x] Approve and reject with `X-Approval-Key`; every run and action status change saved with an `audit_events` row in the same transaction; database triggers make audit rows insert-only and payloads frozen
- [x] `POST /proposed-actions/{id}/execute` adds approved labels, on the sandbox repository only (not yet tried on real GitHub)
- [x] The same endpoint posts an approved reply, exactly as approved (not yet tried on real GitHub)
- [x] Open a pull request that adds an approved fix plan as one Markdown file (not yet tried on real GitHub)
- [x] `GET /triage-runs/{id}/history`: the audit trail of one run, in time order, with who did what
- [x] Run or action ID on every log line; every failure logged with its cause before it is saved
- [x] An approved action is refused if the issue was edited after the run read it
- [x] Only `:free` models are accepted; `MAX_LLM_CALLS` is configurable
- [x] `POST /repositories` adds a repository, always read-only
- [x] Malformed or hostile LLM output can't break a run: bad JSON, characters Postgres can't store, invented tools or issue numbers, endless tool calls
- [x] `sandbox/`: the taskpad practice project with a planned bug, the five example issues, and `uv run pytest -m live` to try them with a real free model (not yet run: needs a key)
- [x] Triage runs in the background, one at a time: `POST` answers `202` at once, one unfinished run per issue, and stopping the app closes its runs
- [x] Every run first checks that the repository is public; otherwise nothing is sent to the LLM

**Milestone 8: eval** (built, not yet run with a real LLM)
- [x] `uv run python -m triage_agent.evaluate`: 40 labeled `httpx` issues, labels hidden from the model, continues after the daily limit

**Web interface** (added to the scope on 2026-12-20; tried with a scripted LLM and a pretend GitHub)
- [x] Desk: hand in an issue by its link, and see every issue with its drafts and what is switched off
- [x] Issue: follow the agent live, approve, reject and send drafts next to the evidence, read the history
- [x] Repositories: add one, get its issues, start a triage
- [x] `GET /triage-runs` (runs with their issue and drafts) and `GET /setup` (what is switched on)

**Pacing LLM calls** (2026-12-22)
- [x] Calls are spaced out, a busy model gets a pause, and a used-up daily limit stops calls at once
- [x] The last two calls of a run can only submit, and repeated tool calls are refused
- [x] Seven free models are asked in turn until one answers (2026-12-25)
- [x] First real triage: `files-community/Files` #19425, in 7 calls with `nvidia/nemotron-3.5-lightning:free`

**Trying a large repository: `microsoft/vscode`** (2026-12-24)
- [x] Four closed issues triaged: 3 of 4 categories right; the duplicate was called a bug
- [x] Path checks behave the same on Linux: Windows drive paths refused, overlong names no longer crash a run
- [x] Duplicates: the prompt says a bug and a feature request can be the same issue
- [x] Labels: only the category's name and `needs-info` are accepted
- [x] `search_code` can be limited to one folder or file
- [ ] The agent can invent a cause when the code already contains the fix; nothing tells it "already fixed" is an answer

## Next

Everything in the spec is built. What is left needs your accounts and keys:

1. Add `OPENROUTER_API_KEY` to `.env` and run `uv run pytest -m live`.
2. Set up the sandbox repository (`sandbox/README.md`) and carry out one action of each type.
3. Run the eval once a day until it has all 40 answers, then decide whether 70% is the right target.

Logs are added in every increment, not as a separate step. See Logging in the spec.

## Open questions

- Which free model is good enough to score in the eval? It uses the first in `LLM_MODELS`, now
  `nvidia/nemotron-3.5-lightning:free`. `z-ai/glm-5.3:free` was too busy on 2026-12-21 and 2026-12-25.
