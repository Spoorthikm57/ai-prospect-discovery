import asyncio
from difflib import SequenceMatcher
import json
import re
from urllib.parse import unquote_plus, urlparse
from google import genai
from google.genai import types
from app.config import settings
from app.schemas import Prospect, ProspectDiscoveryResponse, SocialLink
from app.services.query_service import extract_location_from_query, understand_query
from app.services.search_service import (
    build_platform_queries,
    detect_platform_from_url,
    extract_public_contacts,
    search_google_serper,
)

SKIP_HOSTS = {
    "google.com",
    "bing.com",
    "yahoo.com",
    "wikipedia.org",
    "reddit.com",
    "amazon.com",
    "quora.com",
    "nfl.com",
}

NON_PROFILE_PATH_SEGMENTS = {
    "/post/",
    "/p/",
    "/reel/",
    "/reels/",
    "/status/",
    "/posts/",
    "/videos/",
    "/watch",
    "/media-center/",
    "/visit-dc/",
}

GENERIC_TITLES = {
    "contact",
    "contact us",
    "about",
    "about us",
    "home",
    "login",
    "sign in",
    "privacy policy",
    "terms",
    "everyone",
    "@everyone",
}

FOOTBALL_TERMS = {"football", "soccer", "fifa", "premier league", "mls"}

GENERIC_MULTI_SPORT_TERMS = {
    "all sports",
    "multi sport",
    "multi-sport",
    "sports news",
    "sports highlights",
    "sports updates",
    "sports media",
}

CRICKET_NOISE_TERMS = {
    "cricket",
    "t20",
    "t20is",
    "ipl",
    "sunrisers",
    "bowlers",
    "bowling",
    "batting",
    "wicket",
    "innings",
}

UNRELATED_FOOTBALL_COMMUNITY_TERMS = {
    "cricket",
    "ipl",
    "sunrisers",
    "srh",
    "xiaomi",
    "redmi",
}

OFF_TOPIC_BUSINESS_CATEGORIES = {
    "tattoo": (("tattoo",),),
    "salon": (("salon",),),
    "spa": (("spa",),),
    "restaurant": (("restaurant",),),
    "cafe": (("cafe",),),
    "real estate": (("real", "estate"),),
    "photography": (("photography",),),
}

GENERIC_NAMES = {
    "everyone",
    "@everyone",
    "unknown prospect",
    "nfl.com",
}

GENERIC_ROLE_TITLES = {
    "fitness coach",
    "personal trainer",
    "online gym trainer",
    "certified fitness trainer",
    "founder",
    "co-founder",
    "ceo",
}

NOISY_TITLE_PHRASES = (
    "explore top rated",
    "best celebrity",
    "founders in ",
    "startups in ",
    "where ",
    " raise in ",
    "meetup",
    "provider in ",
    "business api provider",
)

NOISY_URL_SEGMENTS = (
    "/founders/city/",
    "/investors/",
    "/events/",
    "/shorts/",
    "/fb-answers/",
    "/lessons/",
)

QUERY_FILLER_WORDS = {
    "a",
    "an",
    "and",
    "at",
    "best",
    "find",
    "for",
    "in",
    "me",
    "near",
    "of",
    "on",
    "the",
    "to",
    "with",
}

NON_PROSPECT_EVENT_TERMS = (
    "festival",
    "festivals",
    "utsav",
    "utsavs",
    "mela",
    "melas",
    "expo",
    "expos",
    "exposition",
    "conference",
    "conferences",
    "summit",
    "summits",
    "trade show",
    "trade shows",
)


def _sanitize_text(text: str) -> str:
    if not isinstance(text, str) or not text:
        return ""
    try:
        fixed = text.encode("latin-1").decode("utf-8")
    except Exception:
        fixed = text
    return re.sub(r"[^\x20-\x7E\u00A0-\u024F\u2026]", " ", fixed)


