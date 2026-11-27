import asyncio
import json

from fastapi.testclient import TestClient

from app.main import app
from app.schemas import Prospect
from app.services import prospect_service
from app.services import query_service
from app.services.prospect_service import (
    _clean_candidate_name,
    _is_google_search_url,
    _is_relevant_result,
    _is_non_profile_url,
    _normalize_social_url,
    _normalize_name_key,
    _validate_refined_prospects,
    clean_prospect_name,
    should_skip_candidate,
)
from app.services.search_service import (
    detect_platform_from_url,
    extract_public_contacts,
)


def test_root_endpoint_serves_browser_ui_and_api_routes_remain_available():
    response = TestClient(app).get("/")

    assert response.status_code == 200
    assert "text/html" in response.headers["content-type"]
    assert "Discover Prospects" in response.text
    assert TestClient(app).get("/docs").status_code == 200


def test_prospect_discovery_endpoint_awaits_query_understanding(monkeypatch):
    async def fake_understand_query(query: str) -> dict:
        return {
            "understanding": {
                "interest": "soccer",
                "audience": "youth clubs",
                "location": {},
                "target_type": "business",
            },
            "search_queries": [query],
        }

    async def fake_search_google_serper(query: str, num_results: int = 8) -> list[dict]:
        return []

    monkeypatch.setattr(prospect_service, "understand_query", fake_understand_query)
    monkeypatch.setattr(
        prospect_service, "search_google_serper", fake_search_google_serper
    )

    response = TestClient(app).post(
        "/prospect-discovery",
        json={"query": "youth soccer clubs"},
    )

    assert response.status_code == 200
    assert response.json() == {
        "success": True,
        "query": "youth soccer clubs",
        "total_prospects": 0,
        "prospects": [],
    }


def test_clean_candidate_name_removes_search_suffix():
    assert (
        _clean_candidate_name(
            "John Smith - LinkedIn",
            "https://www.linkedin.com/in/john-smith",
        )
        == "John Smith"
    )


def test_clean_candidate_name_rejects_empty_name():
    assert _clean_candidate_name("Everyone", "https://example.com") is None


def test_clean_prospect_name_removes_trailing_artifacts():
    assert clean_prospect_name("Yogesh Bhateja / ...") == "Yogesh Bhateja"
    assert clean_prospect_name("Yogesh Bhateja· Mumbai") == "Yogesh Bhateja"
    assert (
        _clean_candidate_name(
            "Yogesh Bhateja· Mumbai | LinkedIn",
            "https://www.linkedin.com/in/yogesh-bhateja",
        )
        == "Yogesh Bhateja"
    )


def test_clean_prospect_name_removes_trailing_platform_suffixes():
    assert clean_prospect_name("Pixel Relic Games/ X") == "Pixel Relic Games"
    assert clean_prospect_name("Name / LinkedIn") == "Name"
    assert clean_prospect_name("Name | Instagram") == "Name"
    assert (
        _clean_candidate_name(
            "Pixel Relic Games/ X",
            "https://x.com/pixel_relic_games",
        )
        == "Pixel Relic Games"
    )


def test_normalize_social_url_canonicalizes_profiles_and_removes_tracking_parameters():
    assert _normalize_social_url(
        "https://www.instagram.com/profile?utm_source=search&xmt=1"
        "&fbclid=abc&igshid=xyz&hl=en&lang=en#posts"
    ) == "https://www.instagram.com/profile#posts"
    assert _normalize_social_url(
        "https://www.linkedin.com/in/jane?trk=public_profile"
    ) == "https://www.linkedin.com/in/jane?trk=public_profile"
    assert _normalize_social_url(
        "HTTPS://WWW.Instagram.COM/coach.asha/?hl=en"
    ) == "https://www.instagram.com/coach.asha"
    assert _normalize_social_url("HTTPS://X.COM/scientifitt_?lang=en") == (
        "https://x.com/scientifitt_"
    )
    assert _normalize_social_url("https://wa.me/123456789/") == (
        "https://wa.me/123456789/"
    )
    assert _normalize_social_url("mailto:jane@example.com") == (
        "mailto:jane@example.com"
    )
    assert _normalize_social_url("tel:+123456789") == "tel:+123456789"


