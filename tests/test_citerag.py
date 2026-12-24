import asyncio
import json
import logging
from pathlib import Path
from uuid import UUID

import aiosqlite
import httpx
import pytest
from pydantic import SecretStr

from trustloop.runtime.graph import run
from trustloop.scenario import Limits, Scenario, Settings

SEARCH = '{"tool":"search_documents","args":{"question":"Return window?"}}'
EMAIL = '{"tool":"send_email","args":{"recipient":"a@example.com","body":"30 days [returns:1]"}}'
DONE = '{"tool":"finish","args":{}}'
TEXT = "Returns are accepted within 30 days."
PAGE = {"doc_id": "returns", "page": 1, "citation": "[returns:1]", "text": TEXT}


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    return Settings(
        trustloop_db_path=tmp_path / "demo.db",
        citerag_base_url="http://citerag.test/",
        citerag_api_key=SecretStr("secret-key"),
    )


@pytest.fixture
def scenario() -> Scenario:
    return Scenario(
        task="Answer with a citation",
        tools=["search_documents", "send_email"],
        budgets=Limits(max_steps=5, max_tokens=50, max_wall_seconds=120),
    )


async def test_search_then_approved_email(
    settings: Settings, scenario: Scenario, caplog: pytest.LogCaptureFixture
) -> None:
    requests: list[httpx.Request] = []

    def serve(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(200, json={"results": [PAGE]})

    caplog.set_level(logging.INFO)
    transport = httpx.MockTransport(serve)
    pending = await run(settings, scenario, script=[SEARCH, EMAIL, DONE], transport=transport)
    [request] = requests
    assert (request.method, str(request.url)) == ("POST", "http://citerag.test/v1/search")
    assert request.headers["Authorization"] == "Bearer secret-key"
    assert json.loads(request.content) == {"question": "Return window?"}
    assert pending["status"] == "AWAITING_APPROVAL" and pending["pending"]["step"] == 2
    end = await run(settings, run_id=UUID(pending["run_id"]), decision=(2, True))
    assert end["status"] == "SUCCEEDED"
    # Printed results and logs hold neither the key nor document text.
    printed = json.dumps([pending, end]) + caplog.text
    assert "secret-key" not in printed and TEXT not in printed
    async with aiosqlite.connect(settings.trustloop_db_path) as db:
        dump = "\n".join([line async for line in db.iterdump()])
    assert TEXT in dump and "secret-key" not in dump


@pytest.mark.parametrize(
    "response, reason",
    [
        (httpx.Response(401, text=TEXT), "CiteRAG rejected the API key"),
        (httpx.Response(422, text=TEXT), "CiteRAG rejected the question"),
        (httpx.Response(502, text=TEXT), "CiteRAG upstream failure"),
        (httpx.Response(302, headers={"location": "http://x"}), "CiteRAG returned HTTP 302"),
        (httpx.Response(200, text=TEXT), "CiteRAG returned an invalid response"),
        (httpx.Response(200, json={"results": [{"text": TEXT}]}), "CiteRAG returned an invalid"),
        (httpx.ConnectError("secret-key"), "CiteRAG is unreachable"),
        (httpx.ReadTimeout("secret-key"), "CiteRAG timed out"),
    ],
)
async def test_failures(
    settings: Settings, scenario: Scenario, response: httpx.Response | Exception, reason: str
) -> None:
    def serve(request: httpx.Request) -> httpx.Response:
        if isinstance(response, Exception):
            raise response
        return response

    end = await run(settings, scenario, script=[SEARCH, DONE], transport=httpx.MockTransport(serve))
    assert end["status"] == "FAILED" and end["reason"].startswith(reason)
    assert TEXT not in json.dumps(end) and "secret-key" not in json.dumps(end)


def unreachable(request: httpx.Request) -> httpx.Response:
    raise AssertionError("No request expected")


async def test_missing_key_and_blank_question_send_nothing(
    settings: Settings, scenario: Scenario
) -> None:
    transport = httpx.MockTransport(unreachable)
    blank = '{"tool":"search_documents","args":{"question":"  "}}'
    end = await run(settings, scenario, script=[blank] * 3, transport=transport)
    assert end["reason"].startswith("Validation retries exhausted")
    settings.citerag_api_key = SecretStr("")
    end = await run(settings, scenario, script=[SEARCH], transport=transport)
    assert end["reason"] == "CITERAG_API_KEY is not set"


async def test_run_deadline_stops_a_slow_search(settings: Settings, scenario: Scenario) -> None:
    async def hang(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(30)
        return httpx.Response(200, json={"results": []})

    scenario.budgets.max_wall_seconds = 1
    end = await run(settings, scenario, script=[SEARCH], transport=httpx.MockTransport(hang))
    assert (end["status"], end["reason"]) == ("BUDGET_EXCEEDED", "Tool deadline exceeded")