def clean_prospect_name(raw_name: str) -> str:
    name = (raw_name or "").strip()
    name = re.sub(r"\s*/\s*(?:\.\.\.|…).*$", "", name).strip()
    name = re.sub(
        r"\s*/\s*(?:Google|LinkedIn|X|YouTube|Instagram|WhatsApp|Facebook|Email|Threads|Phone)\s*$",
        "",
        name,
        flags=re.IGNORECASE,
    ).strip()
    name = re.sub(r"\s*[·•|]\s*[A-Za-z\s]+$", "", name).strip()
    return re.sub(r"\s+", " ", name)


def _normalize_social_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme.lower() not in {"http", "https"}:
        return url

    def is_tracking_parameter(part: str) -> bool:
        key = unquote_plus(part.partition("=")[0]).lower()
        return key in {"hl", "lang", "xmt", "fbclid", "igshid"} or key.startswith(
            "utm_"
        )

    clean_query_parts = [
        part
        for part in parsed.query.split("&")
        if part and not is_tracking_parameter(part)
    ]
    hostname = (parsed.hostname or "").lower()
    path = parsed.path
    if hostname not in {"wa.me", "www.wa.me"} and path not in {"", "/"}:
        path = path.rstrip("/")

    return parsed._replace(
        scheme=parsed.scheme.lower(),
        netloc=parsed.netloc.lower(),
        path=path,
        query="&".join(clean_query_parts),
    ).geturl()


def _looks_like_random_handle(value: str) -> bool:
    compact = re.sub(r"\s+", "", value)
    if len(compact) < 3:
        return True
    has_upper = any(c.isupper() for c in compact)
    has_lower = any(c.islower() for c in compact)
    has_digit = any(c.isdigit() for c in compact)
    return (has_upper and has_lower and has_digit and " " not in value.strip()) or (
        re.fullmatch(r"[A-Za-z0-9_]{6,}", compact) is not None
        and " " not in value.strip()
        and not value.strip().istitle()
    )


def _clean_candidate_name(title: str, url: str) -> str | None:
    clean_title = _sanitize_text(title or "")
    name = clean_prospect_name(
        re.split(r"\s+[\|\-–—•:]\s+", clean_title)[0]
    )
    name = re.sub(r"\s*\(.*?\)\s*", "", name).strip()
    name = re.sub(r"\s{2,}", " ", name)

    if name.lower() in GENERIC_NAMES:
        return None
    if len(name) > 65 or len(name.split()) > 7:
        return None
    if _looks_like_random_handle(name):
        return None
    if 2 <= len(name) <= 65 and not name.lower().startswith(("http", "#ad")):
        return name

    path_parts = [
        p
        for p in urlparse(url).path.split("/")
        if p and p not in {"in", "pub", "channel", "c", "user", "company"}
    ]
    if path_parts:
        slug = re.sub(r"[-_]+", " ", path_parts[-1]).strip()
        slug = re.sub(r"\b[a-f0-9]{6,}\b", "", slug, flags=re.IGNORECASE).strip()
        slug = re.sub(r"\d+$", "", slug).strip()
        if 2 <= len(slug) <= 45 and not _looks_like_random_handle(slug):
            return slug.title()

    return None


def _format_location(loc: dict) -> str | None:
    parts = [loc.get("city"), loc.get("state"), loc.get("country")]
    clean = [str(p).strip() for p in parts if p and str(p).strip()]
    return ", ".join(clean) if clean else None


def _explicit_location(value: object) -> str | None:
    if isinstance(value, dict):
        return _format_location(value)
    if isinstance(value, str) and value.strip():
        return _sanitize_text(value.strip()).strip() or None
    return None


def _normalize_name_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", name.lower())


def _is_news_topic_url(url: str) -> bool:
    path = urlparse(url).path.lower()
    return re.search(r"(?:^|/)topics?(?:/|$)", path) is not None