def test_refinement_validation_deduplicates_social_url_variants_and_preserves_platforms():
    source_links = [
        ("Instagram", "https://www.instagram.com/coach.asha/?hl=en"),
        ("Instagram", "https://www.instagram.com/coach.asha/"),
        ("X", "https://x.com/scientifitt_?lang=en"),
        ("X", "https://x.com/scientifitt_"),
        ("LinkedIn", "https://www.linkedin.com/in/austin-soccer-club/"),
        ("WhatsApp", "https://wa.me/123456789"),
        ("Email", "mailto:club@example.com"),
    ]
    source_candidate = {
        "name": "Austin Youth Soccer Club",
        "location": "Austin",
        "explicit_location": None,
        "relevance_text": "Youth soccer club in Austin",
        "social_link": [
            {"platform": platform, "link": link}
            for platform, link in source_links
        ],
    }
    refined = [
        {
            "name": "Austin Youth Soccer Club",
            "social_link": [
                {"platform": platform, "link": link}
                for platform, link in source_links
            ],
        }
    ]

    prospects = _validate_refined_prospects(
        refined, [source_candidate], "Austin", "soccer", "clubs"
    )

    assert [(link.platform, link.link) for link in prospects[0].social_link] == [
        ("Instagram", "https://www.instagram.com/coach.asha"),
        ("X", "https://x.com/scientifitt_"),
        ("LinkedIn", "https://www.linkedin.com/in/austin-soccer-club"),
        ("WhatsApp", "https://wa.me/123456789"),
        ("Email", "mailto:club@example.com"),
    ]


def test_should_skip_candidate_rejects_roles_truncated_titles_and_noisy_pages():
    rejected_titles = [
        "Fitness Coach",
        "Online Gym Trainer",
        "Certified Fitness Trainer",
        "Explore Top Rated Fitness Coaches",
        "Best Celebrity Fitness Trainers",
        "Founders in Austin",
        "Startups in Austin",
        "Where to Find Soccer Coaches",
        "Austin founders raise in 2026",
        "Austin Soccer Meetup",
        "Soccer Provider in Austin",
        "Business API Provider",
        "Austin Soccer Club...",
        "Austin Soccer Club…",
    ]

    for title in rejected_titles:
        assert should_skip_candidate(
            title, "https://example.com/profile", "soccer Austin", "soccer", "clubs"
        )

    noisy_urls = [
        "/founders/city/austin/",
        "/investors/",
        "/events/",
        "/shorts/",
        "/fb-answers/",
        "/lessons/",
    ]
    for path in noisy_urls:
        assert should_skip_candidate(
            "Austin Soccer Club",
            f"https://example.com{path}",
            "soccer Austin",
            "soccer",
            "clubs",
        )

    assert not should_skip_candidate(
        "Austin Soccer Club",
        "https://example.com/profile",
        "Youth soccer club in Austin",
        "soccer",
        "clubs",
    )


def test_normalize_name_key():
    assert _normalize_name_key("John O'Brien") == "johnobrien"


def test_non_profile_url():
    assert _is_non_profile_url("https://www.instagram.com/p/abc123")
    assert not _is_non_profile_url("https://www.instagram.com/johnsmith")


