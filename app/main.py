import asyncio
import hmac
from contextlib import asynccontextmanager

import httpx
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from app.config import (
    ALLOWED_CATEGORIES,
    ARCHIVE_ADAPTER_URL,
    ARCHIVE_API_KEY,
    COLLECTOR_API_KEY,
    FETCH_TIMEOUT,
    MAX_CONCURRENCY,
    MAX_RESULTS,
    MIN_DIRECT_CONTENT_CHARS,
    RENDERER_API_KEY,
    RENDERER_URL,
    SEARXNG_URL,
)
from app.coordination import (
    claim_url,
    create_valkey_client,
    mark_collected,
    release_claim,
    wait_for_domain_slot,
)
from app.fetcher import CollectedPage, CollectionFailure, fetch_page
from app.searxng import SearchCandidate, search_searxng
from app.url_tools import canonicalize_url


class CollectionRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    category: str = Field(default="general", max_length=50)
    limit: int = Field(default=10, ge=1, le=MAX_RESULTS)
    language: str = Field(default="all", max_length=32)
    safe_search: int = Field(default=0, ge=0, le=2)
    force: bool = False


def require_collector_key(supplied: str | None) -> None:
    if not supplied or not hmac.compare_digest(supplied, COLLECTOR_API_KEY):
        raise HTTPException(status_code=401, detail="Unauthorized")


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.service_client = httpx.AsyncClient(timeout=60.0, trust_env=False)
    app.state.fetch_client = httpx.AsyncClient(
        timeout=float(FETCH_TIMEOUT), trust_env=False
    )
    app.state.valkey = create_valkey_client()
    await app.state.valkey.ping()
    yield
    await app.state.service_client.aclose()
    await app.state.fetch_client.aclose()
    await app.state.valkey.aclose()


app = FastAPI(
    title="Search Archive Collector", version="1.0.0", lifespan=lifespan
)


async def archive_page(
    service_client: httpx.AsyncClient,
    page,
    candidate: SearchCandidate,
    category: str,
    language: str,
) -> dict:
    public_engines = [
        engine
        for engine in candidate.engines
        if not engine.lower().startswith("local archive")
    ]
    source = (
        ("searxng:" + ",".join(public_engines))[:200]
        if public_engines
        else "searxng"
    )
    response = await service_client.post(
        f"{ARCHIVE_ADAPTER_URL}/documents",
        headers={
            "X-Archive-Api-Key": ARCHIVE_API_KEY,
            "Content-Type": "application/json",
        },
        json={
            "documents": [
                {
                    "url": page.original_url,
                    "title": page.title,
                    "content": page.content,
                    "source": source,
                    "language": language,
                    "content_type": "webpage",
                    "categories": [category],
                }
            ]
        },
    )
    response.raise_for_status()
    return response.json()


def requires_browser_rendering(page: CollectedPage) -> bool:
    content = page.content.lower()
    javascript_markers = {
        "enable javascript",
        "javascript is required",
        "please enable javascript",
        "requires javascript",
        "loading...",
    }
    return (
        len(page.content) < MIN_DIRECT_CONTENT_CHARS
        or any(marker in content for marker in javascript_markers)
    )


async def render_with_browser(
    client: httpx.AsyncClient,
    page: CollectedPage,
    fallback_title: str,
) -> CollectedPage:
    response = await client.post(
        f"{RENDERER_URL}/render",
        headers={
            "X-Renderer-Api-Key": RENDERER_API_KEY,
            "Content-Type": "application/json",
        },
        json={
            "url": page.original_url,
            "fallback_title": fallback_title,
        },
        timeout=60.0,
    )
    response.raise_for_status()
    rendered = response.json()
    return CollectedPage(
        original_url=page.original_url,
        final_url=rendered["final_url"],
        title=rendered["title"],
        content=rendered["content"],
        http_status=rendered["http_status"],
        renderer=rendered["renderer"],
    )


async def collect_candidate(
    app: FastAPI,
    candidate: SearchCandidate,
    category: str,
    language: str,
    force: bool,
    semaphore: asyncio.Semaphore,
) -> dict:
    async with semaphore:
        token = await claim_url(app.state.valkey, candidate.url, force=force)
        if token is None:
            return {
                "url": candidate.url,
                "status": "skipped",
                "reason": "already collected or currently locked",
            }
        try:
            await wait_for_domain_slot(app.state.valkey, candidate.url)
            page = await fetch_page(
                app.state.fetch_client, candidate.url, candidate.title
            )
            if requires_browser_rendering(page):
                try:
                    page = await render_with_browser(
                        app.state.service_client,
                        page,
                        candidate.title,
                    )
                except httpx.HTTPError:
                    pass
            archive_result = await archive_page(
                app.state.service_client,
                page,
                candidate,
                category,
                language,
            )
            await mark_collected(app.state.valkey, candidate.url, token)
            return {
                "url": candidate.url,
                "final_url": page.final_url,
                "title": page.title,
                "status": "collected",
                "renderer": page.renderer,
                "archive": {
                    "new": archive_result.get("new", 0),
                    "changed": archive_result.get("changed", 0),
                    "unchanged": archive_result.get("unchanged", 0),
                },
            }
        except (
            CollectionFailure,
            httpx.HTTPError,
            TimeoutError,
            ValueError,
        ) as exc:
            await release_claim(app.state.valkey, candidate.url, token)
            return {
                "url": candidate.url,
                "status": "failed",
                "reason": str(exc)[:500],
            }


