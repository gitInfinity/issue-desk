"""Measure the agent on real, already labeled issues: uv run python -m triage_agent.evaluate

Read-only, and separate from the database. Free models allow about 50 requests a day, so this takes
several days: every answer is saved at once, and running it again continues where it stopped.
"""

import argparse
import json
import logging
from collections import Counter
from collections.abc import Callable
from pathlib import Path

from triage_agent.agent.loop import AgentGaveUp, triage
from triage_agent.agent.tools import ToolBox
from triage_agent.clients.git import Checkout, GitError, update_checkout
from triage_agent.clients.github import GitHubClient, GitHubError, GitHubLabeledIssue
from triage_agent.clients.llm import LLMClient, LLMError, LLMRateLimited
from triage_agent.core.config import Settings
from triage_agent.core.logging_config import error_chain, log_work, setup_logging
from triage_agent.services.triage import MAX_EARLIER_ISSUES

logger = logging.getLogger(__name__)

OWNER, NAME = "encode", "httpx"
CATEGORIES = {"bug": "bug", "enhancement": "feature", "question": "question"}
ALL_CATEGORIES = ("bug", "feature", "question", "duplicate")
TARGET = 0.7  # From the spec.
MAX_OUTAGES = 3  # Stop when the LLM or GitHub keeps failing.


def category_of(labels: list[str]) -> str | None:
    """What the maintainers decided. None if they didn't, or if their labels disagree."""
    if "duplicate" in labels:
        return "duplicate"  # The same rule as the agent: duplicate wins.
    found = {CATEGORIES[label] for label in labels if label in CATEGORIES}
    return found.pop() if len(found) == 1 else None


def pick_issues(issues: list[GitHubLabeledIssue], per_category: int) -> list[tuple[int, str]]:
    """The newest issues of each category, always the same ones, taking turns.

    Taking turns means a half-finished eval has still tried every category.
    """
    newest_first = sorted(issues, key=lambda issue: issue.number, reverse=True)
    columns = [
        [i.number for i in newest_first if category_of(i.labels) == category][:per_category]
        for category in ALL_CATEGORIES
    ]
    return [
        (column[row], category)
        for row in range(per_category)
        for category, column in zip(ALL_CATEGORIES, columns, strict=True)
        if row < len(column)
    ]


def load_issues(github: GitHubClient, cache: Path) -> list[GitHubLabeledIssue]:
    """Every issue, from GitHub the first time and from disk afterwards."""
    if not cache.exists():
        issues = github.list_labeled_issues(OWNER, NAME)
        cache.parent.mkdir(parents=True, exist_ok=True)
        cache.write_text(json.dumps([i.model_dump(mode="json") for i in issues]), encoding="utf-8")
    rows = json.loads(cache.read_text(encoding="utf-8"))
    return [GitHubLabeledIssue.model_validate(row) for row in rows]


def load_results(path: Path, model: str) -> list[dict]:
    """Earlier answers from this model. Another model's answers must not be mixed in."""
    if not path.exists():
        return []
    rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    return [row for row in rows if row["model"] == model]


def run(
    llm: LLMClient,
    github: GitHubClient,
    checkout: Checkout,
    issues: list[GitHubLabeledIssue],
    picked: list[tuple[int, str]],
    results_path: Path,
    max_llm_calls: int,
) -> None:
    """Triage every picked issue that has no answer yet. Stops early at the rate limit."""
    by_number = {issue.number: issue for issue in issues}
    done = {row["number"] for row in load_results(results_path, llm.model)}
    outages = 0
    for number, expected in picked:
        if number in done:
            continue
        with log_work(f"eval={number}"):
            try:
                row = triage_one(llm, github, checkout, by_number, number, max_llm_calls)
            except LLMRateLimited:
                logger.warning("stopped at the LLM's rate limit; run this again later to continue")
                return
            except (LLMError, GitHubError, GitError) as error:
                # Not the model's answer, so not counted as wrong. It is tried again next time.
                logger.error("issue skipped: %s", error_chain(error))
                outages += 1
                if outages == MAX_OUTAGES:
                    logger.error("stopped after %s failures; run this again later", outages)
                    return
                continue
            row = {"number": number, "expected": expected, "model": llm.model} | row
            with results_path.open("a", encoding="utf-8") as file:
                file.write(json.dumps(row) + "\n")
            logger.info("expected=%s got=%s", expected, row["got"])


