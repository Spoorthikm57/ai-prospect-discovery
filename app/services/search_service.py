import re
import logging
import httpx
from app.config import settings
from app.platforms import build_platform_queries, detect_platform_from_url

EMAIL_REGEX = re.compile(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}")
PHONE_REGEX = re.compile(
    r"(?:\+?\d{1,3}[\s.-]?)?\(?\d{2,4}\)?[\s.-]?\d{3,4}[\s.-]?\d{3,4}"
)
WHATSAPP_REGEX = re.compile(
    r"https?://(?:wa\.me|api\.whatsapp\.com|chat\.whatsapp\.com)/[^\s\"'<>)]+",
    re.IGNORECASE,
)
logger = logging.getLogger(__name__)

async def search_google_serper(query: str, num_results: int = 8) -> list[dict]:
    if not settings.SERPER_API_KEY:
        return []

    url = "https://google.serper.dev/search"
    headers = {
        "X-API-KEY": settings.SERPER_API_KEY,
        "Content-Type": "application/json",
    }
    payload = {"q": query, "num": num_results}

    try:
        async with httpx.AsyncClient(timeout=15.0) as client:
            response = await client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
            if not isinstance(data, dict):
                logger.warning("Search provider returned a non-object response")
                return []
            organic = data.get("organic", [])
            if not isinstance(organic, list):
                return []
            return [item for item in organic if isinstance(item, dict)]
    except (httpx.HTTPError, ValueError) as exc:
        logger.warning("Search request failed; returning an empty batch: %s", exc)
        return []


def extract_public_contacts(text: str) -> dict[str, list[str]]:
    emails = list(dict.fromkeys(EMAIL_REGEX.findall(text or "")))
    whatsapp_links = [
        link.rstrip(".,;:")
        for link in dict.fromkeys(WHATSAPP_REGEX.findall(text or ""))
    ]

    raw_phones = PHONE_REGEX.findall(text or "")
    phones: list[str] = []
    for p in raw_phones:
        digits = re.sub(r"\D", "", p)
        if 8 <= len(digits) <= 15:
            phones.append(p.strip())
    phones = list(dict.fromkeys(phones))

    return {
        "emails": emails,
        "phones": phones,
        "whatsapp_links": whatsapp_links,
    }