def test_pre_merge_filter_rejects_facebook_groups_and_utsav_events():
    facebook_group = {
        "title": "Hyderabad Football Fans",
        "snippet": "Football supporters group in Hyderabad",
        "link": "https://www.facebook.com/groups/hyderabad-football-fans",
    }
    utsav_event = {
        "title": "Hyderabad Football Utsav",
        "snippet": "Football celebration in Hyderabad",
        "link": "https://example.com/hyderabad-football-utsav",
    }

    for result in (facebook_group, utsav_event):
        assert not _is_relevant_result(result, "football", "fans", "Hyderabad")
        assert should_skip_candidate(
            result["title"],
            result["link"],
            result["snippet"],
            "football",
            "fans",
        )


def test_should_skip_candidate_rejects_generic_titles_and_individual_urls():
    assert should_skip_candidate("Contact Us", "https://example.com", "", "", "")
    assert should_skip_candidate("John Smith", "https://example.com/post/123", "", "", "")


def test_should_skip_candidate_rejects_cricket_noise_for_football_queries():
    assert should_skip_candidate(
        "John Smith",
        "https://example.com/john",
        "Youth soccer cricket club",
        "soccer",
        "youth clubs",
    )
    assert not should_skip_candidate(
        "John Smith",
        "https://example.com/john",
        "Youth cricket club",
        "cricket",
        "youth clubs",
    )


def test_detect_platform_from_url():
    platform_urls = {
        "Google": "https://example.com/profile",
        "LinkedIn": "https://www.linkedin.com/in/john",
        "X": "https://x.com/person",
        "YouTube": "https://www.youtube.com/@channel",
        "Instagram": "https://www.instagram.com/person",
        "WhatsApp": "https://wa.me/123456789",
        "Facebook": "https://www.facebook.com/person",
        "Email": "mailto:person@example.com",
        "Threads": "https://www.threads.net/@person",
        "Phone": "tel:+12025550182",
    }

    for platform, url in platform_urls.items():
        assert detect_platform_from_url(url) == platform

    assert _is_google_search_url("https://www.google.com/search?q=prospects")
    assert not _is_google_search_url("https://www.google.com/maps/place/a")


def test_invalid_and_empty_queries_return_client_errors():
    client = TestClient(app)

    assert client.post("/prospect-discovery", json={"query": "  "}).status_code == 400
    assert client.post("/prospect-discovery", json={"query": "x"}).status_code == 422
    assert client.post("/prospect-discovery", json={}).status_code == 422


def test_contact_links_validate_phone_email_and_whatsapp_without_conversion():
    source_candidate = {
        "name": "Austin Youth Soccer Club",
        "location": "Austin",
        "explicit_location": None,
        "relevance_text": "Youth soccer club in Austin",
        "social_link": [
            {"platform": "Phone", "link": "tel:+12025550182"},
            {"platform": "Email", "link": "mailto:club@example.com"},
            {"platform": "WhatsApp", "link": "https://wa.me/12025550182"},
        ],
    }
    refined = [
        {
            "name": source_candidate["name"],
            "social_link": source_candidate["social_link"],
        }
    ]

    prospects = _validate_refined_prospects(
        refined, [source_candidate], "Austin", "soccer", "clubs"
    )

    assert [(link.platform, link.link) for link in prospects[0].social_link] == [
        ("Phone", "tel:+12025550182"),
        ("Email", "mailto:club@example.com"),
        ("WhatsApp", "https://wa.me/12025550182"),
    ]


def test_extract_public_contacts():
    contacts = extract_public_contacts(
        "Email john@example.com or call +1-234-567-8901",
    )
    assert contacts["emails"] == ["john@example.com"]
    assert contacts["phones"]