def _is_non_prospect_event(name: str, url: str) -> bool:
    evidence = f"{name} {url}".lower()
    for term in NON_PROSPECT_EVENT_TERMS:
        term_pattern = re.escape(term).replace(r"\ ", r"[\s_-]+")
        if re.search(rf"(?<![a-z0-9]){term_pattern}(?![a-z0-9])", evidence):
            return True
    return False


def _is_query_echo(name: str, query: str) -> bool:
    def normalized_phrase(value: str) -> str:
        words = [
            word
            for word in re.findall(r"[a-z0-9]+", value.lower())
            if word not in QUERY_FILLER_WORDS
        ]
        return " ".join(words)

    candidate_phrase = normalized_phrase(name)
    query_phrase = normalized_phrase(query)
    if len(query_phrase.split()) < 2:
        return False
    return SequenceMatcher(None, candidate_phrase, query_phrase).ratio() >= 0.88


def _interest_targets_category(
    interest: str, aliases: tuple[tuple[str, ...], ...]
) -> bool:
    interest_words = re.findall(r"[a-z]+", interest.lower())
    return any(
        interest_words[index : index + len(alias)] == list(alias)
        for alias in aliases
        for index in range(len(interest_words) - len(alias) + 1)
    )


def _has_off_topic_business_category(evidence: str, interest: str) -> bool:
    compact_evidence = _normalize_name_key(evidence)
    for category, aliases in OFF_TOPIC_BUSINESS_CATEGORIES.items():
        if category == "spa":
            category_present = re.search(
                r"(?<![a-z])spa(?![a-z])", evidence.lower()
            ) is not None
        else:
            category_present = _normalize_name_key(category) in compact_evidence
        if category_present and not _interest_targets_category(interest, aliases):
            return True
    return False


def _is_football_query(interest: str, audience: str) -> bool:
    target_context = f"{interest} {audience}".lower()
    return any(
        re.search(rf"\b{re.escape(term)}\b", target_context)
        for term in FOOTBALL_TERMS
    )


def _has_unrelated_football_community(evidence: str) -> bool:
    lower_evidence = evidence.lower()
    compact_evidence = _normalize_name_key(evidence)
    evidence_words = set(re.findall(r"[a-z0-9]+", lower_evidence))
    if (
        re.search(r"\bmi[\s_-]+fans?\b", lower_evidence)
        or "mifans" in compact_evidence
    ):
        return True
    for term in UNRELATED_FOOTBALL_COMMUNITY_TERMS:
        if term in evidence_words or (
            term in {"cricket", "sunrisers", "xiaomi", "redmi"}
            and term in compact_evidence
        ):
            return True
    if "iplfans" in compact_evidence or "srhfans" in compact_evidence:
        return True
    return any(
        re.search(rf"\b{re.escape(term)}\b", lower_evidence)
        for term in CRICKET_NOISE_TERMS
    )


def _is_non_profile_url(url: str) -> bool:
    lower_url = url.lower()
    parsed_url = urlparse(lower_url)
    facebook_host = parsed_url.hostname or ""
    is_facebook_group = (
        (facebook_host == "facebook.com" or facebook_host.endswith(".facebook.com"))
        and "/groups/" in parsed_url.path
    )
    return is_facebook_group or any(
        seg in lower_url for seg in NON_PROFILE_PATH_SEGMENTS
    )


def _is_google_search_url(url: str) -> bool:
    parsed = urlparse(url.lower())
    host = (parsed.hostname or "").removeprefix("www.")
    return host.startswith("google.") and parsed.path in {"/search", "/url"}


