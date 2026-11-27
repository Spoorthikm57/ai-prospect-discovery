from urllib.parse import urlparse


PLATFORM_DOMAINS: dict[str, list[str]] = {
    "LinkedIn": ["linkedin.com"],
    "Instagram": ["instagram.com"],
    "X": ["x.com", "twitter.com"],
    "YouTube": ["youtube.com", "youtu.be"],
    "Facebook": ["facebook.com", "fb.com"],
    "Threads": ["threads.net", "threads.com"],
    "WhatsApp": ["wa.me", "whatsapp.com"],
    "Email": [],
    "Google": [],
    "Phone": [],
}


def detect_platform_from_url(url: str) -> str:
    try:
        parsed = urlparse(url)
        if parsed.scheme.lower() == "mailto":
            return "Email"
        if parsed.scheme.lower() == "tel":
            return "Phone"
        host = parsed.netloc.lower().removeprefix("www.")
    except Exception:
        return "Google"

    for platform, domains in PLATFORM_DOMAINS.items():
        if any(host == domain or host.endswith("." + domain) for domain in domains):
            return platform
    return "Google"
