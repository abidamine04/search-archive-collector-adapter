import asyncio
import hashlib
import uuid
from urllib.parse import urlsplit

from valkey.asyncio import Valkey

from app.config import DEDUP_TTL, DOMAIN_DELAY, FETCH_TIMEOUT, VALKEY_URL

DONE_PREFIX = "collector:done:"
LOCK_PREFIX = "collector:lock:"
DOMAIN_PREFIX = "collector:domain:"


def create_valkey_client() -> Valkey:
    return Valkey.from_url(VALKEY_URL, decode_responses=True)


def url_digest(url: str) -> str:
    return hashlib.sha256(url.encode("utf-8")).hexdigest()


def domain_digest(url: str) -> str:
    hostname = (urlsplit(url).hostname or "").lower()
    return hashlib.sha256(hostname.encode("utf-8")).hexdigest()


async def claim_url(
    client: Valkey, url: str, force: bool = False
) -> str | None:
    digest = url_digest(url)
    done_key = f"{DONE_PREFIX}{digest}"
    lock_key = f"{LOCK_PREFIX}{digest}"
    if not force and await client.exists(done_key):
        return None
    token = uuid.uuid4().hex
    acquired = await client.set(
        lock_key, token, nx=True, ex=max(FETCH_TIMEOUT * 3, 60)
    )
    if not acquired:
        return None
    return token


async def release_claim(client: Valkey, url: str, token: str) -> None:
    lock_key = f"{LOCK_PREFIX}{url_digest(url)}"
    script = """
    if redis.call("GET", KEYS[1]) == ARGV[1] then
        return redis.call("DEL", KEYS[1])
    end
    return 0
    """
    await client.eval(script, 1, lock_key, token)


async def mark_collected(client: Valkey, url: str, token: str) -> None:
    digest = url_digest(url)
    await client.set(f"{DONE_PREFIX}{digest}", "1", ex=DEDUP_TTL)
    await release_claim(client, url, token)


async def wait_for_domain_slot(client: Valkey, url: str) -> None:
    slot_key = f"{DOMAIN_PREFIX}{domain_digest(url)}"
    maximum_attempts = max(FETCH_TIMEOUT * 4, 4)
    for _ in range(maximum_attempts):
        acquired = await client.set(
            slot_key, "1", nx=True, ex=DOMAIN_DELAY
        )
        if acquired:
            return
        await asyncio.sleep(0.25)
    raise TimeoutError("Domain throttle wait expired")
