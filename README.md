# AI-Powered Multi-Platform Prospect Discovery API

A FastAPI service that accepts a natural-language prospect query and returns public profiles and contact links from Google-indexed results. Gemini can interpret and refine queries; Serper provides Google Search results. This project does not use private platform APIs or scrape authenticated profiles.

## Architecture

```mermaid
flowchart LR
    Client -->|POST /prospect-discovery| API[FastAPI app.main]
    API --> Schema[schemas.py validation]
    API --> Discovery[services/prospect_service.py]
    Discovery --> Query[services/query_service.py]
    Query --> Gemini[Gemini API]
    Discovery --> Platform[platforms/queries.py]
    Platform --> Serper[Serper Google Search API]
    Serper --> Search[services/search_service.py]
    Search --> Discovery
    Discovery -->|canonicalize, filter, deduplicate| Response[ProspectDiscoveryResponse]
```

### Modular folder structure

| Path | Responsibility |
| --- | --- |
| `app/main.py` | FastAPI application, health/root routes, request validation, and HTTP error mapping |
| `app/config.py` | Environment-based configuration; credentials are read from `.env` |
| `app/schemas.py` | Pydantic request, response, location, and social-link types |
| `app/services/query_service.py` | Gemini query understanding, local fallback, bounded in-memory cache |
| `app/services/search_service.py` | Serper HTTP requests and public email/phone/WhatsApp extraction |
| `app/services/prospect_service.py` | Search orchestration, deterministic filtering, canonicalization, deduplication, and Gemini refinement |
| `app/platforms/queries.py` | Platform-specific Google query templates |
| `app/platforms/registry.py` | URL-to-platform label mapping |
| `app/utils/` | Reserved for shared helpers; no separate helper is currently needed |
| `tests/test_prospect_discovery.py` | API, filtering, contact, normalization, platform, and service unit tests |

## Discovery flow

1. Validate the JSON request with the Pydantic `ProspectRequest` schema.
2. Understand the query with Gemini and generate focused searches. Successful understanding results are cached in-process, with a 128-query bound. If Gemini is not configured or fails, local query parsing and the original query are used.
3. Generate platform-targeted Google searches using `site:` and public contact search operators. These are Google searches performed through Serper, not direct searches against each network.
4. Run up to ten searches concurrently, requesting up to six organic results per query.
5. Apply deterministic relevance and profile filters; clean candidate names and merge matching results.
6. Extract only contact details found in public result titles/snippets.
7. Optionally refine candidates with Gemini. Returned names/links are matched against source records before validation; if Gemini refinement is unavailable, preliminary filtered results are retained.

## Setup and execution (Windows PowerShell)

Use Python 3.10 or later. From the project directory:

```powershell
py -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
Copy-Item .env.example .env
notepad .env
```

If PowerShell prevents environment activation, allow scripts for the current process and retry:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

Set your own values in `.env`:

```dotenv
GEMINI_API_KEY=your_gemini_api_key
SERPER_API_KEY=your_serper_api_key
GEMINI_MODEL=gemini-3.5-flash-lite
PORT=4000
```

The `.env.example` contains placeholders only. Keep `.env` private; it is excluded by `.gitignore`.

Run the API on port 4000:

```powershell
uvicorn app.main:app --host 0.0.0.0 --port 4000
```

API base URL: `http://localhost:4000`. Swagger UI: `http://localhost:4000/docs`. For local auto-reload, add `--reload`.

## API

### `POST /prospect-discovery`

Request:

```json
{"query":"Find youth soccer clubs in Austin, Texas"}
```

Response schema:

```json
{
  "success": true,
  "query": "Find youth soccer clubs in Austin, Texas",
  "total_prospects": 0,
  "prospects": [
    {
      "name": "Name from a public result",
      "location": "Location or null",
      "social_link": [
        {"platform": "LinkedIn", "link": "https://www.linkedin.com/in/example"}
      ]
    }
  ]
}
```

Each prospect has a name, optional location, and a list of platform/link pairs. `total_prospects` is the number of returned prospects.

Other routes: `GET /` returns API metadata; `GET /health` returns `{"status":"ok"}`; `GET /docs` serves Swagger UI.

### Supported platforms and contact links

Google is the discovery source, with Serper returning organic web results. Google is also the label for generic public web links; raw Google `/search` and `/url` links are excluded. Search operators are query hints, not direct network integrations.

