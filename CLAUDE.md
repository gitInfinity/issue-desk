# Triage Agent

An agent that triages GitHub issues. It classifies each one as a bug, feature, question or duplicate,
searches the code and recent diffs, then drafts labels, a reply and a fix plan. It only reads by default:
a person must approve anything that changes GitHub, and it never merges. Every decision, tool call and
approval is stored in Postgres.

Built with FastAPI, SQLAlchemy and a plain Python agent loop, using only free LLMs through OpenRouter.
See `docs/SPEC.md` for the full spec, `docs/DATA_MODEL.md` for the tables and `PROGRESS.md` for what is
done so far.

Follow every rule in the lessons file:

@docs/LESSONS.md

When something goes wrong, or the user corrects you, add the lesson to `docs/LESSONS.md` right away and
tell the user. Write it as one short rule that says what to do, not a report of what happened. Update an
existing rule instead of adding a similar one.
