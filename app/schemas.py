from typing import Literal, Optional
from pydantic import BaseModel, Field


class ProspectRequest(BaseModel):
    query: str = Field(..., min_length=2, description="Natural-language search query")


class LocationInfo(BaseModel):
    city: Optional[str] = None
    state: Optional[str] = None
    country: Optional[str] = None


class QueryUnderstanding(BaseModel):
    interest: str = ""
    audience: str = ""
    location: LocationInfo = Field(default_factory=LocationInfo)
    target_type: str = "individual"


PlatformName = Literal[
    "Google",
    "LinkedIn",
    "X",
    "YouTube",
    "Instagram",
    "WhatsApp",
    "Facebook",
    "Email",
    "Threads",
    "Phone",
]


class SocialLink(BaseModel):
    platform: PlatformName
    link: str


class Prospect(BaseModel):
    name: str
    location: Optional[str] = None
    social_link: list[SocialLink] = Field(default_factory=list)


class ProspectDiscoveryResponse(BaseModel):
    success: bool = True
    query: str
    total_prospects: int
    prospects: list[Prospect] = Field(default_factory=list)