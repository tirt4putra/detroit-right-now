"""Thin wrappers around Tavily search + extract used by the refresh jobs and the chat agent."""

from __future__ import annotations

from tavily import TavilyClient

_client: TavilyClient | None = None


def client() -> TavilyClient:
    global _client
    if _client is None:
        _client = TavilyClient()
    return _client


def search(query: str, *, time_range: str | None = None, include_domains: list[str] | None = None,
           max_results: int = 5, depth: str = "advanced") -> dict:
    kwargs: dict = {"query": query, "search_depth": depth, "max_results": max_results}
    if time_range:
        kwargs["time_range"] = time_range
    if include_domains:
        kwargs["include_domains"] = include_domains
    return client().search(**kwargs)


def extract(urls: list[str]) -> dict:
    return client().extract(urls=urls[:20])


def gather(queries: list[dict], *, max_urls: int = 12, chars_per_page: int = 7000) -> tuple[str, list[str]]:
    """Run several searches, extract the best unique URLs, return (corpus_text, urls)."""
    seen: dict[str, dict] = {}
    for q in queries:
        try:
            res = search(**q)
        except Exception as exc:  # noqa: BLE001
            print(f"  search failed for {q['query']!r}: {exc}")
            continue
        print(f"  search {q['query']!r}: {len(res.get('results', []))} results")
        for r in res.get("results", []):
            url = r.get("url")
            if url and (url not in seen or r.get("score", 0) > seen[url].get("score", 0)):
                seen[url] = r
    ranked = sorted(seen.values(), key=lambda r: r.get("score", 0), reverse=True)[:max_urls]
    urls = [r["url"] for r in ranked]

    pages: dict[str, str] = {}
    if urls:
        try:
            ex = extract(urls)
            for item in ex.get("results", []):
                pages[item["url"]] = (item.get("raw_content") or "")[:chars_per_page]
        except Exception as exc:  # noqa: BLE001
            print(f"  extract failed: {exc}")
    print(f"  extracted {len(pages)} of {len(urls)} pages")

    parts = []
    for r in ranked:
        body = pages.get(r["url"]) or r.get("content", "")
        parts.append(f"### SOURCE {r['url']}\nTitle: {r.get('title', '')}\n{body}\n")
    return "\n".join(parts), urls
