import asyncio
from collections import OrderedDict
from copy import deepcopy
import json
import logging
import re
from google import genai
from google.genai import types
from app.config import settings
from app.schemas import LocationInfo, QueryUnderstanding

logger = logging.getLogger(__name__)
_UNDERSTANDING_CACHE: OrderedDict[tuple[str, str, bool], dict] = OrderedDict()
_UNDERSTANDING_CACHE_LIMIT = 128


def _cache_understanding(key: tuple[str, str, bool], value: dict) -> None:
    _UNDERSTANDING_CACHE[key] = deepcopy(value)
    _UNDERSTANDING_CACHE.move_to_end(key)
    if len(_UNDERSTANDING_CACHE) > _UNDERSTANDING_CACHE_LIMIT:
        _UNDERSTANDING_CACHE.popitem(last=False)


def extract_location_from_query(query: str) -> LocationInfo:
    match = re.search(
        r"\b(?:in|at|near|from)\s+([^,.;!?]+(?:,[^,.;!?]+){0,2})",
        query,
        re.IGNORECASE,
    )
    if not match:
        return LocationInfo()

    parts = [part.strip() for part in match.group(1).split(",") if part.strip()]
    if len(parts) == 3:
        return LocationInfo(city=parts[0], state=parts[1], country=parts[2])
    if len(parts) == 2:
        return LocationInfo(city=parts[0], country=parts[1])
    return LocationInfo(city=parts[0]) if parts else LocationInfo()


def _fallback_understanding(query: str) -> QueryUnderstanding:
    return QueryUnderstanding(
        interest=query.strip(),
        audience=query.strip(),
        location=extract_location_from_query(query),
        target_type="individual",
    )


async def understand_query(query: str) -> dict:
    cleaned = query.strip()
    if not cleaned:
        return {
            "understanding": _fallback_understanding(query).model_dump(),
            "search_queries": [query],
        }

    cache_key = (cleaned.casefold(), settings.GEMINI_MODEL, bool(settings.GEMINI_API_KEY))
    cached = _UNDERSTANDING_CACHE.get(cache_key)
    if cached is not None:
        _UNDERSTANDING_CACHE.move_to_end(cache_key)
        return deepcopy(cached)

    if not settings.GEMINI_API_KEY:
        fallback = _fallback_understanding(cleaned)
        result = {
            "understanding": fallback.model_dump(),
            "search_queries": [cleaned],
        }
        _cache_understanding(cache_key, result)
        return result

    client = genai.Client(api_key=settings.GEMINI_API_KEY)

    prompt = f"""
Analyze this prospect discovery search query: "{cleaned}"

Return ONLY valid JSON with this exact structure:
{{
  "interest": "main topic, sport, or industry",
  "audience": "who the target people or businesses are",
  "location": {{
    "city": "city name or null",
    "state": "state/region name or null",
    "country": "country name or null"
  }},
  "target_type": "individual or business",
  "search_queries": [
    "short web search query 1",
    "short web search query 2",
    "short web search query 3",
    "short web search query 4"
  ]
}}

Rules:
- Do not invent facts not supported by the query.
- Keep search_queries concise and focused on public profiles, pages, or public contact info matching the audience and location.
"""

    try:
        response = await asyncio.to_thread(
            client.models.generate_content,
            model=settings.GEMINI_MODEL,
            contents=prompt,
            config=types.GenerateContentConfig(
                response_mime_type="application/json",
                temperature=0.1,
            ),
        )
        data = json.loads(response.text or "{}")
        if not isinstance(data, dict):
            raise ValueError("Gemini returned a non-object JSON response")

        loc_raw = data.get("location")
        if not isinstance(loc_raw, dict):
            loc_raw = {}
        query_location = extract_location_from_query(cleaned)

        def location_value(field: str) -> str | None:
            value = loc_raw.get(field)
            if (
                isinstance(value, str)
                and value.strip().lower() not in {"", "null", "none"}
            ):
                return value.strip()
            return getattr(query_location, field)

        understanding = QueryUnderstanding(
            interest=str(data.get("interest") or cleaned),
            audience=str(data.get("audience") or cleaned),
            location=LocationInfo(
                city=location_value("city"),
                state=location_value("state"),
                country=location_value("country"),
            ),
            target_type=str(data.get("target_type") or "individual"),
        )

        queries = data.get("search_queries")
        if not isinstance(queries, list) or not queries:
            queries = [cleaned]
        clean_queries = [str(q).strip() for q in queries if str(q).strip()][:6]

        result = {
            "understanding": understanding.model_dump(),
            "search_queries": clean_queries or [cleaned],
        }
        _cache_understanding(cache_key, result)
        return result
    except Exception as exc:
        logger.warning("Query understanding failed; using local fallback: %s", exc)
        fallback = _fallback_understanding(cleaned)
        return {
            "understanding": fallback.model_dump(),
            "search_queries": [cleaned],
        }