def triage_one(llm, github, checkout, by_number, number, max_llm_calls) -> dict:
    """One answer. The model sees what it would see in the app: never the labels."""
    issue = by_number[number]
    earlier = sorted((n for n in by_number if n < number), reverse=True)[:MAX_EARLIER_ISSUES]
    steps: list[dict] = []
    row = {"commit_sha": checkout.commit_sha, "got": None, "error": None, "steps": steps}
    try:
        result = triage(
            llm,
            ToolBox(github=github, owner=OWNER, name=NAME, checkout=checkout.path),
            repository=f"{OWNER}/{NAME}",
            title=issue.title,
            body=issue.body,
            other_issues=[(n, by_number[n].title) for n in earlier],
            record=lambda **step: steps.append(step),
            max_llm_calls=max_llm_calls,
        )
    except AgentGaveUp as error:  # The model's own failure, so it counts as a wrong answer.
        return row | {"error": str(error)}
    return row | {"got": result.category, "confidence": result.confidence}


def report(results: list[dict], total: int) -> str:
    """A short table: how often the agent agreed with the maintainers, per category."""
    if not results:
        return "No answers yet."
    right = Counter(r["expected"] for r in results if r["got"] == r["expected"])
    tried = Counter(r["expected"] for r in results)
    lines = [f"{'category':<10} right  most common mistake"]
    for category in ALL_CATEGORIES:
        wrong = Counter(
            r["got"] or "gave up"
            for r in results
            if r["expected"] == category and r["got"] != category
        )
        mistake = f"{wrong.most_common(1)[0][0]} ({wrong.most_common(1)[0][1]})" if wrong else "-"
        lines.append(f"{category:<10} {right[category]:>2}/{tried[category]:<2}  {mistake}")
    accuracy = right.total() / len(results)
    lines.append(
        f"\n{accuracy:.0%} right on {len(results)} of {total} issues (target {TARGET:.0%})"
    )
    if len(results) < total:
        lines.append("Not finished: run it again to continue.")
    return "\n".join(lines)


def main(argv: list[str] | None = None, print_: Callable[[str], None] = print) -> None:
    parser = argparse.ArgumentParser(prog="python -m triage_agent.evaluate", description=__doc__)
    parser.add_argument("--per-category", type=int, default=10)
    parser.add_argument("--report", action="store_true", help="show the score so far, call no LLM")
    parser.add_argument("--folder", type=Path, default=Path(".eval"), help="where results are kept")
    args = parser.parse_args(argv)

    settings = Settings()
    setup_logging(settings.log_level)
    token = settings.github_token.get_secret_value() if settings.github_token else None
    github = GitHubClient(token=token)
    issues = load_issues(github, args.folder / "issues.json")
    picked = pick_issues(issues, args.per_category)
    model = settings.llm_models[0]  # Only one, so the score says something about it.
    results_path = args.folder / "results.jsonl"
    if not args.report:
        if settings.openrouter_api_key is None:
            raise SystemExit("set OPENROUTER_API_KEY in .env first")
        llm = LLMClient(
            settings.openrouter_api_key.get_secret_value(),
            [model],
            max_retries=2,  # There is no other model to ask, so wait for this one.
            seconds_between_calls=settings.llm_seconds_between_calls,
        )
        checkout = update_checkout(settings.checkout_dir, OWNER, NAME)
        run(llm, github, checkout, issues, picked, results_path, settings.max_llm_calls)
    numbers = {number for number, _ in picked}
    results = [r for r in load_results(results_path, model) if r["number"] in numbers]
    print_(report(results, total=len(picked)))


if __name__ == "__main__":
    main()
