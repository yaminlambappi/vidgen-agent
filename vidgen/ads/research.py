"""Company research with Gemini + Google Search grounding.

Every fact in the dossier must come from a search result. When research is unavailable the dossier
is marked `unverified` and carries only the user's own words, so the story cannot cite invented facts.
"""
from __future__ import annotations

import logging

from pydantic import BaseModel, Field

from vidgen.config import settings
from vidgen.scifi.scifi_planner import extract_json
from vidgen.utils.retry import call_with_retry

from ..promo.budget import Budget

log = logging.getLogger(__name__)


class Dossier(BaseModel):
    business: str
    user_brief: str
    research_status: str = "unverified"  # grounded | unverified | failed
    company_summary: str = ""
    products: list[str] = Field(default_factory=list)
    brand_visual_identity: str = ""
    tone_notes: str = ""
    verified_facts: list[dict] = Field(default_factory=list)
    claims_to_avoid: list[str] = Field(default_factory=list)
    sources: list[str] = Field(default_factory=list)


def _instruction(business: str, user_brief: str) -> str:
    return (
        f"Research the company or product '{business}' using Google Search. "
        f"The client's creative brief is: {user_brief}\n"
        "Return ONLY a JSON object with keys: company_summary (string), products (list of strings), "
        "brand_visual_identity (colors, materials, design language, as text), tone_notes (string), "
        "verified_facts (list of {fact, source_url}; include only facts you found in search results), "
        "claims_to_avoid (list of strings: claims that are unverified, regulated, or unsafe to advertise). "
        "Do not invent prices, awards, statistics, testimonials, or partnerships."
    )


def _grounding_sources(response) -> list[str]:
    urls: list[str] = []
    for candidate in getattr(response, "candidates", None) or []:
        meta = getattr(candidate, "grounding_metadata", None)
        for chunk in getattr(meta, "grounding_chunks", None) or []:
            web = getattr(chunk, "web", None)
            uri = getattr(web, "uri", None)
            if uri and uri not in urls:
                urls.append(uri)
    return urls


def research(business: str, user_brief: str, cloud, budget: Budget) -> Dossier:
    """Ground the brief in web research. Falls back to an explicitly unverified dossier."""
    base = Dossier(business=business, user_brief=user_brief)
    if cloud is None:
        return base
    try:
        from google.genai import types

        response = call_with_retry(
            lambda: cloud.client.models.generate_content(
                model=settings.PROMO_GEMINI_MODEL,
                contents=_instruction(business, user_brief),
                config=types.GenerateContentConfig(
                    tools=[types.Tool(google_search=types.GoogleSearch())],
                    temperature=0.2,
                    max_output_tokens=4096,
                ),
            ),
            "gemini", settings.PROMO_GEMINI_MODEL, "ads/research", max_attempts=2,
            before_attempt=lambda: budget.reserve("gemini", "ads/research"),
        )
        data = extract_json(response.text or "")
    except Exception as exc:  # research is best-effort; the dossier records the failure
        log.warning("Research unavailable: %s", type(exc).__name__)
        base.research_status = "failed"
        return base

    fields = {k: v for k, v in data.items() if k in Dossier.model_fields and k not in ("business", "user_brief")}
    try:
        dossier = Dossier(business=business, user_brief=user_brief, **fields)
    except ValueError as exc:  # malformed research output never reaches the story
        log.warning("Research output rejected: %s", type(exc).__name__)
        base.research_status = "failed"
        return base
    dossier.sources = _grounding_sources(response)
    dossier.research_status = "grounded" if dossier.sources else "unverified"
    return dossier
