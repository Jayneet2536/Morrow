import logging
import re
from pathlib import Path
from typing import Any, Dict, List

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from ..config import settings
from ..errors import ModelContentError, PipelineError
from ..evidence import evidence_batches, format_evidence
from ..graph.state import AgentState, VerifiedItem
from ..llm import generate_text

logger = logging.getLogger(__name__)
PROMPT_PATH = Path(__file__).resolve().parents[1] / "prompts" / "verifier.txt"
_LINK = re.compile(r"https?://[^\s<>)\]]+")


class VerificationResult(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)
    score: float = Field(ge=0, le=100)
    issues: list[str]


def _digest_items(draft: str) -> list[str]:
    # Every paragraph/bullet is checked, including prose outside the expected format.
    parts = re.split(r"\n(?=[-*] )|\n\s*\n", draft.strip())
    heading = ""
    items = []
    for part in parts:
        part = part.strip()
        if not part:
            continue
        if all(line.startswith("#") for line in part.splitlines() if line.strip()):
            heading = part
        else:
            items.append(f"{heading}\n\n{part}" if heading else part)
    return items


def verifier_node(state: AgentState) -> Dict[str, Any]:
    draft = state.get("draft", "").strip()
    if not draft:
        raise PipelineError("There is no generated draft to verify.")
    originals = state.get("sources", state.get("articles", []))
    batches = state.get("draft_batches") or [{"draft": draft, "sources": originals}]
    scores = []
    issues = []
    allow_partial = state.get("allow_partial_verification", False)
    earlier_items = state.get("verified_items", []) if allow_partial else []
    verified_items: dict[tuple[str, ...], VerifiedItem] = {
        tuple(item["source_urls"]): item for item in earlier_items
    }
    for batch in batches:
        evidence = batch["sources"]
        known_urls = {str(source["url"]) for source in evidence}
        for item in _digest_items(batch["draft"]):
            cited = set(_LINK.findall(item))
            valid_citations = bool(cited) and cited <= known_urls
            if not valid_citations:
                scores.append(0.0)
                issues.append("Missing or unknown supporting source link in: " + item[:200])
            related = [source for source in evidence if str(source["url"]) in cited] or evidence
            try:
                result = verify_item(item, related, _generate_verification)
            except ModelContentError:
                if not allow_partial:
                    raise
                scores.append(0.0)
                issues.append("The verifier could not evaluate an item. Use a shorter, directly supported summary.")
                continue
            scores.append(result.score)
            issues.extend(result.issues)
            if valid_citations and result.score >= settings.verification_threshold:
                source_urls = sorted(cited)
                verified_items[tuple(source_urls)] = {"markdown": item, "source_urls": source_urls}
    if not scores:
        raise PipelineError("The writer produced no verifiable news items.")
    score = min(scores)
    retry_count = state.get("retry_count", 0) + 1
    logger.info("Verification score=%s threshold=%s attempt=%s issues=%s",
                score, settings.verification_threshold, retry_count, len(issues))
    return {"verification_score": score, "verification_issues": list(dict.fromkeys(issues)),
            "verified_items": list(verified_items.values()), "retry_count": retry_count}


def _format_sources(articles: List[Dict[str, Any]]) -> str:
    return format_evidence(articles) if articles else "No source evidence available."


def _build_prompt(draft: str, sources: str) -> str:
    template = PROMPT_PATH.read_text(encoding="utf-8")
    return template.replace("{draft}", draft).replace("{sources}", sources)


def _generate_verification(prompt: str) -> str:
    return generate_text(prompt, model=settings.verifier_model, stage="Verifier", json_mode=True)


def verify_item(item: str, sources: list[dict], generate) -> VerificationResult:
    if not sources:
        raise PipelineError("No original source evidence is available for verification.")
    def prompt(context):
        return _build_prompt(item, context)
    chunks = evidence_batches(sources, prompt, settings.llm_input_budget, item)
    if len(chunks) > 1:
        raise PipelineError("A digest item cites too much evidence for one verification request. Use shorter items.")
    logger.info("Verifier item_sources=%s", len(chunks[0]))
    try:
        return VerificationResult.model_validate_json(generate(prompt(format_evidence(chunks[0]))))
    except ValidationError as error:
        raise ModelContentError("Verifier returned invalid JSON or an invalid score. Try again.") from error