| Label | URL / contact handling |
| --- | --- |
| Google | Generic public web result |
| LinkedIn | `linkedin.com` profiles and pages |
| X | `x.com` and `twitter.com` |
| YouTube | `youtube.com` and `youtu.be` |
| Instagram | `instagram.com` |
| WhatsApp | Public `wa.me` and WhatsApp URLs from source results |
| Facebook | `facebook.com` and `fb.com` |
| Email | Publicly found email addresses as `mailto:` links |
| Threads | `threads.net` and `threads.com` |
| Phone (extra contact type) | Publicly found phone numbers as `tel:` links; not one of the nine social-platform labels |

Social URLs are canonicalized before merging: scheme and host casing are normalized, locale and tracking parameters (`hl`, `lang`, `utm_*`, `fbclid`, `igshid`, `xmt`) are removed, and profile trailing slashes are standardized. `mailto:`, `tel:`, and `wa.me/` links are preserved. Deduplication is per prospect and keyed by `(platform, canonical URL)`, so distinct LinkedIn, WhatsApp, and Email links are retained.

### Limitations, errors, and data quality

- Search coverage and relevance depend on Serper, Google indexing, query limits, network health, and what sites make public. Private, authenticated, deleted, or unindexed profiles cannot be found.
- No social network private APIs are used. A `site:` query does not guarantee that platform will return results.
- Email addresses and phone numbers are included only when present in public result titles/snippets. The API does not verify ownership, deliverability, or consent to contact.
- Deterministic relevance rules and source-link matching prevent Gemini from adding unsupported links and contact values, but cannot ensure source snippets are accurate or every result is a good lead. Treat results as candidates and independently verify them.
- Gemini errors fall back to local query parsing or preliminary filtered search results. Missing Serper configuration and failed/rate-limited searches produce empty batches; Serper requests time out after 15 seconds. Unexpected request failures return HTTP 500.
- Missing/invalid request fields return HTTP 422. A whitespace-only query returns HTTP 400. A valid query with no results returns HTTP 200 with an empty `prospects` array.

## Practical test-case captures

These are actual JSON responses captured by sending the listed request bodies to the running `http://localhost:4000/prospect-discovery` endpoint on **2026-11-27** using the configured Serper API credential from `.env`. The local Gemini value was a placeholder, so the endpoint used its deterministic query-understanding and refinement fallbacks for these captures; they are live search snapshots, not curated or independently verified leads. Results may vary between runs. They are shown verbatim to demonstrate actual endpoint output and its limitations.

### 1. Football lovers in Washington DC in USA

Request:

```json
{"query":"Football lovers in Washington DC in USA"}
```

Captured response:

```json
{"success":true,"query":"Football lovers in Washington DC in USA","total_prospects":9,"prospects":[{"name":"Rich Daniel","location":"Washington DC in USA","social_link":[{"platform":"LinkedIn","link":"https://www.linkedin.com/in/rich-daniel-89936b2"}]},{"name":"Jack Kelley","location":"Washington DC in USA","social_link":[{"platform":"LinkedIn","link":"https://www.linkedin.com/in/jack-kelley-1b40ba150"}]},{"name":"Kevin Clark","location":"Washington DC in USA","social_link":[{"platform":"LinkedIn","link":"https://www.linkedin.com/in/kevin-clark-8174606"}]},{"name":"DC Jacks","location":"Washington DC in USA","social_link":[{"platform":"X","link":"https://x.com/SwanseaCityDC"}]},{"name":"D.C. United","location":"Washington DC in USA","social_link":[{"platform":"X","link":"https://x.com/dcunited"},{"platform":"Phone","link":"tel:+12026002022"}]},{"name":"Sean Christopher Bartel","location":"Washington DC in USA","social_link":[{"platform":"Threads","link":"https://www.threads.net/@seanicus_max"}]},{"name":"Rachel Nichols","location":"Washington DC in USA","social_link":[{"platform":"Threads","link":"https://www.threads.net/@rachel_nichols"}]},{"name":"Food, Drink, Sports Watching, & Games","location":"Washington DC in USA","social_link":[{"platform":"Google","link":"https://sportsandsocial.com/dc"}]},{"name":"Disclaimer","location":"Washington DC in USA","social_link":[{"platform":"Google","link":"https://footballfanzone.click/disclaimer.html"},{"platform":"Email","link":"mailto:usafootballcommunity@gmail.com"},{"platform":"Phone","link":"tel:+12029213669"}]}]}
```

### 2. Digital marketing agency owners in New York USA

