import os


def positive_int(name: str, default: int) -> int:
    raw_value = os.getenv(name, str(default))
    try:
        value = int(raw_value)
    except ValueError as exc:
        raise RuntimeError(f"{name} must be an integer") from exc
    if value < 1:
        raise RuntimeError(f"{name} must be greater than zero")
    return value


SEARXNG_URL = os.getenv("SEARXNG_URL", "http://searxng:8080").rstrip("/")
ARCHIVE_ADAPTER_URL = os.getenv(
    "ARCHIVE_ADAPTER_URL", "http://search-archive-adapter:8090"
).rstrip("/")
RENDERER_URL = os.getenv(
    "RENDERER_URL", "http://search-browser-renderer:8092"
).rstrip("/")
RENDERER_API_KEY = os.getenv("RENDERER_API_KEY", "").strip()
ARCHIVE_API_KEY = os.getenv("ARCHIVE_API_KEY", "").strip()
COLLECTOR_API_KEY = os.getenv("COLLECTOR_API_KEY", "").strip()
VALKEY_URL = os.getenv("VALKEY_URL", "valkey://valkey:6379/1").strip()
SEARCH_TIMEOUT = positive_int("COLLECTOR_SEARCH_TIMEOUT", 20)
FETCH_TIMEOUT = positive_int("COLLECTOR_FETCH_TIMEOUT", 20)
MAX_RESULTS = positive_int("COLLECTOR_MAX_RESULTS", 20)
MAX_CONCURRENCY = positive_int("COLLECTOR_MAX_CONCURRENCY", 4)
MAX_RESPONSE_BYTES = positive_int("COLLECTOR_MAX_RESPONSE_BYTES", 2_000_000)
MAX_CONTENT_CHARS = positive_int("COLLECTOR_MAX_CONTENT_CHARS", 200_000)
MIN_DIRECT_CONTENT_CHARS = positive_int(
    "COLLECTOR_MIN_DIRECT_CONTENT_CHARS", 250
)
DEDUP_TTL = positive_int("COLLECTOR_DEDUP_TTL", 86_400)
DOMAIN_DELAY = positive_int("COLLECTOR_DOMAIN_DELAY", 2)

ALLOWED_CATEGORIES = {
    "general",
    "images",
    "videos",
    "news",
    "map",
    "music",
    "it",
    "science",
    "files",
    "social media",
}

if not ARCHIVE_API_KEY:
    raise RuntimeError("ARCHIVE_API_KEY is required")
if not RENDERER_API_KEY:
    raise RuntimeError("RENDERER_API_KEY is required")
if not COLLECTOR_API_KEY:
    raise RuntimeError("COLLECTOR_API_KEY is required")
if MAX_RESULTS > 50:
    raise RuntimeError("COLLECTOR_MAX_RESULTS cannot exceed 50")
if MAX_CONCURRENCY > 10:
    raise RuntimeError("COLLECTOR_MAX_CONCURRENCY cannot exceed 10")
