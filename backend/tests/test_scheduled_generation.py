from fastapi.testclient import TestClient
import pytest

from src.api import agent
from src.nodes import verifier


@pytest.mark.parametrize("verified_url", ["https://example.com/verified", "https://example.com/unknown"])
@pytest.mark.parametrize("rejected_response", ['{"score": 60, "issues": []}', "not JSON"])
def test_scheduled_generation_publishes_only_independently_verified_items(monkeypatch, verified_url, rejected_response):
    monkeypatch.delenv("AGENT_INTERNAL_TOKEN", raising=False)
    monkeypatch.setattr(verifier.settings, "verification_threshold", 80)
    sources = [
        {"url": "https://example.com/verified", "title": "Verified", "topic": "News",
         "source_type": "article", "content": "The city opened a train station."},
        {"url": "https://example.com/rejected", "title": "Rejected", "topic": "News",
         "source_type": "article", "content": "The city announced a public consultation."},
    ]

    def invoke(state):
        assert state["allow_partial_verification"]
        draft = (
            f"- [Verified]({verified_url}): The city opened a train station.\n\n"
            "- [Rejected](https://example.com/rejected): The city expanded the subway."
        )
        state = {**state, "draft": draft, "sources": sources}
        return {**state, **verifier.verifier_node(state)}

    responses = iter(['{"score": 90, "issues": []}', rejected_response])
    monkeypatch.setattr(verifier, "_generate_verification", lambda _: next(responses))
    monkeypatch.setattr(agent.daily_workflow, "invoke", invoke)
    response = TestClient(agent.app).post("/internal/generate", json={
        "plan": {"interests": ["news"], "web_queries": ["news"], "youtube_queries": ["news"]},
        "window_start": "2026-01-01T00:00:00Z", "window_end": "2026-01-02T00:00:00Z",
    })

    if verified_url.endswith("/unknown"):
        assert response.status_code == 422
        assert response.json()["detail"]["code"] == "verification_failed"
    else:
        assert response.status_code == 200
        result = response.json()
        assert "train station" in result["body_markdown"]
        assert "subway" not in result["body_markdown"]
        assert [source["url"] for source in result["sources"]] == [verified_url]