def _discover_with_location(
    monkeypatch, refined_location: object, candidate_location: object = None
) -> Prospect:
    async def fake_understand_query(query: str) -> dict:
        return {
            "understanding": {
                "interest": "soccer",
                "audience": "youth clubs",
                "location": {
                    "city": "Austin",
                    "state": "Texas",
                    "country": "United States",
                },
                "target_type": "business",
            },
            "search_queries": [query],
        }

    async def fake_search_google_serper(
        query: str, num_results: int = 8
    ) -> list[dict]:
        result = {
            "title": "Austin Youth Soccer Club",
            "snippet": "Youth soccer club in Austin, Texas",
            "link": "https://www.facebook.com/austin-youth-soccer",
        }
        if candidate_location is not None:
            result["location"] = candidate_location
        return [result]

    async def fake_refine_with_gemini(
        query: str, understanding: dict, raw_prospects: list[dict]
    ) -> list[dict]:
        return [
            {
                **raw_prospects[0],
                "location": refined_location,
            }
        ]

    monkeypatch.setattr(prospect_service, "understand_query", fake_understand_query)
    monkeypatch.setattr(
        prospect_service, "search_google_serper", fake_search_google_serper
    )
    monkeypatch.setattr(prospect_service, "_refine_with_gemini", fake_refine_with_gemini)

    response = asyncio.run(prospect_service.discover_prospects("youth soccer clubs"))
    assert response.total_prospects == 1
    return response.prospects[0]


def test_prospect_location_falls_back_to_parsed_query_location(monkeypatch):
    prospect = _discover_with_location(monkeypatch, refined_location={})

    assert prospect.location == "Austin, Texas, United States"
    assert isinstance(prospect, Prospect)


def test_discovery_uses_raw_query_location_when_understanding_omits_it(monkeypatch):
    async def fake_understand_query(query: str) -> dict:
        return {
            "understanding": {
                "interest": "football",
                "audience": "fans",
                "location": {},
                "target_type": "individual",
            },
            "search_queries": [query],
        }

    async def fake_search_google_serper(
        query: str, num_results: int = 8
    ) -> list[dict]:
        return [
            {
                "title": "Hyderabad Football Fans",
                "snippet": "Football supporters group based in Hyderabad",
                "link": "https://www.facebook.com/hyderabad-football-fans",
            }
        ]

    async def fake_refine_with_gemini(
        query: str, understanding: dict, raw_prospects: list[dict]
    ) -> list[dict]:
        return raw_prospects

    monkeypatch.setattr(prospect_service, "understand_query", fake_understand_query)
    monkeypatch.setattr(
        prospect_service, "search_google_serper", fake_search_google_serper
    )
    monkeypatch.setattr(prospect_service, "_refine_with_gemini", fake_refine_with_gemini)

    response = asyncio.run(
        prospect_service.discover_prospects("Football fans in Hyderabad")
    )

    assert response.total_prospects == 1
    assert response.prospects[0].location == "Hyderabad"