Request:

```json
{"query":"Digital marketing agency owners in New York USA"}
```

Captured response:

```json
{"success":true,"query":"Digital marketing agency owners in New York USA","total_prospects":12,"prospects":[{"name":"Top 20 NYC Digital Agencies Report","location":"New York USA","social_link":[{"platform":"Google","link":"https://www.agencyspotter.com/top/nyc-digital-agencies"}]},{"name":"Ryan Sherman","location":"New York USA","social_link":[{"platform":"LinkedIn","link":"https://www.linkedin.com/in/ryandsherman"}]},{"name":"Best Marketing Agencies in New York","location":"New York USA","social_link":[{"platform":"Google","link":"https://fabric.so/best/marketing-agencies-new-york"}]},{"name":"James Charles","location":"New York USA","social_link":[{"platform":"LinkedIn","link":"https://www.linkedin.com/in/james-charles-709461162"}]},{"name":"Sue Bookhout","location":"New York USA","social_link":[{"platform":"LinkedIn","link":"https://www.linkedin.com/in/suebookhout"}]},{"name":"Digital Marketing AgencyÂ· New York, NY","location":"New York USA","social_link":[{"platform":"Instagram","link":"https://www.instagram.com/dupronline_"}]},{"name":"Julia Ager","location":"New York USA","social_link":[{"platform":"X","link":"https://x.com/jusagency"}]},{"name":"Clickmen Digital Marketing Agency","location":"New York USA","social_link":[{"platform":"Facebook","link":"https://www.facebook.com/Clickmen.us"}]},{"name":"hndl.d","location":"New York USA","social_link":[{"platform":"Threads","link":"https://www.threads.net/@hndl.d"}]},{"name":"Landis Communications Inc.","location":"New York USA","social_link":[{"platform":"Threads","link":"https://www.threads.net/@landiscomm"}]},{"name":"New York City Digital Marketing Agency","location":"New York USA","social_link":[{"platform":"Google","link":"https://netpeak.us/location/digital-marketing-agency-new-york-city-ny"}]},{"name":"Best Email Marketing Agencies in USA","location":"New York USA","social_link":[{"platform":"Google","link":"https://digitalagencynetwork.com/agencies/usa/email-marketing"}]}]}
```

### 3. Startup founders in London UK

Request:

```json
{"query":"Startup founders in London UK"}
```

Captured response:

```json
{"success":true,"query":"Startup founders in London UK","total_prospects":20,"prospects":[{"name":"John-Pierre Clark","location":"London UK","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/johnpierreclark"}]},{"name":"Claire Jenkins","location":"London UK","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/claire-jenkins-26495936"}]},{"name":"Tom Bryan","location":"London UK","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/tomofcourse"}]},{"name":"Nick Telson-Sillett","location":"London UK","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/nicktelson"}]},{"name":"Stef Lewandowski","location":"London UK","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/steflewandowski"}]},{"name":"Startups of London","location":"London UK","social_link":[{"platform":"Instagram","link":"https://www.instagram.com/startupsoflndn"},{"platform":"YouTube","link":"https://www.youtube.com/c/StartupsofLondon"}]},{"name":"Startup Grind London","location":"London UK","social_link":[{"platform":"Instagram","link":"https://www.instagram.com/sglondon"}]},{"name":"Startups.co.uk","location":"London UK","social_link":[{"platform":"Instagram","link":"https://www.instagram.com/startups.co.uk"}]},{"name":"Startup Soda London","location":"London UK","social_link":[{"platform":"X","link":"https://x.com/startupsodauk"}]},{"name":"Startup Grind London/ Posts","location":"London UK","social_link":[{"platform":"X","link":"https://x.com/StartupGrindLD"}]},{"name":"Founders Boost UK","location":"London UK","social_link":[{"platform":"X","link":"https://x.com/FoundersBoostUK"}]},{"name":"Founders of London","location":"London UK","social_link":[{"platform":"X","link":"https://x.com/founders_london"}]},{"name":"Polar London","location":"London UK","social_link":[{"platform":"Threads","link":"https://www.threads.net/@polar.london"}]},{"name":"Association for Competitive Technology","location":"London UK","social_link":[{"platform":"Threads","link":"https://www.threads.net/@actmembers"}]},{"name":"Tally Bevis The Nashville Blondie","location":"London UK","social_link":[{"platform":"Threads","link":"https://www.threads.net/@thenashvilleblondie"}]},{"name":"Hash Syed","location":"London UK","social_link":[{"platform":"Threads","link":"https://www.threads.net/@hashsyed_"}]},{"name":"Networking Events In London","location":"London UK","social_link":[{"platform":"Instagram","link":"https://www.instagram.com/popular/networking-events-in-london"}]},{"name":"London Startup Events and Founder Community","location":"London UK","social_link":[{"platform":"Google","link":"https://foundersnetwork.com/mentoring-programs/london-startup-community"}]},{"name":"Damaris Taylor","location":"London UK","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/damaris-taylor-a677639"}]},{"name":"Oasis London","location":"London UK","social_link":[{"platform":"Google","link":"https://www.oasislondon.co.uk/"}]}]}
```

