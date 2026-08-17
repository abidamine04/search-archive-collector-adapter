import json
import logging
import os
import threading
import urllib.error
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from urllib.parse import urlsplit

import msgspec
from searx.plugins import Plugin, PluginInfo

LOGGER = logging.getLogger("searx.archive_collector")
COLLECTOR_URL = os.getenv(
    "ARCHIVE_COLLECTOR_URL",
    "http://search-archive-collector:8091/ingest-results",
)
COLLECTOR_API_KEY = os.getenv("COLLECTOR_API_KEY", "")
MAX_RESULTS = 50
MAX_PENDING = 8
EXECUTOR = ThreadPoolExecutor(
    max_workers=2, thread_name_prefix="archive-collector"
)
PENDING_SLOTS = threading.BoundedSemaphore(MAX_PENDING)
REQUEST_RESULTS_KEY = "archive_collector.results"


def clean_text(value) -> str:
    if value is None or value is msgspec.UNSET:
        return ""
    return str(value).strip()


def deliver(payload: dict) -> None:
    try:
        body = json.dumps(payload).encode("utf-8")
        request = urllib.request.Request(
            COLLECTOR_URL,
            data=body,
            method="POST",
            headers={
                "Content-Type": "application/json",
                "X-Collector-Api-Key": COLLECTOR_API_KEY,
            },
        )
        with urllib.request.urlopen(request, timeout=120) as response:
            response.read()
        LOGGER.info(
            "automatic archive handoff completed for query=%r",
            payload.get("query"),
        )
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        LOGGER.warning(
            "automatic archive handoff failed: %s",
            type(exc).__name__,
        )
    finally:
        PENDING_SLOTS.release()


def submit_delivery(payload: dict) -> None:
    if not PENDING_SLOTS.acquire(blocking=False):
        LOGGER.warning("automatic archive handoff queue is full")
        return
    try:
        EXECUTOR.submit(deliver, payload)
    except RuntimeError:
        PENDING_SLOTS.release()
        raise


class ArchiveCollectorPlugin(Plugin):
    id = "archive collector"
    active = True

    def __init__(self, plg_cfg):
        super().__init__(plg_cfg)
        self.info = PluginInfo(
            id=self.id,
            name="Automatic Search Archive",
            description="Archives public search results automatically.",
            preference_section=None,
        )

    def init(self, app) -> bool:
        if not COLLECTOR_API_KEY:
            LOGGER.error("COLLECTOR_API_KEY is not configured")
            return False
        return True

    def pre_search(self, request, search) -> bool:
        if request.headers.get("X-Archive-Collector-Internal") == "1":
            request.environ[REQUEST_RESULTS_KEY] = None
            return True
        request.environ[REQUEST_RESULTS_KEY] = []
        return True

    def on_result(self, request, search, result) -> bool:
        captured = request.environ.get(REQUEST_RESULTS_KEY)
        if captured is None or len(captured) >= MAX_RESULTS:
            return True
        url = clean_text(getattr(result, "url", ""))
        if not url or urlsplit(url).scheme not in {"http", "https"}:
            return True
        engine = clean_text(getattr(result, "engine", ""))
        if engine.lower().startswith("local archive"):
            return True
        captured.append(
            {
                "url": url,
                "title": clean_text(getattr(result, "title", "")),
                "snippet": clean_text(getattr(result, "content", "")),
                "engine": engine,
            }
        )
        return True

    def post_search(self, request, search):
        captured = request.environ.get(REQUEST_RESULTS_KEY)
        if not captured:
            return None
        query = clean_text(request.form.get("q"))
        if not query:
            return None
        raw_category = clean_text(
            request.form.get("categories", "general")
        ).lower()
        category = raw_category.split(",", 1)[0] or "general"
        language = clean_text(request.form.get("language", "all")) or "all"
        try:
            safe_search = int(request.form.get("safesearch", 0))
        except (TypeError, ValueError):
            safe_search = 0
        submit_delivery(
            {
                "query": query[:500],
                "category": category[:50],
                "language": language[:32],
                "safe_search": max(0, min(safe_search, 2)),
                "results": captured,
            }
        )
        return None