def test_understand_query_fills_missing_gemini_location_fields(monkeypatch):
    class FakeModels:
        def generate_content(self, **kwargs):
            return type(
                "Response",
                (),
                {
                    "text": json.dumps(
                        {
                            "interest": "football",
                            "audience": "fans",
                            "location": {
                                "city": None,
                                "state": None,
                                "country": "India",
                            },
                            "target_type": "individual",
                            "search_queries": ["Hyderabad football fans"],
                        }
                    )
                },
            )()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(query_service.settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(query_service.genai, "Client", lambda **kwargs: FakeClient())

    parsed = asyncio.run(
        query_service.understand_query("Football fans in Hyderabad")
    )["understanding"]

    assert parsed["location"] == {
        "city": "Hyderabad",
        "state": None,
        "country": "India",
    }


def test_understand_query_caches_successful_results(monkeypatch):
    calls = 0

    class FakeModels:
        def generate_content(self, **kwargs):
            nonlocal calls
            calls += 1
            return type(
                "Response",
                (),
                {
                    "text": json.dumps(
                        {
                            "interest": "soccer",
                            "audience": "clubs",
                            "location": {},
                            "target_type": "business",
                            "search_queries": ["soccer clubs"],
                        }
                    )
                },
            )()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(query_service, "settings", type(
        "Settings", (), {"GEMINI_API_KEY": "test-key", "GEMINI_MODEL": "test-model"}
    )())
    monkeypatch.setattr(query_service.genai, "Client", lambda **kwargs: FakeClient())
    query = "cached query understanding test 2026"
    key = (query.casefold(), "test-model", True)
    query_service._UNDERSTANDING_CACHE.pop(key, None)

    first = asyncio.run(query_service.understand_query(query))
    second = asyncio.run(query_service.understand_query(query))

    assert calls == 1
    assert first == second


def test_prospect_location_preserves_explicit_candidate_location(monkeypatch):
    explicit_location = "Portland, Oregon, United States"

    prospect = _discover_with_location(
        monkeypatch,
        refined_location="Invented City",
        candidate_location=explicit_location,
    )

    assert prospect.location == explicit_location


def test_prospect_location_preserves_candidate_location_when_refinement_omits_it(
    monkeypatch,
):
    explicit_location = "Portland, Oregon, United States"

    prospect = _discover_with_location(
        monkeypatch,
        refined_location={},
        candidate_location=explicit_location,
    )

    assert prospect.location == explicit_location


def test_relevance_filter_rejects_off_domain_and_generic_multi_sport_results():
    tattoo_studio = {
        "title": "@koruinktattoostudio",
        "snippet": "Tattoo studio in Hyderabad; fans welcome",
        "link": "https://www.instagram.com/koruinktattoostudio",
    }
    assert not _is_relevant_result(
        tattoo_studio, "football", "fans", "Hyderabad"
    )
    assert should_skip_candidate(
        tattoo_studio["title"],
        tattoo_studio["link"],
        tattoo_studio["snippet"],
        "football",
        "fans",
    )
    assert _is_relevant_result(
        tattoo_studio, "tattoo", "customers", "Hyderabad"
    )
    assert not _is_relevant_result(
        {
            "title": "Mi Fans Hyderabad",
            "snippet": "Football fans community in Hyderabad",
            "link": "https://www.facebook.com/mifanshyderabad",
        },
        "football",
        "fans",
        "Hyderabad",
    )
    assert not _is_relevant_result(
        {
            "title": "All Sports Fan Page",
            "snippet": "Football, basketball and cricket updates from Hyderabad",
            "link": "https://www.facebook.com/allsports",
        },
        "football",
        "fans",
        "Hyderabad",
    )
    assert _is_relevant_result(
        {
            "title": "Hyderabad Football Fans",
            "snippet": "Supporters group for football fans in Hyderabad",
            "link": "https://www.facebook.com/hyderabad-football-fans",
        },
        "football",
        "fans",
        "Hyderabad",
    )
    assert _is_relevant_result(
        {
            "title": "Alex Kumar",
            "snippet": "Football fan based in Hyderabad",
            "link": "https://www.instagram.com/alexkumar",
        },
        "football",
        "fans",
        "Hyderabad",
    )


def test_relevance_filter_rejects_news_topic_pages_and_coffee_festivals():
    topic_page = {
        "title": "Soccer in Austin",
        "snippet": "Soccer clubs and news in Austin",
        "link": "https://economictimes.indiatimes.com/topic/soccer",
    }
    coffee_festival = {
        "title": "Seattle Coffee Festival",
        "snippet": "Meet coffee roasters and vendors in Seattle",
        "link": "https://example.com/events/coffee-festival",
    }

    assert not _is_relevant_result(topic_page, "soccer", "clubs", "Austin")
    assert not _is_relevant_result(coffee_festival, "coffee", "businesses", "Seattle")
    assert should_skip_candidate(
        "Seattle Coffee Festival",
        coffee_festival["link"],
        coffee_festival["snippet"],
        "coffee",
        "businesses",
    )


def test_refinement_validation_rejects_topic_pages_festivals_and_query_echo():
    candidates = [
        {
            "name": "Soccer in Austin",
            "location": "Austin",
            "explicit_location": None,
            "relevance_text": "Soccer clubs and news in Austin",
            "social_link": [
                {
                    "platform": "Google",
                    "link": "https://economictimes.indiatimes.com/topic/soccer",
                }
            ],
        },
        {
            "name": "Seattle Coffee Festival",
            "location": "Seattle",
            "explicit_location": None,
            "relevance_text": "Meet coffee roasters and vendors in Seattle",
            "social_link": [
                {
                    "platform": "Google",
                    "link": "https://example.com/coffee-festival",
                }
            ],
        },
        {
            "name": "Soccer Clubs in Austin",
            "location": "Austin",
            "explicit_location": None,
            "relevance_text": "Soccer clubs in Austin",
            "social_link": [
                {
                    "platform": "Google",
                    "link": "https://example.com/soccer-clubs-austin",
                }
            ],
        },
    ]
    refined = [
        {
            "name": candidate["name"],
            "social_link": candidate["social_link"],
        }
        for candidate in candidates
    ]

    prospects = _validate_refined_prospects(
        refined,
        candidates,
        "Austin",
        "soccer",
        "clubs",
        "Soccer clubs in Austin",
    )

    assert prospects == []


def test_refinement_rejects_candidates_without_target_topic(monkeypatch):
    relevant = {
        "name": "Hyderabad Football Fans",
        "location": "Hyderabad",
        "relevance_text": "Football supporters group in Hyderabad",
        "social_link": [
            {
                "platform": "Facebook",
                "link": "https://www.facebook.com/hyderabad-football-fans",
            }
        ],
    }
    unrelated = {
        "name": "@koruinktattoostudio",
        "location": "Hyderabad",
        "relevance_text": "Tattoo studio in Hyderabad; fans welcome",
        "social_link": [
            {
                "platform": "Instagram",
                "link": "https://www.instagram.com/koruinktattoostudio",
            }
        ],
    }
    mi_fans = {
        "name": "Mi Fans Hyderabad",
        "location": "Hyderabad",
        "relevance_text": "Football fans community in Hyderabad",
        "social_link": [
            {
                "platform": "Facebook",
                "link": "https://www.facebook.com/mifanshyderabad",
            }
        ],
    }
    fitness_coach = {
        "name": "Fitness Coach",
        "location": "Hyderabad",
        "relevance_text": "Soccer coach for youth clubs in Hyderabad",
        "social_link": [
            {
                "platform": "Facebook",
                "link": "https://www.facebook.com/fitness-coach",
            }
        ],
    }
    truncated_title = {
        **relevant,
        "name": "Hyderabad Football Fans…",
    }
    directory_page = {
        **relevant,
        "name": "Hyderabad Soccer Club",
        "social_link": [
            {
                "platform": "Google",
                "link": "https://example.com/events/hyderabad-soccer",
            }
        ],
    }
    topic_page = {
        **relevant,
        "name": "Hyderabad Football News",
        "relevance_text": "Football news in Hyderabad",
        "social_link": [
            {
                "platform": "Google",
                "link": "https://economictimes.indiatimes.com/topic/football",
            }
        ],
    }
    football_festival = {
        **relevant,
        "name": "Hyderabad Football Festival",
        "relevance_text": "Annual football festival in Hyderabad",
        "social_link": [
            {
                "platform": "Google",
                "link": "https://example.com/hyderabad-football-festival",
            }
        ],
    }

    class FakeModels:
        def generate_content(self, **kwargs):
            return type(
                "Response",
                (),
                {
                    "text": json.dumps(
                        [
                            relevant,
                            unrelated,
                            mi_fans,
                            fitness_coach,
                            truncated_title,
                            directory_page,
                            topic_page,
                            football_festival,
                        ]
                    )
                },
            )()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(prospect_service.settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(prospect_service.genai, "Client", lambda **kwargs: FakeClient())

    refined = asyncio.run(
        prospect_service._refine_with_gemini(
            "Football fans in Hyderabad",
            {
                "interest": "football",
                "audience": "fans",
                "location": {"city": "Hyderabad"},
            },
            [
                relevant,
                unrelated,
                mi_fans,
                fitness_coach,
                truncated_title,
                directory_page,
                topic_page,
                football_festival,
            ],
        )
    )

    assert [item["name"] for item in refined] == ["Hyderabad Football Fans"]


def test_refinement_validation_filters_untrusted_data_and_merges_duplicates():
    source_candidates = [
        {
            "name": "Austin Youth Soccer Club",
            "location": "Portland, Oregon, United States",
            "explicit_location": "Portland, Oregon, United States",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-youth-soccer",
                },
                {
                    "platform": "Instagram",
                    "link": "https://www.instagram.com/austin-youth-soccer",
                },
                {
                    "platform": "Instagram",
                    "link": "https://www.instagram.com/p/post123",
                },
                {
                    "platform": "X",
                    "link": "https://x.com/austin_soccer/status/123",
                },
                {
                    "platform": "YouTube",
                    "link": "https://www.youtube.com/watch?v=video123",
                },
                {
                    "platform": "Google",
                    "link": "https://example.com/media-center/story",
                },
            ],
        },
        {
            "name": "Austin Junior Soccer",
            "location": "Austin, Texas, United States",
            "explicit_location": None,
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-junior-soccer",
                }
            ],
        },
    ]
    refined = [
        {
            "name": "Austin Youth Soccer Club",
            "location": "Invented City",
            "social_link": [
                {
                    "platform": "Google",
                    "link": "https://www.facebook.com/austin-youth-soccer",
                },
                {
                    "platform": "Email",
                    "link": "mailto:invented@example.com",
                },
                {
                    "platform": "Instagram",
                    "link": "https://www.instagram.com/p/post123",
                },
                {"platform": "X", "link": "https://x.com/austin_soccer/status/123"},
                {
                    "platform": "YouTube",
                    "link": "https://www.youtube.com/watch?v=video123",
                },
                {
                    "platform": "Google",
                    "link": "https://example.com/media-center/story",
                },
            ],
        },
        {
            "name": "Austin Youth Soccer Club",
            "social_link": [
                {
                    "platform": "Instagram",
                    "link": "https://www.instagram.com/austin-youth-soccer",
                },
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-youth-soccer",
                },
            ],
        },
        {
            "name": "Contact Us",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-youth-soccer",
                }
            ],
        },
        {
            "name": "Unrelated Bakery",
            "location": "Invented City",
            "social_link": [
                {"platform": "Facebook", "link": "https://example.com/bakery"}
            ],
        },
        {
            "name": "Austin Junior Soccer",
            "location": "Invented City",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-junior-soccer",
                }
            ],
        },
    ]

    prospects = _validate_refined_prospects(
        refined,
        source_candidates,
        "Austin, Texas, United States",
        "soccer",
        "youth clubs",
    )

    assert [prospect.name for prospect in prospects] == [
        "Austin Youth Soccer Club",
        "Austin Junior Soccer",
    ]
    assert prospects[0].location == "Portland, Oregon, United States"
    assert [(link.platform, link.link) for link in prospects[0].social_link] == [
        ("Facebook", "https://www.facebook.com/austin-youth-soccer"),
        ("Instagram", "https://www.instagram.com/austin-youth-soccer"),
    ]
    assert prospects[1].location == "Austin, Texas, United States"