def should_skip_candidate(
    name: str,
    url: str,
    text: str,
    interest: str,
    audience: str,
    query: str = "",
) -> bool:
    clean_name = clean_prospect_name(name).lower()
    if not clean_name or clean_name in GENERIC_TITLES:
        return True
    if clean_name in GENERIC_ROLE_TITLES or "..." in clean_name or "…" in clean_name:
        return True

    clean_url = (url or "").strip().lower()
    if _is_news_topic_url(clean_url) or _is_non_prospect_event(clean_name, clean_url):
        return True
    if _is_non_profile_url(clean_url):
        return True
    if any(seg in clean_url for seg in NOISY_URL_SEGMENTS):
        return True

    lower_blob = f"{clean_name} {(text or '').lower()}"
    if _is_query_echo(clean_name, query):
        return True
    if any(phrase in lower_blob for phrase in NOISY_TITLE_PHRASES):
        return True

    evidence = f"{clean_name} {clean_url} {text or ''}"
    if _has_off_topic_business_category(evidence, interest):
        return True
    if _is_football_query(interest, audience) and _has_unrelated_football_community(
        evidence
    ):
        return True

    return False


def _is_relevant_result(
    item: dict,
    interest: str,
    audience: str,
    location_text: str,
    query: str = "",
) -> bool:
    link = (item.get("link") or "").strip()
    title = _sanitize_text(str(item.get("title", "")))
    if (
        _is_non_profile_url(link)
        or _is_news_topic_url(link)
        or _is_non_prospect_event(title, link)
        or _is_query_echo(_clean_candidate_name(title, link) or title, query)
    ):
        return False

    blob = _sanitize_text(
        f"{title} {item.get('snippet', '')} {link}"
    ).lower()
    if _has_off_topic_business_category(blob, interest):
        return False

    football_query = _is_football_query(interest, audience)
    if football_query:
        if _has_unrelated_football_community(blob):
            return False
        if not any(
            re.search(rf"\b{re.escape(term)}\b", blob)
            for term in FOOTBALL_TERMS
        ):
            return False

    interest_terms = [w.lower() for w in re.findall(r"[a-zA-Z]{3,}", interest)]
    if football_query:
        interest_terms.extend(FOOTBALL_TERMS)
    interest_terms = list(set(interest_terms))
    location_terms = [w.lower() for w in re.findall(r"[a-zA-Z]{2,}", location_text)]

    topic_match = any(
        re.search(rf"\b{re.escape(term)}\b", blob) for term in interest_terms
    )
    loc_match = True if not location_terms else any(t in blob for t in location_terms)
    generic_multi_sport = any(term in blob for term in GENERIC_MULTI_SPORT_TERMS)
    if generic_multi_sport and topic_match:
        title = _sanitize_text(str(item.get("title", ""))).lower()
        if not any(
            re.search(rf"\b{re.escape(term)}\b", title) for term in interest_terms
        ):
            return False
    return topic_match and loc_match


def _candidate_is_relevant(
    candidate: dict,
    query_location: str | None,
    interest: str,
    audience: str,
    query: str = "",
) -> bool:
    links = candidate.get("social_link")
    link = ""
    if isinstance(links, list):
        link = next(
            (
                item.get("link", "")
                for item in links
                if isinstance(item, dict) and isinstance(item.get("link"), str)
            ),
            "",
        )
    return _is_relevant_result(
        {
            "title": candidate.get("name", ""),
            "snippet": candidate.get("relevance_text", ""),
            "link": link,
        },
        interest,
        audience,
        query_location or "",
        query,
    )


def _refinement_entry_is_relevant(
    entry: dict,
    raw_prospects: list[dict],
    query_location: str | None,
    interest: str,
    audience: str,
    query: str = "",
) -> bool:
    name = entry.get("name")
    links = entry.get("social_link")
    if not isinstance(name, str) or not isinstance(links, list):
        return False

    clean_name = clean_prospect_name(_sanitize_text(name))
    if should_skip_candidate(
        clean_name, "", "", interest, audience, query
    ):
        return False
    name_key = _normalize_name_key(clean_name)
    returned_links = {
        item.get("link").strip()
        for item in links
        if isinstance(item, dict) and isinstance(item.get("link"), str)
    }
    for candidate in raw_prospects:
        candidate_name = clean_prospect_name(str(candidate.get("name", "")))
        if _normalize_name_key(candidate_name) != name_key:
            continue
        source_links = {
            _normalize_social_url(item.get("link", "").strip())
            for item in candidate.get("social_link", [])
            if isinstance(item, dict) and isinstance(item.get("link"), str)
        }
        matching_links = {
            _normalize_social_url(link) for link in returned_links
        }.intersection(source_links)
        if (
            matching_links
            and _candidate_is_relevant(
                candidate, query_location, interest, audience, query
            )
            and any(
                not should_skip_candidate(
                    clean_name,
                    link,
                    str(candidate.get("relevance_text", "")),
                    interest,
                    audience,
                    query,
                )
                for link in matching_links
            )
        ):
            return True
    return False


