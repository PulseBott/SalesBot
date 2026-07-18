"""
neurosales/tools/search.py
───────────────────────────
Web search via Tavily + source deduplication.
All search calls are sync-wrapped so they can be used
with asyncio.run_in_executor() by the orchestrator.
"""

import asyncio
import logging
from dataclasses import dataclass, field
from typing import List, Set

from tavily import TavilyClient
from tenacity import retry, stop_after_attempt, wait_exponential

from neurosales.core.config import settings
from neurosales.schemas.models import Evidence
from neurosales.utils import make_evidence, url_hash

logger = logging.getLogger("NeuroSales.Search")

tavily_client = TavilyClient(api_key=settings.tavily_api_key)


# ── Data classes ─────────────────────────────────────────────────────

@dataclass
class SearchResult:
    query:       str
    url:         str
    title:       str
    content:     str
    score:       float
    answer:      str
    source_hash: str = field(default="")

    def __post_init__(self):
        self.source_hash = url_hash(self.url)

    def to_evidence(self) -> Evidence:
        return make_evidence(
            url=self.url,
            source_type="web_search",
            excerpt=self.content[:200],
            weight=min(2.0, 0.5 + self.score),
        )


# ── Source deduplication ──────────────────────────────────────────────

class SourceDeduplicator:
    def __init__(self):
        self._seen_hashes: Set[str] = set()
        self._seen_urls:   Set[str] = set()

    def is_duplicate(self, url: str) -> bool:
        h = url_hash(url)
        if h in self._seen_hashes or url in self._seen_urls:
            return True
        self._seen_hashes.add(h)
        self._seen_urls.add(url)
        return False

    def filter_new(self, results: List[SearchResult]) -> List[SearchResult]:
        return [r for r in results if not self.is_duplicate(r.url)]

    @property
    def seen_count(self) -> int:
        return len(self._seen_urls)


# ── Search execution ──────────────────────────────────────────────────

@retry(stop=stop_after_attempt(3), wait=wait_exponential(min=2, max=8))
def _single_search(query: str) -> List[SearchResult]:
    try:
        response = tavily_client.search(
            query=query,
            search_depth="advanced",
            max_results=settings.max_results_per_query,
            include_answer=True,
        )
        answer_text = response.get("answer", "")[:300]
        results = []
        for r in response.get("results", []):
            results.append(
                SearchResult(
                    query=query,
                    url=r.get("url", ""),
                    title=r.get("title", ""),
                    content=r.get("content", "")[:500],
                    score=r.get("score", 0.5),
                    answer=answer_text,
                )
            )
        return results
    except Exception as e:
        logger.warning(f"Search failed '{query}': {e}")
        return []


async def run_searches(
    queries: List[str],
    deduplicator: SourceDeduplicator = None,
) -> List[SearchResult]:
    """Run all queries concurrently and return deduplicated results."""
    loop    = asyncio.get_event_loop()
    tasks   = [loop.run_in_executor(None, _single_search, q) for q in queries]
    batches = await asyncio.gather(*tasks, return_exceptions=True)

    all_results: List[SearchResult] = []
    for batch in batches:
        if isinstance(batch, list):
            all_results.extend(batch)

    if deduplicator:
        new_results = deduplicator.filter_new(all_results)
        logger.info(
            f"🔍 Search: {len(all_results)} results → {len(new_results)} unique"
        )
        return new_results

    logger.info(f"🔍 Search: {len(all_results)} results")
    return all_results