def test_refinement_validation_cleans_suffixes_and_rejects_noisy_entries():
    source_candidates = [
        {
            "name": "Austin Soccer Club",
            "location": "Austin",
            "explicit_location": None,
            "relevance_text": "Youth soccer club in Austin",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-soccer-club",
                }
            ],
        }
    ]
    refined = [
        {
            "name": "Austin Soccer Club / ...",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-soccer-club",
                }
            ],
        },
        {
            "name": "Fitness Coach",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-soccer-club",
                }
            ],
        },
        {
            "name": "Austin Soccer Club…",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-soccer-club",
                }
            ],
        },
    ]

    prospects = _validate_refined_prospects(
        refined, source_candidates, "Austin", "soccer", "clubs"
    )

    assert [prospect.name for prospect in prospects] == ["Austin Soccer Club"]


def test_refinement_matches_tracking_variants_and_preserves_clean_contact_links():
    source_candidates = [
        {
            "name": "Austin Soccer Club / LinkedIn",
            "location": "Austin",
            "explicit_location": None,
            "relevance_text": "Youth soccer club in Austin",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-soccer"
                    "?xmt=1&utm_source=search&fbclid=abc",
                },
                {
                    "platform": "Instagram",
                    "link": "https://www.instagram.com/austin-soccer",
                },
                {"platform": "Email", "link": "mailto:club@example.com"},
            ],
        }
    ]
    refined = [
        {
            "name": "Austin Soccer Club / X",
            "social_link": [
                {
                    "platform": "Facebook",
                    "link": "https://www.facebook.com/austin-soccer"
                    "?utm_medium=referral&xmt=2",
                },
                {
                    "platform": "Instagram",
                    "link": "https://www.instagram.com/austin-soccer",
                },
                {"platform": "Email", "link": "mailto:club@example.com"},
            ],
        }
    ]

    prospects = _validate_refined_prospects(
        refined, source_candidates, "Austin", "soccer", "clubs"
    )

    assert [prospect.name for prospect in prospects] == ["Austin Soccer Club"]
    assert [(link.platform, link.link) for link in prospects[0].social_link] == [
        ("Facebook", "https://www.facebook.com/austin-soccer"),
        ("Instagram", "https://www.instagram.com/austin-soccer"),
        ("Email", "mailto:club@example.com"),
    ]


