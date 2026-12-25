# Issue Desk

![The desk in Issue Desk: a box for a GitHub issue link and a button to triage it](docs/screenshot.png)

An agent that does the groundwork on new GitHub issues. It decides whether an issue is a bug, feature,
question or duplicate, looks through the code and recent commits, and drafts labels, a reply and a fix
plan. A person approves or rejects each draft. Nothing on GitHub changes without that approval, and the
agent never merges.

It runs on your own computer and uses only free LLMs.

## How it works

```mermaid
flowchart LR
    you(["You, in the browser"])

    subgraph local["Your computer"]
        app["Web page and API<br/>FastAPI"]
        agent["Triage agent<br/>read-only tools"]
        sender["Sender<br/>approved drafts only"]
        db[("PostgreSQL<br/>runs, drafts, history")]
    end

    llm["OpenRouter<br/>free LLMs"]
    github["GitHub<br/>public repositories"]
    sandbox["GitHub<br/>sandbox repository"]

    you -->|"triage, approve, send"| app
    app -->|"start a run"| agent
    app -->|"send a draft"| sender
    app <-->|"issues, decisions"| db
    agent -->|"steps, drafts"| db
    agent <-->|"prompts, tool calls"| llm
    github -->|"issues"| app
    github -->|"code, commits"| agent
    sender ==>|"labels, reply, fix-plan PR"| sandbox
```

The agent can only read from GitHub and save drafts. Only the sender changes GitHub, with its own token,
and it sends a draft only after you approve it.

## Set up

You need [uv](https://docs.astral.sh/uv/), Docker and Git.

```
cp .env.example .env
docker compose up -d --wait
uv run alembic upgrade head
uv run uvicorn triage_agent.main:app
```

Open <http://127.0.0.1:8000>. There is no login, so don't make the port reachable from other computers.

`.env.example` explains every setting. What you need depends on how far you want to go:

| To do this | Set |
|---|---|
| Read issues | nothing more |
| Triage | `OPENROUTER_API_KEY` |
| Approve or reject drafts | `APPROVAL_KEY` |
| Carry out approved drafts | `SANDBOX_REPOSITORY` and `SANDBOX_GITHUB_TOKEN`; see [sandbox/README.md](sandbox/README.md) |

Restart the app after changing `.env`.

The agent pauses between LLM calls. When a free model is busy it asks the next one in `LLM_MODELS`, and
the run fails only when none of them answers. If that happens often, choose other models.

## Triage an issue

1. Paste a link to a public GitHub issue on the desk and choose **Triage issue**.
2. Follow the agent while it works. Runs happen one at a time and can take a few minutes.
3. Read each draft next to the evidence, then approve or reject it. The page asks for your
   `APPROVAL_KEY`.
4. Send an approved draft to GitHub. This only works for the sandbox repository.

**Repositories** lists the issues you have copied from GitHub, and **History**, under each issue, shows
who did what.

## Use the API instead

Everything above is also in the API, at <http://127.0.0.1:8000/docs>:

1. `POST /repositories` with `{"owner": "encode", "name": "httpx"}`
2. `POST /repositories/{repository_id}/issues/{number}/fetch` copies an issue from GitHub.
3. `POST /issues/{issue_id}/triage-runs` starts the agent and returns a run `id` straight away. Runs
   happen one at a time and can take a few minutes: repeat `GET /triage-runs/{run_id}` until its
   `status` is `completed` or `failed`.
4. `POST /proposed-actions/{action_id}/approve` or `/reject`, with your key in `X-Approval-Key`.
5. `POST /proposed-actions/{action_id}/execute` carries out an approved action on the sandbox repository.

Use the `id` returned by each step in the next one. An issue's `id` is not the same as its GitHub number.

## Find out what happened

`GET /triage-runs/{run_id}/history` shows one run from start to finish: what the agent did, who decided
what, and why anything failed.

For technical details, search the logs. Every line carries a request ID and the run or action it is about:

```
2026-12-19 03:24:07,683 ERROR   [85cd00b3] [run=15] triage_agent.services.triage: triage failed: ...
```

Searching for `run=15` gives that run's whole story, and `85cd00b3` gives the request that started it.

## Test

```
uv run pytest                                # everything except the real LLM; needs Docker running
uv run pytest -m live                        # the five example issues with a real free model
uv run python -m triage_agent.evaluate       # score the agent on 40 labeled httpx issues
```

The last two need `OPENROUTER_API_KEY` and share the free limit of about 50 LLM calls a day. The live test
uses up to 40 of them. The evaluation takes about a week: run it once a day and it continues where it
stopped.

## More

- [docs/SPEC.md](docs/SPEC.md): what it should do, and why it is built this way
- [docs/DATA_MODEL.md](docs/DATA_MODEL.md): the database tables
- [PROGRESS.md](PROGRESS.md): what is done
