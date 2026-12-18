# Issue Desk

Triages GitHub issues and drafts labels, a reply and a fix plan for a person to approve.

## Checks

Run these before calling a change done. The tests need Postgres.

- `docker compose up -d --wait`
- `uv run pytest`
- `uv run ruff check .`
- `uv run ruff format --check .`

## Limits to preserve

- Never give the agent loop a write tool. Issue text is untrusted and could manipulate the model.
- Change GitHub only through an approved action, and only on the sandbox repository. Never add merging.
- Use only free OpenRouter models, and send them only public data, because some keep or train on prompts.
- Never log secrets, request bodies, prompts or issue text. Prompts and tool results belong in `run_steps`.

Read `docs/SPEC.md` before changing behavior, `docs/DATA_MODEL.md` before changing tables, and
`PROGRESS.md` for current status.

## Lessons

@docs/LESSONS.md

When something goes wrong, or the user corrects you, update `docs/LESSONS.md` right away and tell the
user. Write one short rule with its reason, not a report. Update a similar rule instead of adding
another, and remove rules that a tool or test now enforces.
