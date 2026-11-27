import os
from dotenv import load_dotenv

load_dotenv()

def _get_port() -> int:
    value = os.getenv("PORT", "4000")
    try:
        return int(value)
    except (TypeError, ValueError):
        return 4000


class Settings:
    GEMINI_API_KEY: str = os.getenv("GEMINI_API_KEY", "")
    SERPER_API_KEY: str = os.getenv("SERPER_API_KEY", "")
    GEMINI_MODEL: str = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
    PORT: int = _get_port()


settings = Settings()