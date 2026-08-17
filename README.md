# Search Archive Collector Adapter

Validated on-demand collector for the local SearXNG, Qdrant, Valkey and Search
Archive Adapter stack.

## What it does

The collector automatically receives the results of every ordinary SearXNG
search through the included post-search plugin. It excludes archive-only
feedback results, canonicalizes and deduplicates result URLs, fetches supported
public pages, extracts readable text and submits documents to the Search Archive
Adapter. The authenticated explicit collection endpoint remains available.
For successful pages with insufficient direct HTTP text, the collector calls
the restricted CloakBrowser renderer and archives the rendered text.

## API

- `GET /health`
- `POST /collect`
- `POST /ingest-results` for the SearXNG plugin
- Header: `X-Collector-Api-Key`

Example request body:

```json
{
  "query": "Python programming language documentation",
  "category": "it",
  "limit": 2,
  "language": "en",
  "safe_search": 1,
  "force": false
}
```

## Required configuration

- `ARCHIVE_API_KEY`
- `COLLECTOR_API_KEY`
- SearXNG at `http://searxng:8080`
- Search Archive Adapter at `http://search-archive-adapter:8090`
- Valkey database 1 at `valkey://valkey:6379/1`
- Docker network `agent-core`

No secrets are included in this package.

## Installation

1. Copy this directory to `/opt/agent-stack/search-archive-collector`.
2. Copy the included SearXNG plugin to
   `/opt/agent-stack/searxng/plugins/archive_collector.py`.
3. Add a random 32-byte hexadecimal `COLLECTOR_API_KEY` to `.env`.
4. Merge `compose.service.yaml` into the existing Compose file.
5. Merge `searxng.settings.snippet.yaml` into SearXNG settings.
6. Run `docker compose config --quiet`.
7. Rebuild the collector and recreate SearXNG.
8. Verify `http://192.168.90.129:8091/health`.

## Security behavior

- Independent API-key authentication with constant-time comparison.
- HTTP and HTTPS only; credentials embedded in URLs are rejected.
- Loopback, private, link-local, multicast, reserved and unspecified
  destinations are blocked.
- Every redirect destination is revalidated; maximum five redirects.
- HTML, XHTML and plain text only.
- Default 2 MB response limit and 200,000-character archive limit.
- Maximum four concurrent fetches and a shared two-second per-domain delay.
- Successful URL deduplication for 24 hours; failures are retryable.
- Archive-only SearXNG results are excluded to prevent feedback loops.
- Internal explicit collector searches carry a suppression header, preventing
  recursive automatic handoffs.
- CloakBrowser is used only as an internal extraction fallback after direct
  HTTP succeeds but yields insufficient text.
- Hardened read-only container with all capabilities dropped.

## Validation record

Validated on 2026-08-17 with Python 3.13 slim, SearXNG, Valkey 8, Qdrant
v1.19.0 and the tested Search Archive Adapter.

Passed:

- Docker image build and service health;
- missing-key rejection (`401`);
- invalid-category rejection (`422`);
- live SearXNG JSON search;
- public HTML extraction and archive ingestion;
- forced unchanged-content re-collection;
- Valkey success deduplication;
- failed-result isolation (`403` did not block successful results);
- failed URLs did not receive success markers;
- `it` category propagation and category-specific archive search;
- private, Docker-network and link-local address blocking;
- local-archive feedback detection;
- Qdrant active state and seven-day maintainer schedule.
- automatic collection from an ordinary SearXNG HTML search with no manual
  collector call;
- 14 new archive records from the automatic RFC 9110 validation search;
- relevant automatically collected records returned by direct archive search.
- browser fallback collection of the JavaScript test page
  `https://quotes.toscrape.com/js/`;
- collector response identified `renderer: cloakbrowser`;
- rendered quotation text was stored and searchable.

## Current limitation

This version does not extract PDF, image, audio or video content. Unsupported
content types are returned as independent failed results and do not abort other
candidate collection.