@app.get("/")
async def root() -> dict:
    return {"name": "Search Archive Collector", "version": "1.0.0"}


@app.get("/health")
async def health() -> dict:
    checks = {"valkey": False, "searxng": False, "archive_adapter": False}
    try:
        checks["valkey"] = bool(await app.state.valkey.ping())
        searxng_response = await app.state.service_client.get(
            f"{SEARXNG_URL}/config", timeout=5.0
        )
        checks["searxng"] = searxng_response.status_code == 200
        adapter_response = await app.state.service_client.get(
            f"{ARCHIVE_ADAPTER_URL}/health", timeout=5.0
        )
        checks["archive_adapter"] = adapter_response.status_code == 200
    except httpx.HTTPError:
        pass
    if not all(checks.values()):
        raise HTTPException(status_code=503, detail=checks)
    return {"ok": True, **checks}


@app.post("/collect")
async def collect(
    request: CollectionRequest,
    x_collector_api_key: str | None = Header(
        default=None, alias="X-Collector-Api-Key"
    ),
) -> dict:
    require_collector_key(x_collector_api_key)
    category = request.category.strip().lower()
    if category not in ALLOWED_CATEGORIES:
        raise HTTPException(
            status_code=422, detail="Unsupported collection category"
        )
    query = request.query.strip()
    candidates = await search_searxng(
        app.state.service_client,
        query=query,
        category=category,
        limit=request.limit,
        language=request.language,
        safe_search=request.safe_search,
    )
    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    results = await asyncio.gather(
        *[
            collect_candidate(
                app,
                candidate,
                category,
                request.language,
                request.force,
                semaphore,
            )
            for candidate in candidates
        ]
    )
    return {
        "query": query,
        "category": category,
        "candidates": len(candidates),
        "collected": sum(r["status"] == "collected" for r in results),
        "skipped": sum(r["status"] == "skipped" for r in results),
        "failed": sum(r["status"] == "failed" for r in results),
        "results": results,
    }


class AutomaticResult(BaseModel):
    url: str = Field(min_length=8, max_length=4096)
    title: str = Field(default="", max_length=1000)
    snippet: str = Field(default="", max_length=2000)
    engine: str = Field(default="", max_length=200)


class AutomaticCollectionRequest(BaseModel):
    query: str = Field(min_length=1, max_length=500)
    category: str = Field(default="general", max_length=50)
    language: str = Field(default="all", max_length=32)
    safe_search: int = Field(default=0, ge=0, le=2)
    results: list[AutomaticResult] = Field(min_length=1, max_length=50)


@app.post("/ingest-results")
async def ingest_results(
    request: AutomaticCollectionRequest,
    x_collector_api_key: str | None = Header(
        default=None, alias="X-Collector-Api-Key"
    ),
) -> dict:
    require_collector_key(x_collector_api_key)
    category = request.category.strip().lower()
    if category not in ALLOWED_CATEGORIES:
        raise HTTPException(
            status_code=422, detail="Unsupported collection category"
        )
    candidates_by_url: dict[str, SearchCandidate] = {}
    for raw_result in request.results:
        engine = raw_result.engine.strip()
        if engine.lower().startswith("local archive"):
            continue
        try:
            canonical_url = canonicalize_url(raw_result.url)
        except ValueError:
            continue
        existing = candidates_by_url.get(canonical_url)
        if existing is not None:
            if engine and engine not in existing.engines:
                existing.engines.append(engine)
                existing.engines.sort()
            continue
        candidates_by_url[canonical_url] = SearchCandidate(
            url=canonical_url,
            title=raw_result.title.strip() or canonical_url,
            snippet=raw_result.snippet.strip(),
            engines=[engine] if engine else [],
        )
        if len(candidates_by_url) >= MAX_RESULTS:
            break
    candidates = list(candidates_by_url.values())
    semaphore = asyncio.Semaphore(MAX_CONCURRENCY)
    results = await asyncio.gather(
        *[
            collect_candidate(
                app, candidate, category, request.language, False, semaphore
            )
            for candidate in candidates
        ]
    )
    return {
        "mode": "automatic",
        "query": request.query.strip(),
        "category": category,
        "received": len(request.results),
        "candidates": len(candidates),
        "collected": sum(r["status"] == "collected" for r in results),
        "skipped": sum(r["status"] == "skipped" for r in results),
        "failed": sum(r["status"] == "failed" for r in results),
        "results": results,
    }