### 4. Cricket lovers in Ahmedabad India

Request:

```json
{"query":"Cricket lovers in Ahmedabad India"}
```

Captured response:

```json
{"success":true,"query":"Cricket lovers in Ahmedabad India","total_prospects":10,"prospects":[{"name":"INDIAN CRICKET LOVERS","location":"Ahmedabad India","social_link":[{"platform":"LinkedIn","link":"https://in.linkedin.com/in/indian-cricket-lovers-41481b296"}]},{"name":"Dipak Kumar Mandal","location":"Ahmedabad India","social_link":[{"platform":"LinkedIn","link":"https://in.linkedin.com/in/dipak-kumar-mandal-9285b2329"}]},{"name":"heer shukla","location":"Ahmedabad India","social_link":[{"platform":"LinkedIn","link":"https://in.linkedin.com/in/heer-shukla-90a06478"}]},{"name":"Ashish Jha","location":"Ahmedabad India","social_link":[{"platform":"LinkedIn","link":"https://in.linkedin.com/in/ashish-jha-858999125"}]},{"name":"Akash Makhija","location":"Ahmedabad India","social_link":[{"platform":"LinkedIn","link":"https://in.linkedin.com/in/akash-makhija-b8982b225"}]},{"name":"Hetvi Patel","location":"Ahmedabad India","social_link":[{"platform":"LinkedIn","link":"https://uk.linkedin.com/in/hetvi-patel-12075b282"}]},{"name":"MSDFC Ahmedabad TM","location":"Ahmedabad India","social_link":[{"platform":"Threads","link":"https://www.threads.net/@msdian.army7"}]},{"name":"Anunay Singh","location":"Ahmedabad India","social_link":[{"platform":"Threads","link":"https://www.threads.net/@anu_naysingh"},{"platform":"Phone","link":"tel:7763990351"}]},{"name":"Flora Fountain: Digital Marketing Agency in Ahmedabad","location":"Ahmedabad India","social_link":[{"platform":"Threads","link":"https://www.threads.net/@florafountain.in"}]},{"name":"Dar Taju","location":"Ahmedabad India","social_link":[{"platform":"Threads","link":"https://www.threads.net/@dar.taju"}]}]}
```

### 5. Restaurant owners in Dubai UAE

Request:

```json
{"query":"Restaurant owners in Dubai UAE"}
```

Captured response:

```json
{"success":true,"query":"Restaurant owners in Dubai UAE","total_prospects":10,"prospects":[{"name":"Shahbaz Shahid Khan","location":"Dubai UAE","social_link":[{"platform":"LinkedIn","link":"https://ae.linkedin.com/in/shahbaz-shahid-khan-4b10a6a0"}]},{"name":"Lanre Adepoju","location":"Dubai UAE","social_link":[{"platform":"LinkedIn","link":"https://ng.linkedin.com/in/lanre-adepoju-314262190"}]},{"name":"Ayub Khan","location":"Dubai UAE","social_link":[{"platform":"LinkedIn","link":"https://ae.linkedin.com/in/ayub-khan786"}]},{"name":"Go Food UAE","location":"Dubai UAE","social_link":[{"platform":"X","link":"https://x.com/GoFoodUAE"}]},{"name":"Laziz Persian Restaurant & Catering","location":"Dubai UAE","social_link":[{"platform":"Threads","link":"https://www.threads.net/@lazizpersian.ae"}]},{"name":"Isuru Akalanka","location":"Dubai UAE","social_link":[{"platform":"Threads","link":"https://www.threads.net/@_isuru.akalanka_"}]},{"name":"Tahinah","location":"Dubai UAE","social_link":[{"platform":"Threads","link":"https://www.threads.net/@al_tahinah"},{"platform":"Phone","link":"tel:9000777170"}]},{"name":"Jennifer Tromba-Qadir","location":"Dubai UAE","social_link":[{"platform":"Threads","link":"https://www.threads.net/@jennifermqadir"}]},{"name":"Dubai Restaurant Contact Directory","location":"Dubai UAE","social_link":[{"platform":"Google","link":"https://www.scribd.com/document/378173143/thai-people-20120618-152305-620872"},{"platform":"Phone","link":"tel:9728020033342"}]},{"name":"Dubai Restaurant Association: Front page","location":"Dubai UAE","social_link":[{"platform":"Google","link":"https://dubairestaurantassociation.com/"}]}]}
```

