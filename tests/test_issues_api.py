from datetime import UTC, datetime

import pytest
from sqlalchemy import insert

from triage_agent.models import Issue, Repository

pytestmark = pytest.mark.integration


def add_repository(db, name="httpx"):
    statement = insert(Repository).values(owner="encode", name=name).returning(Repository.id)
    return db.execute(statement).scalar_one()


def add_issue(db, repository_id, number, state="open"):
    db.execute(
        insert(Issue).values(
            repository_id=repository_id,
            number=number,
            title=f"Issue {number}",
            state=state,
            github_updated_at=datetime(2026, 12, 1, tzinfo=UTC),
        )
    )


def numbers(response):
    return [issue["number"] for issue in response.json()]


def test_unknown_repository_gives_404(client):
    response = client.get("/repositories/999999/issues")

    assert response.status_code == 404
    assert response.json() == {"detail": "Repository not found."}


def test_repository_without_issues_gives_an_empty_list(client, db):
    response = client.get(f"/repositories/{add_repository(db)}/issues")

    assert response.status_code == 200
    assert response.json() == []


def test_newest_issues_come_first_and_other_repositories_are_left_out(client, db):
    httpx, starlette = add_repository(db, "httpx"), add_repository(db, "starlette")
    for number in (1, 3, 2):
        add_issue(db, httpx, number)
    add_issue(db, starlette, 4)

    response = client.get(f"/repositories/{httpx}/issues")

    assert numbers(response) == [3, 2, 1]
    assert set(response.json()[0]) == {
        "id",
        "number",
        "title",
        "body",
        "state",
        "github_updated_at",
        "fetched_at",
    }


def test_issues_can_be_filtered_by_state_and_limited(client, db):
    repository_id = add_repository(db)
    for number, state in [(1, "open"), (2, "closed"), (3, "open"), (4, "open")]:
        add_issue(db, repository_id, number, state)

    assert numbers(client.get(f"/repositories/{repository_id}/issues?state=closed")) == [2]
    assert numbers(client.get(f"/repositories/{repository_id}/issues?state=open&limit=2")) == [4, 3]


@pytest.mark.parametrize(
    "query",
    ["state=banana", "limit=0", "limit=101", "limit=many"],
)
def test_bad_input_is_rejected_before_the_database_is_asked(client, db, query):
    response = client.get(f"/repositories/{add_repository(db)}/issues?{query}")

    assert response.status_code == 422


@pytest.mark.parametrize("repository_id", ["abc", "0", "-1"])
def test_bad_repository_id_is_rejected(client, repository_id):
    assert client.get(f"/repositories/{repository_id}/issues").status_code == 422