async def _refine_with_gemini(
    query: str, understanding: dict, raw_prospects: list[dict]
) -> list[dict]:
    if not settings.GEMINI_API_KEY or not raw_prospects:
        return raw_prospects

    client = genai.Client(api_key=settings.GEMINI_API_KEY)
    prompt = f"""
You are a strict data-cleaning assistant for a prospect discovery API.
Original query: "{query}"
Extracted intent: {json.dumps(understanding)}

Below is candidate prospect data extracted from public search results:
{json.dumps(raw_prospects[:25], separators=(",", ":"), ensure_ascii=False)}

Your tasks:
1. Keep only entities directly relevant to the query's interest, audience, and location. Drop unrelated businesses, teams, cities, and off-topic items; do not infer relevance from a shared platform or location alone.
   For a query targeting a specific sport or hobby, require positive evidence of that target in the candidate's name, handle/URL, or snippet. For football queries, reject unrelated fan communities such as Mi fans, Xiaomi, Redmi, cricket, IPL, or SRH even if a snippet contains a generic football mention.
   Reject consumer-business categories unrelated to the requested interest, including tattoo/tattoo studio, salon, spa, restaurant, cafe, real estate, and photography. Keep such a business only when that exact category is the requested interest.
   For sports queries, reject generic multi-sport pages unless the candidate clearly focuses on the queried sport.
2. Drop generic page titles (such as "Contact Us", "About", and "Home"), news/guides/articles, and individual post, status, reel, story, photo, video, or media URLs. Keep profile or community pages only.
3. Reject generic role/tagline titles, truncated titles containing "..." or "…", directory/listicle/event/service-provider pages, and URLs such as /founders/city/, /investors/, /events/, /shorts/, /fb-answers/, or /lessons/.
4. Reject news topic and editorial topic-hub pages, including URLs with a /topic/ or /topics/ path segment. Reject festivals, expos, conferences, summits, and trade shows based on the title or URL.
5. Reject candidate names that merely repeat or closely echo the original search query instead of identifying a person, club, or business.
6. Reject garbled handles, random character strings, or broken text.
7. Merge only entries that clearly refer to the same entity into one record, combining their social_link items without duplicates.
8. Never invent or guess names, URLs, emails, phone numbers, WhatsApp links, or locations. Only use names, links, contacts, and explicit locations present in the input candidates. If a location is not explicit in the input, return null.
9. Use ONLY these exact platform names:
   "Google", "LinkedIn", "X", "YouTube", "Instagram", "WhatsApp", "Facebook", "Email", "Threads", "Phone"

Return ONLY a JSON array of objects like:
[
  {{
    "name": "Real Name or Community Name",
    "location": "City, State, Country or null",
    "social_link": [
      {{"platform": "LinkedIn", "link": "https://..."}}
    ]
  }}
]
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
        cleaned = json.loads(response.text or "[]")
        if isinstance(cleaned, list):
            understanding_location = _format_location(
                understanding.get("location") or {}
            )
            interest = str(understanding.get("interest") or "")
            audience = str(understanding.get("audience") or "")
            return [
                entry
                for entry in cleaned
                if isinstance(entry, dict)
                and _refinement_entry_is_relevant(
                    entry,
                    raw_prospects,
                    understanding_location,
                    interest,
                    audience,
                    query,
                )
            ]
    except Exception as exc:
        print(f"[prospect_service] LLM refinement fallback: {exc}")

    return raw_prospects


def _validate_refined_prospects(
    refined: list[dict],
    source_candidates: list[dict],
    query_location: str | None,
    interest: str,
    audience: str,
    query: str = "",
) -> list[Prospect]:
    candidates_by_name: dict[str, list[dict]] = {}
    source_links: dict[str, list[tuple[str, dict]]] = {}
    for candidate in source_candidates:
        if not _candidate_is_relevant(
            candidate, query_location, interest, audience, query
        ):
            continue
        name_key = _normalize_name_key(
            clean_prospect_name(str(candidate.get("name", "")))
        )
        if name_key:
            candidates_by_name.setdefault(name_key, []).append(candidate)
        for item in candidate["social_link"]:
            link = _normalize_social_url(item["link"].strip())
            if link:
                source_links.setdefault(link, []).append((item["platform"], candidate))

    validated_by_name: dict[str, Prospect] = {}
    seen_by_name: dict[str, set[tuple[str, str]]] = {}
    explicit_location_by_name: dict[str, str | None] = {}

    for entry in refined:
        if not isinstance(entry, dict):
            continue

        raw_name = entry.get("name")
        if not isinstance(raw_name, str):
            continue
        clean_name = _clean_candidate_name(_sanitize_text(raw_name).strip(), "")
        if not clean_name or should_skip_candidate(
            clean_name, "", "", interest, audience, query
        ):
            continue

        name_key = _normalize_name_key(clean_name)
        matching_candidates = candidates_by_name.get(name_key, [])
        if not matching_candidates:
            continue
        matching_candidate_ids = {id(candidate) for candidate in matching_candidates}

        raw_links = entry.get("social_link")
        if not isinstance(raw_links, list):
            continue

        valid_links: list[SocialLink] = []
        matched_candidates: list[dict] = []
        for item in raw_links:
            if not isinstance(item, dict):
                continue
            link = item.get("link")
            if not isinstance(link, str):
                continue
            link = _normalize_social_url(link.strip())
            source_link_candidates = source_links.get(link, [])
            if not source_link_candidates or _is_non_profile_url(link):
                continue

            source_link = next(
                (
                    (platform, candidate)
                    for platform, candidate in source_link_candidates
                    if id(candidate) in matching_candidate_ids
                ),
                None,
            )
            if not source_link:
                continue
            source_platform, candidate = source_link
            if should_skip_candidate(
                clean_name, link, "", interest, audience, query
            ):
                continue
            matched_candidates.append(candidate)
            valid_links.append(SocialLink(platform=source_platform, link=link))

        if not valid_links:
            continue

        explicit_location = next(
            (
                candidate["explicit_location"]
                for candidate in matched_candidates
                if candidate.get("explicit_location")
            ),
            next(
                (
                    candidate["explicit_location"]
                    for candidate in matching_candidates
                    if candidate.get("explicit_location")
                ),
                None,
            ),
        )
        location = explicit_location or query_location

        if name_key not in validated_by_name:
            validated_by_name[name_key] = Prospect(
                name=clean_name,
                location=location,
                social_link=[],
            )
            seen_by_name[name_key] = set()
            explicit_location_by_name[name_key] = explicit_location
        elif not explicit_location_by_name[name_key] and explicit_location:
            validated_by_name[name_key].location = explicit_location
            explicit_location_by_name[name_key] = explicit_location

        prospect = validated_by_name[name_key]
        for link in valid_links:
            dedup_key = (link.platform, link.link)
            if dedup_key not in seen_by_name[name_key]:
                seen_by_name[name_key].add(dedup_key)
                prospect.social_link.append(link)

    return list(validated_by_name.values())


async def discover_prospects(query: str) -> ProspectDiscoveryResponse:
    parsed = await understand_query(query)
    understanding = parsed["understanding"]
    base_queries = parsed["search_queries"]

    interest = understanding.get("interest", "")
    audience = understanding.get("audience", "")
    parsed_location = understanding.get("location")
    parsed_location = parsed_location if isinstance(parsed_location, dict) else {}
    query_location = extract_location_from_query(query).model_dump()
    location_str = _format_location(
        {
            field: parsed_location.get(field) or query_location.get(field)
            for field in ("city", "state", "country")
        }
    )

    search_queries = build_platform_queries(base_queries, interest, location_str or "")
    search_batches = await asyncio.gather(
        *(search_google_serper(q, num_results=6) for q in search_queries)
    )

    merged_by_key: dict[str, dict] = {}

    for batch in search_batches:
        for item in batch:
            link = _normalize_social_url((item.get("link") or "").strip())
            if not link.startswith(("http://", "https://")):
                continue

            host = urlparse(link).netloc.lower().removeprefix("www.")
            if _is_google_search_url(link) or any(
                host == skip or host.endswith("." + skip) for skip in SKIP_HOSTS
            ):
                continue

            if not _is_relevant_result(
                item, interest, audience, location_str or "", query
            ):
                continue

            name = _clean_candidate_name(item.get("title", ""), link)
            if not name:
                continue

            snippet_text = _sanitize_text(
                f"{item.get('title', '')} {item.get('snippet', '')}"
            )
            if should_skip_candidate(
                name, link, snippet_text, interest, audience, query
            ):
                continue

            name_key = _normalize_name_key(name)
            if not name_key:
                continue

            platform = detect_platform_from_url(link)
            contacts = extract_public_contacts(snippet_text)
            candidate_location = _explicit_location(item.get("location"))

            if name_key not in merged_by_key:
                merged_by_key[name_key] = {
                    "name": name,
                    "location": candidate_location or location_str,
                    "explicit_location": candidate_location,
                    "relevance_text": snippet_text,
                    "links_seen": set(),
                    "social_link": [],
                }

            record = merged_by_key[name_key]
            if snippet_text and snippet_text not in record["relevance_text"]:
                record["relevance_text"] = (
                    f"{record['relevance_text']} {snippet_text}".strip()
                )
            if candidate_location and not record["explicit_location"]:
                record["location"] = candidate_location
                record["explicit_location"] = candidate_location

            def add_social(plat: str, url_val: str) -> None:
                key = (plat, _normalize_social_url(url_val.strip()))
                if key[1] and key not in record["links_seen"]:
                    record["links_seen"].add(key)
                    record["social_link"].append({"platform": plat, "link": key[1]})

            add_social(platform, link)
            for email in contacts["emails"]:
                add_social("Email", f"mailto:{email}")
            for phone in contacts["phones"]:
                clean_digits = re.sub(r"[^\d+]", "", phone)
                if clean_digits:
                    international_prefix = "+" if clean_digits.startswith("+") else ""
                    add_social("Phone", f"tel:{international_prefix}{clean_digits.lstrip('+')}")
            for wa in contacts["whatsapp_links"]:
                add_social("WhatsApp", wa)

    source_candidates = [
        {
            "name": v["name"],
            "location": v["location"],
            "explicit_location": v["explicit_location"],
            "relevance_text": v["relevance_text"],
            "social_link": v["social_link"],
        }
        for v in merged_by_key.values()
        if v["social_link"]
    ]
    preliminary = [
        {
            "name": candidate["name"],
            "location": candidate["location"],
            "relevance_text": candidate["relevance_text"],
            "social_link": candidate["social_link"],
        }
        for candidate in source_candidates
    ]

    refined = await _refine_with_gemini(query, understanding, preliminary)
    validated_prospects = _validate_refined_prospects(
        refined,
        source_candidates,
        location_str,
        interest,
        audience,
        query,
    )

    return ProspectDiscoveryResponse(
        success=True,
        query=query,
        total_prospects=len(validated_prospects),
        prospects=validated_prospects,
    )