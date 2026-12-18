import subprocess

import pytest

from triage_agent.services.code_search import (
    MAX_LINES,
    MAX_MATCHES,
    read_file,
    search_code,
)


@pytest.fixture
def checkout(tmp_path):
    repo = tmp_path / "repo"
    (repo / "taskpad").mkdir(parents=True)
    (repo / "taskpad" / "filters.py").write_text(
        "def due_by(tasks, day):\n    return [t for t in tasks if t.due < day]\n"
    )
    (repo / "README.md").write_text("Run: taskpad list --due-by 2026-01-01\n")
    (repo / "big.py").write_text("".join(f"line {n}\n" for n in range(1, 501)))
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    subprocess.run(["git", "add", "."], cwd=repo, check=True)
    return repo


def test_search_finds_matching_lines_in_tracked_files(checkout):
    matches = search_code(checkout, "due_by")

    assert [(m.path, m.line) for m in matches] == [("taskpad/filters.py", 1)]
    assert matches[0].text == "def due_by(tasks, day):"


def test_search_ignores_case_and_treats_the_query_as_plain_text(checkout):
    assert [m.path for m in search_code(checkout, "DUE-BY")] == ["README.md"]
    assert search_code(checkout, "t.due < day")  # "." and "<" are not special.
    assert search_code(checkout, "(.*)") == []  # Would match everything as a pattern.


def test_search_with_no_matches_gives_an_empty_list(checkout):
    assert search_code(checkout, "no such text anywhere") == []


def test_search_results_are_limited_per_file_and_in_total(checkout):
    for n in range(10):
        (checkout / f"copy{n}.py").write_text("".join(f"line {i}\n" for i in range(20)))
    subprocess.run(["git", "add", "."], cwd=checkout, check=True)

    matches = search_code(checkout, "line")

    assert len(matches) == MAX_MATCHES
    assert max(sum(m.path == p for m in matches) for p in {m.path for m in matches}) == 5


@pytest.mark.parametrize("query", ["", "x" * 201])
def test_search_query_length_is_checked(checkout, query):
    with pytest.raises(ValueError):
        search_code(checkout, query)


def test_read_file_returns_numbered_lines(checkout):
    excerpt = read_file(checkout, "taskpad/filters.py")

    assert excerpt.total_lines == 2
    assert excerpt.text == (
        "1: def due_by(tasks, day):\n2:     return [t for t in tasks if t.due < day]"
    )


def test_read_file_returns_a_limited_range(checkout):
    excerpt = read_file(checkout, "big.py", start=10, end=1000)

    assert (excerpt.start, excerpt.end, excerpt.total_lines) == (10, 10 + MAX_LINES - 1, 500)
    assert excerpt.text.splitlines()[0] == "10: line 10"


@pytest.mark.parametrize(
    ("path", "reason"),
    [
        ("../outside.txt", "outside the code"),
        ("/etc/passwd", "outside the code"),
        ("C:/Windows/win.ini", "outside the code"),
        (".git/config", "outside the code"),
        ("taskpad", "no such file"),
        ("missing.py", "no such file"),
    ],
)
def test_read_file_refuses_paths_outside_the_code(checkout, path, reason):
    (checkout.parent / "outside.txt").write_text("secret")

    with pytest.raises(ValueError, match=reason):
        read_file(checkout, path)
