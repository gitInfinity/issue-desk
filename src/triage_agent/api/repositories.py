from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path, Query
from sqlalchemy.orm import Session

from triage_agent.api.dependencies import get_github, get_session
from triage_agent.clients.github import GitHubClient
from triage_agent.models import Repository
from triage_agent.schemas.error import ErrorResponse
from triage_agent.schemas.issue import IssueResponse, IssueState
from triage_agent.schemas.repository import RepositoryRequest, RepositoryResponse
from triage_agent.services.issues import fetch_issue, list_issues
from triage_agent.services.repositories import add_repository, get_repository, list_repositories

router = APIRouter(tags=["repositories"], responses={503: {"model": ErrorResponse}})


@router.get("/repositories")
def get_repositories(
    session: Annotated[Session, Depends(get_session)],
) -> list[RepositoryResponse]:
    """List every repository we may triage."""
    return [RepositoryResponse.model_validate(row) for row in list_repositories(session)]


@router.post("/repositories", status_code=201, responses={409: {"model": ErrorResponse}})
def post_repository(
    session: Annotated[Session, Depends(get_session)], body: RepositoryRequest
) -> RepositoryResponse:
    """Add a public repository to triage. Only read: this can't allow changes on GitHub."""
    repository = add_repository(session, body.owner, body.name)
    if repository is None:
        raise HTTPException(status_code=409, detail="Repository already added.")
    return RepositoryResponse.model_validate(repository)


@router.get("/repositories/{repository_id}/issues", responses={404: {"model": ErrorResponse}})
def get_issues(
    session: Annotated[Session, Depends(get_session)],
    repository_id: Annotated[int, Path(gt=0)],
    state: IssueState | None = None,
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
) -> list[IssueResponse]:
    """List a repository's issues, newest first."""
    find_repository(session, repository_id)
    rows = list_issues(session, repository_id, state, limit)
    return [IssueResponse.model_validate(row) for row in rows]


@router.post(
    "/repositories/{repository_id}/issues/{number}/fetch",
    responses={404: {"model": ErrorResponse}, 502: {"model": ErrorResponse}},
)
def post_fetch_issue(
    session: Annotated[Session, Depends(get_session)],
    github: Annotated[GitHubClient, Depends(get_github)],
    repository_id: Annotated[int, Path(gt=0)],
    number: Annotated[int, Path(gt=0)],
) -> IssueResponse:
    """Copy one issue from GitHub into our database, or refresh it. Changes nothing on GitHub."""
    repository = find_repository(session, repository_id)
    return IssueResponse.model_validate(fetch_issue(session, github, repository, number))


def find_repository(session: Session, repository_id: int) -> Repository:
    repository = get_repository(session, repository_id)
    if repository is None:
        raise HTTPException(status_code=404, detail="Repository not found.")
    return repository
