# Sandbox: taskpad

`project/` is a tiny to-do list for the terminal, with one bug put there on purpose. The triage agent
practises on it, and it is the only repository the agent may ever change. `issues.json` holds the five
example issues from [the spec](../docs/SPEC.md), with the answer we expect for each.

The tests build it locally, so you only need the steps below to try the agent on real GitHub.

1. Build it as a separate Git repository with a short history, in which the second commit adds the bug:

   ```
   uv run python sandbox/build.py ../taskpad
   ```

2. Create an empty **public** repository named `taskpad` on GitHub and push the folder to it.
3. Open the five issues from `issues.json` by hand, in order, so "It crashes" comes last.
4. Create a fine-grained token for that repository only, with read and write access to Issues,
   Contents and Pull requests. Put it in `.env` with the repository's name (see `.env.example`).
5. Add it with `POST /repositories`, then allow changes. This is a separate step, and only possible in
   the database, so nobody can switch it on through the API:

   ```
   docker compose exec db psql -U triage -d triage -c "UPDATE repositories SET actions_allowed = true WHERE name = 'taskpad'"
   ```
