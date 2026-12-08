import logging
import os
from secrets import compare_digest
from threading import BoundedSemaphore
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException
from pydantic import AwareDatetime, BaseModel, StringConstraints, model_validator

from ..config import settings
from ..errors import PipelineError
from ..graph.workflow import daily_workflow
from ..models import NewsSource, SearchPlan
from ..nodes.planner import planner_node

logger = logging.getLogger(__name__)
app = FastAPI(title="NewsAgent internal agent", docs_url=None, openapi_url=None, redoc_url=None)
planning_slots = BoundedSemaphore(2)
generation_slots = BoundedSemaphore(1)


class PlanRequest(BaseModel):
    description: Annotated[str, StringConstraints(strip_whitespace=True, min_length=3, max_length=600)]


class SavedPlan(SearchPlan):
    interests: list[str]


class GenerationRequest(BaseModel):
    plan: SavedPlan
    window_start: AwareDatetime
    window_end: AwareDatetime

    @model_validator(mode="after")
    def valid_window(self):
        if self.window_start >= self.window_end:
            raise ValueError("Invalid publication window")
        return self


class GeneratedNews(BaseModel):
    body_markdown: str
    sources: list[NewsSource]


def internal_only(authorization: Annotated[str | None, Header()] = None) -> None:
    token = os.getenv("AGENT_INTERNAL_TOKEN")
    if token and not compare_digest((authorization or "").encode(), f"Bearer {token}".encode()):
        raise HTTPException(401, "Internal credentials required")


@app.get("/health")
def health():
    return {"status": "ok"}


@app.post("/internal/plan", dependencies=[Depends(internal_only)])
def plan(request: PlanRequest) -> SavedPlan:
    if not planning_slots.acquire(blocking=False):
        raise HTTPException(503, "Planning is busy")
    try:
        result = planner_node({"interests": [request.description]})
    except PipelineError as exc:
        raise HTTPException(502, "Planning provider unavailable") from exc
    finally:
        planning_slots.release()
    return SavedPlan(**{key: result[key] for key in SavedPlan.model_fields})


@app.post("/internal/generate", dependencies=[Depends(internal_only)])
def generate(request: GenerationRequest) -> GeneratedNews:
    if not generation_slots.acquire(blocking=False):
        raise HTTPException(503, "Generation is busy")
    try:
        result = daily_workflow.invoke({
            **request.plan.model_dump(),
            "window_start": request.window_start.isoformat(),
            "window_end": request.window_end.isoformat(),
            "retry_count": 0,
            "allow_partial_verification": True,
        })
    except PipelineError as exc:
        logger.warning("News generation stopped: %s", exc)
        raise HTTPException(502, "News generation failed") from exc
    finally:
        generation_slots.release()
    score = result.get("verification_score", 0)
    if score < settings.verification_threshold:
        verified_items = result.get("verified_items", [])
        if verified_items:
            cited_urls = {url for item in verified_items for url in item["source_urls"]}
            verified_sources = [source for source in result["sources"] if str(source["url"]) in cited_urls]
            if cited_urls and {str(source["url"]) for source in verified_sources} == cited_urls:
                logger.info("Publishing %s independently verified digest items", len(verified_items))
                body = "\n\n".join(dict.fromkeys(item["markdown"] for item in verified_items))
                return GeneratedNews(body_markdown=body, sources=verified_sources)
        issues = result.get("verification_issues", [])
        missing_links = sum(issue.startswith("Missing or unknown supporting source link") for issue in issues)
        logger.warning(
            "Digest rejected by verifier: score=%s threshold=%s passes=%s sources=%s issues=%s citation_issues=%s",
            score, settings.verification_threshold, result.get("retry_count"),
            len(result.get("sources", [])), len(issues), missing_links,
        )
        raise HTTPException(422, {"code": "verification_failed", "message": "News did not pass verification"})
    return GeneratedNews(body_markdown=result["draft"], sources=result["sources"])
