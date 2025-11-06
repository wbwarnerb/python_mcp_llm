#!/usr/bin/env python3
"""
MCP Server: Web + News Search via DuckDuckGo

Tools exposed:
- web_search(query, max_results=5, region="wt-wt", timelimit=None, safesearch="moderate")
- news_search(query, max_results=10, timelimit="d")  # d=day, w=week, m=month, y=year

Notes:
- Uses MCP "stdio" transport (perfect for LM Studio).
- No stdout logging! (MCP uses stdout for JSON-RPC). All logs go to stderr.
"""

import os
import sys
import logging
from typing import Any, List, Dict, Optional

from ddgs import DDGS

# Optional fallback scraper (for robustness)
import requests
from bs4 import BeautifulSoup

from typing import Any, List, Dict, Optional, Tuple
import os, logging, sys, time
import urllib.parse
import requests
from bs4 import BeautifulSoup


def _env_truthy(name: str, default: bool = False) -> bool:
    v = os.getenv(name)
    if v is None:
        return default
    return v.strip().lower() in ("1", "true", "yes", "y", "on")


def _ddg() -> DDGS:
    proxy = os.getenv("DDGS_PROXY")  # e.g. socks5h://127.0.0.1:9150
    verify = _env_truthy("DDGS_VERIFY", True)
    # Shorter timeouts; tune as needed
    return DDGS(proxy=proxy, timeout=20, verify=verify)


def _ddg_lite_fallback(query: str, max_results: int = 10) -> List[Dict[str, Any]]:
    """
    Fallback: scrape DuckDuckGo's lightweight HTML.
    NOTE: Obey site terms for your jurisdiction; add your own politeness & rate limits.
    """
    url = "https://duckduckgo.com/html/"
    params = {"q": query}
    headers = {
        "User-Agent": "Mozilla/5.0 (MCP-Search/1.0)",
        "Accept-Language": "en-US,en;q=0.9",
    }
    try:
        r = requests.get(url, params=params, headers=headers, timeout=20)
        if r.status_code != 200 or not r.text:
            logging.warning(f"[fallback] bad status={r.status_code}")
            return []
        soup = BeautifulSoup(r.text, "html.parser")
        results = []
        for res in soup.select(".result"):
            a = res.select_one("a.result__a")
            if not a:
                continue
            title = a.get_text(strip=True)
            href = a.get("href") or ""
            snippet_el = res.select_one(".result__snippet")
            snippet = snippet_el.get_text(" ", strip=True) if snippet_el else ""
            if title and href:
                results.append({"title": title, "url": href, "snippet": snippet})
            if len(results) >= max_results:
                break
        logging.info(f"[fallback] {len(results)} results for query={query!r}")
        return results
    except Exception as e:
        logging.error(f"[fallback] exception: {e}")
        return []


# Logging must NOT go to stdout in stdio mode.
logging.basicConfig(stream=sys.stderr, level=logging.INFO, format="%(levelname)s: %(message)s")

# MCP SDK (FastMCP keeps things clean with type hints + docstrings)
from mcp.server.fastmcp import FastMCP

# Search backend
try:
    # Package name on PyPI is still "duckduckgo-search" but exposes DDGS
    from duckduckgo_search import DDGS
except Exception as e:
    logging.error("duckduckgo-search is not installed. Run: pip install duckduckgo-search")
    raise

mcp = FastMCP("web-search")

def _ddg() -> DDGS:
    """Create a DDGS client, honoring optional proxy env var."""
    proxy = os.getenv("DDGS_PROXY")  # e.g. "socks5h://127.0.0.1:9150" or "tb" for Tor Browser
    # Shorter timeouts help avoid long hangs; increase if you like.
    return DDGS(proxy=proxy, timeout=20, verify=True)

@mcp.tool()
def web_search(
    query: str,
    max_results: Any = 5,
    region: str = "us-en",               # more reliable default than "wt-wt"
    timelimit: Optional[str] = None,     # 'd','w','m','y' or None
    safesearch: str = "moderate",
) -> List[Dict[str, Any]]:
    """General web search."""
    # Coerce types
    try:
        max_results = max(1, int(max_results))
    except (TypeError, ValueError):
        max_results = 5

    q = (query or "").strip()
    if not q:
        return []

    # Primary: DDG API
    try:
        ddg = _ddg()
        items = ddg.text(
            keywords=q,
            region=region,
            safesearch=safesearch,
            timelimit=timelimit,
            max_results=max_results,
        ) or []
        results = [
            {
                "title": it.get("title") or it.get("raw_title") or "",
                "url": it.get("href") or it.get("url") or "",
                "snippet": it.get("body") or it.get("snippet") or "",
            }
            for it in items
        ]
        if results:
            logging.info(f"[web_search] {len(results)} results via DDG API")
            return results
        logging.warning("[web_search] DDG API returned 0 results; trying fallback")
    except Exception as e:
        logging.warning(f"[web_search] DDG API error: {e}; trying fallback")

    # Fallback: scrape lite HTML
    return _ddg_lite_fallback(q, max_results=max_results)


@mcp.tool()
def news_search(
    query: str,
    max_results: Any = 10,
    timelimit: str = "d",
    region: str = "us-en",
    safesearch: str = "moderate",
) -> List[Dict[str, Any]]:
    """News search."""
    try:
        max_results = max(1, int(max_results))
    except (TypeError, ValueError):
        max_results = 10

    q = (query or "").strip()
    if not q:
        return []

    # Primary: DDG news
    try:
        ddg = _ddg()
        items = ddg.news(
            keywords=q,
            region=region,
            safesearch=safesearch,
            timelimit=timelimit,
            max_results=max_results,
        ) or []
        results = [
            {
                "title": it.get("title") or "",
                "url": it.get("url") or "",
                "snippet": it.get("body") or it.get("excerpt") or "",
                "source": it.get("source") or "",
                "published": it.get("date") or it.get("published") or "",
            }
            for it in items
        ]
        if results:
            logging.info(f"[news_search] {len(results)} results via DDG news")
            return results
        logging.warning("[news_search] DDG news returned 0; falling back to web_search")
    except Exception as e:
        logging.warning(f"[news_search] DDG news error: {e}; falling back to web_search")

    # Fallback: just do a web search with the same query (often surfaces news articles)
    return web_search(q, max_results=max_results, region=region, timelimit=timelimit, safesearch=safesearch)


def main() -> None:
    # Run as a stdio MCP server (LM Studio launches it as a subprocess)
    mcp.run(transport="stdio")

if __name__ == "__main__":
    main()
