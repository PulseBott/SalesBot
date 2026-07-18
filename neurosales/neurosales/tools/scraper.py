"""
neurosales/tools/scraper.py
────────────────────────────
Company page scraper.
Primary: Firecrawl (better markdown extraction).
Fallback: requests + BeautifulSoup.
"""

import asyncio
import logging
import re
from dataclasses import dataclass, field
from typing import List, Optional

import requests
from bs4 import BeautifulSoup

from neurosales.core.config import settings
from neurosales.schemas.models import Evidence
from neurosales.utils import make_evidence

logger = logging.getLogger("NeuroSales.Scraper")

# ── Firecrawl init (optional) ────────────────────────────────────────
try:
    from firecrawl import FirecrawlApp
    _firecrawl = FirecrawlApp(api_key=settings.firecrawl_api_key) \
        if settings.firecrawl_api_key else None
except Exception:
    _firecrawl = None

SCRAPE_HEADERS = {
    "User-Agent": "Mozilla/5.0 (compatible; NeuroSalesBot/4.0; research-agent)",
    "Accept": "text/html,application/xhtml+xml",
}


# ── Data class ────────────────────────────────────────────────────────

@dataclass
class PageData:
    url:          str
    page_type:    str
    text_content: str
    headings:     List[str]
    links:        List[str]
    meta_desc:    str
    success:      bool
    source:       str   # firecrawl | requests | failed

    def to_evidence(self) -> Evidence:
        return make_evidence(
            url=self.url,
            source_type="scraped_page",
            excerpt=self.text_content[:200],
            weight=1.5,
        )


# ── Scrape implementations ────────────────────────────────────────────

def _scrape_requests(url: str, page_type: str) -> Optional[PageData]:
    try:
        resp = requests.get(url, headers=SCRAPE_HEADERS, timeout=10)
        if resp.status_code == 404:
            return None
        resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "lxml")
        for tag in soup(["script", "style", "nav", "footer", "header"]):
            tag.decompose()
        text     = " ".join(soup.get_text(separator=" ", strip=True).split())
        headings = [h.get_text(strip=True) for h in soup.find_all(["h1", "h2", "h3"])[:10]]
        links    = [a.get("href", "") for a in soup.find_all("a", href=True)][:30]
        meta     = soup.find("meta", attrs={"name": "description"})
        meta_desc = meta["content"] if meta and meta.get("content") else ""
        return PageData(
            url=url, page_type=page_type,
            text_content=text[:4000], headings=headings,
            links=links, meta_desc=meta_desc,
            success=True, source="requests",
        )
    except Exception as e:
        logger.warning(f"Scrape failed {url}: {e}")
        return PageData(
            url=url, page_type=page_type,
            text_content="", headings=[], links=[],
            meta_desc="", success=False, source="failed",
        )


def _scrape_firecrawl(url: str, page_type: str) -> PageData:
    if not _firecrawl:
        return _scrape_requests(url, page_type)
    try:
        result  = _firecrawl.scrape_url(url, params={"formats": ["markdown"]})
        content = ""
        if isinstance(result, dict):
            content = result.get("markdown", "") or result.get("content", "")
        elif hasattr(result, "markdown"):
            content = result.markdown or ""
        if not content:
            return _scrape_requests(url, page_type)
        text     = re.sub(r"[\t ]+", " ", re.sub(r"\n{3,}", "\n\n", content))
        headings = re.findall(r"^#{1,3}\s+(.+)$", content, re.MULTILINE)[:10]
        return PageData(
            url=url, page_type=page_type,
            text_content=text[:4000], headings=headings,
            links=[], meta_desc="",
            success=True, source="firecrawl",
        )
    except Exception:
        return _scrape_requests(url, page_type)


# ── Async scrape orchestration ────────────────────────────────────────

async def scrape_company_pages(domain: str) -> List[PageData]:
    page_map = {
        "homepage": f"https://{domain}",
        "about":    f"https://{domain}/about",
        "careers":  f"https://{domain}/careers",
        "pricing":  f"https://{domain}/pricing",
        "blog":     f"https://{domain}/blog",
        "team":     f"https://{domain}/team",
    }
    pages      = list(page_map.items())[: settings.max_pages_to_scrape]
    loop       = asyncio.get_event_loop()
    scrape_fn  = _scrape_firecrawl if _firecrawl else _scrape_requests
    tasks      = [loop.run_in_executor(None, scrape_fn, url, ptype) for ptype, url in pages]
    results    = await asyncio.gather(*tasks, return_exceptions=True)
    pages_out  = [r for r in results if isinstance(r, PageData)]
    success    = sum(1 for p in pages_out if p.success)
    logger.info(f"🕸️  Scraped {success}/{len(pages_out)} pages for {domain}")
    return pages_out