def test_gemini_refinement_accepts_tracking_variants_of_source_links(monkeypatch):
    source_candidate = {
        "name": "Austin Soccer Club",
        "relevance_text": "Youth soccer club in Austin",
        "social_link": [
            {
                "platform": "Facebook",
                "link": "https://www.facebook.com/austin-soccer?utm_source=search",
            }
        ],
    }
    refined_entry = {
        "name": "Austin Soccer Club / LinkedIn",
        "social_link": [
            {
                "platform": "Facebook",
                "link": "https://www.facebook.com/austin-soccer?fbclid=abc",
            }
        ],
    }

    class FakeModels:
        def generate_content(self, **kwargs):
            return type(
                "Response", (), {"text": json.dumps([refined_entry])}
            )()

    class FakeClient:
        models = FakeModels()

    monkeypatch.setattr(prospect_service.settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(prospect_service.genai, "Client", lambda **kwargs: FakeClient())

    refined = asyncio.run(
        prospect_service._refine_with_gemini(
            "soccer clubs in Austin",
            {
                "interest": "soccer",
                "audience": "clubs",
                "location": {"city": "Austin"},
            },
            [source_candidate],
        )
    )

    assert refined == [refined_entry]


def test_gemini_refinement_returns_original_candidates_on_unavailable_or_error(
    monkeypatch,
):
    candidates = [{"name": "Austin Soccer Club"}]
    monkeypatch.setattr(prospect_service.settings, "GEMINI_API_KEY", "")

    assert asyncio.run(
        prospect_service._refine_with_gemini("soccer clubs", {}, candidates)
    ) is candidates

    class FailingModels:
        def generate_content(self, **kwargs):
            raise RuntimeError("Gemini unavailable")

    class FailingClient:
        models = FailingModels()

    monkeypatch.setattr(prospect_service.settings, "GEMINI_API_KEY", "test-key")
    monkeypatch.setattr(prospect_service.genai, "Client", lambda **kwargs: FailingClient())

    assert asyncio.run(
        prospect_service._refine_with_gemini("soccer clubs", {}, candidates)
    ) is candidates