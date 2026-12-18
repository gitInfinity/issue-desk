import logging
import re

from fastapi import FastAPI
from fastapi.testclient import TestClient

from triage_agent.clients.git import GitError
from triage_agent.core.logging_config import error_chain, log_requests, log_work, setup_logging
from triage_agent.main import app


def get_request_id(line):
    return re.search(r"\[(\w{8})\]", line).group(1)


def test_request_is_logged_without_its_query_string(read_logs):
    TestClient(app).get("/health?token=secret")

    [line] = read_logs()
    assert "INFO" in line
    assert "GET '/health' status=200" in line
    assert "secret" not in line


def test_each_request_gets_its_own_id(read_logs):
    client = TestClient(app)
    client.get("/health")
    client.get("/health")

    first, second = read_logs()
    assert get_request_id(first) != get_request_id(second)


def test_crash_is_logged_with_the_same_id_as_earlier_lines(read_logs):
    failing_app = FastAPI()
    failing_app.middleware("http")(log_requests)

    @failing_app.get("/boom")
    def boom():
        logging.getLogger("triage_agent.example").info("about to fail")
        raise RuntimeError("broken")

    TestClient(failing_app, raise_server_exceptions=False).get("/boom")

    inside, failed = read_logs()
    assert "ERROR" in failed
    assert "GET '/boom' status=500" in failed
    assert get_request_id(inside) == get_request_id(failed)


def test_control_characters_in_path_are_escaped(read_logs):
    TestClient(app).get("/x%1B[31m")

    [line] = read_logs()
    assert "\x1b" not in line
    assert r"\x1b" in line


def test_http_library_logs_only_warnings():
    setup_logging("INFO")

    assert logging.getLogger("httpx2").getEffectiveLevel() == logging.WARNING


def test_work_id_is_on_every_line_until_the_work_ends(read_logs):
    logger = logging.getLogger("triage_agent.example")
    with log_work("run=7"):
        logger.info("inside")
    logger.info("outside")

    inside, outside = read_logs()
    assert "[run=7] triage_agent.example: inside" in inside
    assert "[-] triage_agent.example: outside" in outside


def test_error_chain_shows_our_messages_but_only_the_type_of_others():
    try:
        try:
            raise ValueError("quotes private issue text")
        except ValueError as cause:
            raise GitError("clone failed") from cause
    except GitError as error:
        chain = error_chain(error)

    assert chain == "GitError: clone failed <- ValueError"
