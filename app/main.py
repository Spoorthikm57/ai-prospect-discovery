import logging
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from app.config import settings
from app.schemas import ProspectDiscoveryResponse, ProspectRequest
from app.services.prospect_service import discover_prospects

logger = logging.getLogger(__name__)
STATIC_DIR = Path(__file__).parent / "static"

app = FastAPI(
    title="AI-Powered Multi-Platform Prospect Discovery API",
    version="1.0.0",
    description="Discover prospects across multiple platforms from a search query.",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)


@app.get("/")
async def root() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html", media_type="text/html")


@app.get("/health")
async def health_check() -> dict:
    return {"status": "ok"}


@app.post("/prospect-discovery", response_model=ProspectDiscoveryResponse)
async def prospect_discovery(payload: ProspectRequest) -> ProspectDiscoveryResponse:
    query = payload.query.strip()
    if not query:
        raise HTTPException(status_code=400, detail="Query must not be empty.")

    try:
        return await discover_prospects(query)
    except Exception as exc:
        logger.exception("Prospect discovery failed for query '%s': %s", query, exc)
        raise HTTPException(
            status_code=500,
            detail="Failed to discover prospects due to an internal error.",
        ) from exc


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("app.main:app", host="0.0.0.0", port=settings.PORT, reload=True)