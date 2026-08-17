from dataclasses import dataclass
from urllib.parse import urljoin

import httpx
from bs4 import BeautifulSoup

from app.config import MAX_CONTENT_CHARS, MAX_RESPONSE_BYTES
from app.url_tools import validate_public_url

MAX_REDIRECTS = 5
ALLOWED_CONTENT_TYPES = {
    "text/html",
    "application/xhtml+xml",
    "text/plain",
}


@dataclass
class CollectedPage:
    original_url: str
    final_url: str
    title: str
    content: str
    http_status: int
    renderer: str = "httpx"


class CollectionFailure(Exception):
    def __init__(self, message: str, http_status: int | None = None) -> None:
        super().__init__(message)
        self.http_status = http_status


def extract_page(
    raw_content: bytes,
    content_type: str,
    encoding: str,
    original_url: str,
    final_url: str,
    fallback_title: str,
    status_code: int,
) -> CollectedPage:
    text = raw_content.decode(encoding, errors="replace")
    if content_type == "text/plain":
        title = fallback_title.strip() or final_url
        content = text.strip()
    else:
        soup = BeautifulSoup(text, "html.parser")
        for element in soup(["script", "style", "noscript", "template", "svg"]):
            element.decompose()
        extracted_title = (
            soup.title.get_text(" ", strip=True) if soup.title else ""
        )
        title = extracted_title or fallback_title.strip() or final_url
        content = " ".join(soup.get_text(" ", strip=True).split())
    if not content:
        raise CollectionFailure("Fetched page contains no text", status_code)
    return CollectedPage(
        original_url=original_url,
        final_url=final_url,
        title=title[:1000],
        content=content[:MAX_CONTENT_CHARS],
        http_status=status_code,
    )


async def fetch_page(
    client: httpx.AsyncClient, url: str, fallback_title: str
) -> CollectedPage:
    original_url = await validate_public_url(url)
    current_url = original_url
    for redirect_count in range(MAX_REDIRECTS + 1):
        try:
            current_url = await validate_public_url(current_url)
        except ValueError as exc:
            raise CollectionFailure(str(exc)) from exc
        try:
            async with client.stream(
                "GET",
                current_url,
                follow_redirects=False,
                headers={
                    "User-Agent": "SearchArchiveCollector/1.0",
                    "Accept": "text/html,application/xhtml+xml,text/plain;q=0.9",
                },
            ) as response:
                if response.is_redirect:
                    location = response.headers.get("location")
                    if not location:
                        raise CollectionFailure(
                            "Redirect has no location", response.status_code
                        )
                    if redirect_count >= MAX_REDIRECTS:
                        raise CollectionFailure(
                            "Too many redirects", response.status_code
                        )
                    current_url = urljoin(current_url, location)
                    continue
                if response.status_code >= 400:
                    raise CollectionFailure(
                        f"Remote server returned HTTP {response.status_code}",
                        response.status_code,
                    )
                content_type = (
                    response.headers.get("content-type", "")
                    .split(";", 1)[0]
                    .strip()
                    .lower()
                )
                if content_type not in ALLOWED_CONTENT_TYPES:
                    raise CollectionFailure(
                        f"Unsupported content type: {content_type or 'missing'}",
                        response.status_code,
                    )
                chunks = []
                total_bytes = 0
                async for chunk in response.aiter_bytes():
                    total_bytes += len(chunk)
                    if total_bytes > MAX_RESPONSE_BYTES:
                        raise CollectionFailure(
                            "Response exceeds size limit", response.status_code
                        )
                    chunks.append(chunk)
                return extract_page(
                    raw_content=b"".join(chunks),
                    content_type=content_type,
                    encoding=response.encoding or "utf-8",
                    original_url=original_url,
                    final_url=current_url,
                    fallback_title=fallback_title,
                    status_code=response.status_code,
                )
        except httpx.HTTPError as exc:
            raise CollectionFailure(type(exc).__name__) from exc
    raise CollectionFailure("Redirect processing failed")
