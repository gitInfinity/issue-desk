# Lessons

- Use the simplest tool that does the job. Explain any new tool and ask before adding it.
- Run Python with `uv run python`, never plain `python`, so it uses the project's environment.
- Read each generated migration before applying it.
- In log tests, check only our own log lines, not those from libraries.
- Prove that a safety test works: break the protection on purpose and confirm the test fails.
- When tests are meant to fail, say so in the write-up and explain why.
- If tests replace a component with a stand-in, add at least one test that uses the real one, because a stand-in can hide a broken integration.
- In test helpers, take every field only as an override (`defaults | changes`), never also as a separate argument, so any field can be overridden.
- When testing for stale data, keep a reference to the earlier object, or the test can't see the problem.
- If a test may swap a fake's behaviour later, have the fake look it up on each call.
- Make path checks behave the same on every OS, because Linux treats `C:/` as a folder name and raises on names that are too long, which tests written on another OS missed.
- Check the error message, not just its type, so a test cannot pass for the wrong reason.
- Never monkeypatch `app.state` (it keeps values outside `__dict__`); use the `app_state` fixture.
- Call every new outside endpoint once for real (read-only) before trusting a fake of it, and make the fake behave like the real one.
- Run each changed test file on its own as well as in the full suite, because an earlier file can hide missing setup.
- Before building a screen or feature, agree on how much of the workflow it covers, because a part was built when the whole was wanted.
- Run the tests with `.env` filled in too, because tests that passed without keys were loading the real ones.
- Before relying on a free model, have it finish one real issue, because one that calls tools correctly may still never submit an answer.
- When a free model answers 429, read the error body before blaming our limit, because it is usually the
  model's shared pool that is full, and another model will answer.
- Files use LF. Git's "LF will be replaced by CRLF" warning is normal here (autocrlf), so don't convert line endings.
- Try every change to a tool or the prompt on one real issue before calling it done, because the free model sent an optional `null` argument as the text "None" and guessed paths, which fakes can't show.
