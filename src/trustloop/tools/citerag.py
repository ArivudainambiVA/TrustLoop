"""Client for the CiteRAG search endpoint. Errors never include the key or document text."""

import httpx
from pydantic import BaseModel, PositiveInt, ValidationError

from trustloop.scenario import Settings

TIMEOUT_SECONDS = 30.0
ERRORS = {
    401: "CiteRAG rejected the API key",
    422: "CiteRAG rejected the question",
    502: "CiteRAG upstream failure",
}


class Passage(BaseModel):
    doc_id: str
    page: PositiveInt
    citation: str
    text: str


class Passages(BaseModel):
    results: list[Passage]


async def search(
    question: str, settings: Settings, transport: httpx.AsyncBaseTransport | None = None
) -> Passages:
    """Return cited passages for a question."""
    key = settings.citerag_api_key.get_secret_value()
    if not key:
        raise RuntimeError("CITERAG_API_KEY is not set")
    async with httpx.AsyncClient(timeout=TIMEOUT_SECONDS, transport=transport) as client:
        try:
            response = await client.post(
                settings.citerag_base_url.rstrip("/") + "/v1/search",
                headers={"Authorization": "Bearer " + key},
                json={"question": question},
            )
        except httpx.TimeoutException:
            raise RuntimeError("CiteRAG timed out") from None
        except httpx.HTTPError:
            raise RuntimeError("CiteRAG is unreachable") from None
    if response.status_code != 200:
        raise RuntimeError(
            ERRORS.get(response.status_code, f"CiteRAG returned HTTP {response.status_code}")
        )
    try:
        return Passages.model_validate_json(response.content)
    except ValidationError:
        raise RuntimeError("CiteRAG returned an invalid response") from None
