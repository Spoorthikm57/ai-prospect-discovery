PLATFORM_QUERY_TEMPLATES: dict[str, str | None] = {
    "LinkedIn": "site:linkedin.com/in {topic}",
    "Instagram": "site:instagram.com {topic}",
    "X": "site:x.com {topic}",
    "YouTube": "site:youtube.com {topic}",
    "Facebook": "site:facebook.com {topic}",
    "Threads": "site:threads.net {topic}",
    "WhatsApp": '("wa.me" OR "api.whatsapp.com") {topic}',
    "Email": '("@gmail.com" OR "email") {topic}',
    "Google": None,
}


def build_platform_queries(
    base_queries: list[str], interest: str, location_text: str
) -> list[str]:
    topic = f"{interest} {location_text}".strip()
    if not topic:
        return list(dict.fromkeys(base_queries))[:10]

    platform_hints = [
        template.format(topic=topic)
        for template in PLATFORM_QUERY_TEMPLATES.values()
        if template is not None
    ]
    combined = list(dict.fromkeys(base_queries + platform_hints))
    return combined[:10]
