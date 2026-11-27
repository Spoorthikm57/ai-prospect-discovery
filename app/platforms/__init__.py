from app.platforms.queries import PLATFORM_QUERY_TEMPLATES, build_platform_queries
from app.platforms.registry import PLATFORM_DOMAINS, detect_platform_from_url

__all__ = [
    "PLATFORM_DOMAINS",
    "PLATFORM_QUERY_TEMPLATES",
    "build_platform_queries",
    "detect_platform_from_url",
]