## 8. LLM Platform and Model Research

Pricing and model details below were checked against provider documentation on **2026-11-27** and may change. Token prices are USD per million tokens on the standard API tier. Response-speed descriptions are provider characterizations, not timings measured by this project. The project has no controlled accuracy benchmark; accuracy is therefore explicitly not scored.

| Provider | Model name | Input / output token pricing | Response speed | Accuracy | Context window | Structured JSON support | Suitability |
| --- | --- | --- | --- | --- | --- | --- | --- |
| Google | Gemini 3.5 Flash-Lite (`gemini-3.5-flash-lite`) | $0.30 / $2.50 | Provider describes it as low-cost and optimized for low latency; not measured here | Not independently measured; reasonable candidate for intent extraction and classification | 1,048,576 tokens | Yes, JSON Schema structured outputs | **Recommended default**: cost-effective, large context, structured output |
| OpenAI | GPT-6.1 Terra (`gpt-6.1-terra`) | $1.00 / $5.00 | Provider describes it as fast and efficient; not measured here | Not independently measured; no head-to-head project evaluation | 1,050,000 tokens | Yes, structured outputs feature | Higher-cost alternative if project-specific evaluation justifies it |
| Anthropic | Claude Haiku 5.5 (`claude-haiku-5-5`) | $0.10 / $0.50 for inputs up to 100K tokens; $0.50 / $2.50 above 100K | Provider lists it as fastest in its current lineup; not measured here | Not independently measured; no head-to-head project evaluation | 1,000,000 tokens | Yes, schema-constrained JSON outputs | **Recommended provider fallback candidate** for low-latency extraction |

**Recommendation and fallback.** Gemini 3.5 Flash-Lite is the recommended model for this short query-understanding and filtering workflow based on its described use cases and current pricing. The runtime currently uses Gemini only. If Gemini fails, it uses deterministic local parsing and preliminary search results; it does not switch providers. Claude Haiku 5.5 is a candidate for a future cross-provider fallback, not an implemented provider switch. Gemini 2.5 Flash is deprecated and scheduled to route to Flash-Lite beginning December 1, 2026; new defaults and `.env.example` now use `gemini-3.5-flash-lite`.

**Estimated model cost per request.** One request typically uses an estimated 2,000-4,000 input tokens and 300-800 output tokens across query understanding and refinement. At Gemini 3.5 Flash-Lite standard rates, this is approximately **$0.0014-$0.0032 USD per request** for model tokens only. Actual token use depends on candidate snippets and output length; this excludes Serper billing/credits. Successful query-understanding results are cached in-process (up to 128 normalized queries), so repeat queries avoid that model call until eviction or process restart.

**Implemented cost optimizations:**

1. Compact JSON serialization for candidate data reduces whitespace in the refinement prompt.
2. A bounded in-memory LRU-style cache reuses successful query-understanding results.
3. Regex-based contact extraction and deterministic relevance, URL, and profile filters run before Gemini refinement, shrinking the candidate set.
4. Search fan-out is bounded to ten queries and six results per query.

Provider references: [Gemini 3.5 Flash-Lite model and pricing](https://ai.google.dev/gemini-api/docs/models/gemini-3.5-flash-lite), [Gemini structured outputs](https://ai.google.dev/gemini-api/docs/structured-output), [OpenAI GPT-6.1 Terra model and pricing](https://developers.openai.com/api/docs/models/gpt-6.1-terra), [Anthropic model overview](https://platform.claude.com/docs/en/models/overview), [Anthropic pricing](https://platform.claude.com/docs/en/about-claude/pricing), and [Anthropic structured outputs](https://platform.claude.com/docs/en/build-with-claude/structured-outputs).

## Tests

With the virtual environment activated and dependencies installed, run:

```powershell
python -m pytest -q
```
