from dataclasses import dataclass

import httpx

from app.config import MAX_RESULTS, SEARCH_TIMEOUT, SEARXNG_URL
from app.url_tools import canonicalize_url


@dataclass
class SearchCandidate:
    url: str
    title: str
    snippet: str
    engines: list[str]


def result_engines(result: dict) -> list[str]:
    raw_engines = result.get("engines")
    if isinstance(raw_engines, list):
        engines = [
            str(engine).strip()
            for engine in raw_engines
            if str(engine).strip()
        ]
    else:
        single_engine = str(result.get("engine") or "").strip()
        engines = [single_engine] if single_engine else []
    return sorted(set(engines))


def is_archive_only_result(engines: list[str]) -> bool:
    if not engines:
        return False
    return all(
        engine.lower().startswith("local archive") for engine in engines
    )


async def search_searxng(
    client: httpx.AsyncClient,
    query: str,
    category: str,
    limit: int,
    language: str,
    safe_search: int,
) -> list[SearchCandidate]:
    response = await client.get(
        f"{SEARXNG_URL}/search",
        headers={
            "X-Archive-Collector-Internal": "1",
        },
        params={
            "q": query,
            "format": "json",
            "categories": category,
            "language": language,
            "safesearch": safe_search,
        },
        timeout=SEARCH_TIMEOUT,
    )
    response.raise_for_status()
    raw_results = response.json().get("results", [])
    candidates = []
    seen_urls = set()
    for result in raw_results:
        raw_url = str(result.get("url") or "").strip()
        if not raw_url:
            continue
        engines = result_engines(result)
        if is_archive_only_result(engines):
            continue
        try:
            canonical_url = canonicalize_url(raw_url)
        except ValueError:
            continue
        if canonical_url in seen_urls:
            continue
        seen_urls.add(canonical_url)
        candidates.append(
            SearchCandidate(
                url=canonical_url,
                title=str(result.get("title") or canonical_url).strip()[:1000],
                snippet=str(result.get("content") or "").strip()[:2000],
                engines=engines,
            )
        )
        if len(candidates) >= min(limit, MAX_RESULTS):
            break
    return candidates
