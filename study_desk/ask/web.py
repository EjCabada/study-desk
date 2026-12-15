"""Web lookup and CLI source display."""

from __future__ import annotations

import html
import json
import re
import urllib.parse
import urllib.request
from typing import Dict, List, Sequence

from study_desk.ask.display import C_BOLD, C_DIM, C_MAGENTA, C_RESET


WEB_USER_AGENT = "vault-ask/1.0 (local study CLI)"


def _strip_html(raw: str) -> str:
    txt = re.sub(r"<[^>]+>", " ", raw or "")
    txt = html.unescape(txt)
    return re.sub(r"\s+", " ", txt).strip()


def _parse_ddg_html(raw_html: str, max_results: int = 3) -> List[Dict[str, str]]:
    """Extract compact search results from DuckDuckGo HTML fallback."""
    results: List[Dict[str, str]] = []
    link_re = re.compile(
        r'<a[^>]*class="[^"]*result__a[^"]*"[^>]*href="([^"]*)"[^>]*>(.*?)</a>',
        re.IGNORECASE | re.DOTALL,
    )
    snip_re = re.compile(
        r'<a[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</a>|'
        r'<div[^>]*class="[^"]*result__snippet[^"]*"[^>]*>(.*?)</div>',
        re.IGNORECASE | re.DOTALL,
    )
    links = list(link_re.finditer(raw_html or ""))
    snips = list(snip_re.finditer(raw_html or ""))
    for idx, m in enumerate(links):
        href = html.unescape(m.group(1)).strip()
        if "uddg=" in href:
            qs = urllib.parse.parse_qs(urllib.parse.urlsplit(href).query)
            if qs.get("uddg"):
                href = qs["uddg"][0]
        title = _strip_html(m.group(2))
        snippet = ""
        if idx < len(snips):
            snippet = _strip_html(snips[idx].group(1) or snips[idx].group(2) or "")
        if title and (snippet or href):
            results.append({
                "source": "DuckDuckGo",
                "title": title,
                "snippet": snippet[:450] if snippet else title,
                "url": href,
            })
        if len(results) >= max_results:
            break
    return results


def _http_get_text(url: str, timeout: float = 8.0) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": WEB_USER_AGENT})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return resp.read().decode("utf-8", errors="replace")


def web_lookup(query: str, max_results: int = 3, timeout: float = 8.0) -> List[Dict[str, str]]:
    """Zero-API-key stdlib web lookup (Wikipedia API + DuckDuckGo Instant Answer / HTML)."""
    q = (query or "").strip()
    if not q:
        return []

    results: List[Dict[str, str]] = []
    seen_titles = set()

    # 1. Wikipedia opensearch + REST summary
    try:
        os_url = (
            "https://en.wikipedia.org/w/api.php?action=opensearch&limit=2&namespace=0&format=json&search="
            + urllib.parse.quote(q)
        )
        os_data = json.loads(_http_get_text(os_url, timeout=timeout))
        titles = os_data[1] if isinstance(os_data, list) and len(os_data) > 1 and isinstance(os_data[1], list) else []
        for wt in titles[:2]:
            slug = urllib.parse.quote(str(wt).replace(" ", "_"), safe="")
            sum_url = f"https://en.wikipedia.org/api/rest_v1/page/summary/{slug}"
            try:
                s_obj = json.loads(_http_get_text(sum_url, timeout=timeout))
            except Exception:
                continue
            extract = str(s_obj.get("extract") or "").strip()
            title = str(s_obj.get("title") or wt).strip()
            page_url = str(
                ((s_obj.get("content_urls") or {}).get("desktop") or {}).get("page")
                or f"https://en.wikipedia.org/wiki/{slug}"
            )
            if extract and title.lower() not in seen_titles:
                seen_titles.add(title.lower())
                if len(extract) > 520:
                    extract = extract[:517].rstrip() + "..."
                results.append({
                    "source": "Wikipedia",
                    "title": title,
                    "snippet": extract,
                    "url": page_url,
                })
                if len(results) >= max_results:
                    return results
    except Exception:
        pass

    # 2. DuckDuckGo Instant Answer JSON
    try:
        ddg_url = (
            "https://api.duckduckgo.com/?q="
            + urllib.parse.quote(q)
            + "&format=json&no_html=1&skip_disambig=1"
        )
        ddg_obj = json.loads(_http_get_text(ddg_url, timeout=timeout))
        abs_txt = str(ddg_obj.get("AbstractText") or "").strip()
        heading = str(ddg_obj.get("Heading") or q).strip()
        abs_url = str(ddg_obj.get("AbstractURL") or "").strip()
        if abs_txt and heading.lower() not in seen_titles:
            seen_titles.add(heading.lower())
            results.append({
                "source": "DuckDuckGo",
                "title": heading,
                "snippet": abs_txt[:520],
                "url": abs_url,
            })
        if len(results) < max_results:
            for item in ddg_obj.get("RelatedTopics") or []:
                if not isinstance(item, dict):
                    continue
                txt = str(item.get("Text") or "").strip()
                first_url = str(item.get("FirstURL") or "").strip()
                if txt:
                    t_lbl = txt.split(" - ", 1)[0][:80]
                    if t_lbl.lower() not in seen_titles:
                        seen_titles.add(t_lbl.lower())
                        results.append({
                            "source": "DuckDuckGo",
                            "title": t_lbl,
                            "snippet": txt[:450],
                            "url": first_url,
                        })
                if len(results) >= max_results:
                    break
    except Exception:
        pass

    # 3. DuckDuckGo HTML fallback when APIs returned nothing
    if not results:
        try:
            html_url = "https://html.duckduckgo.com/html/?q=" + urllib.parse.quote(q)
            raw_html = _http_get_text(html_url, timeout=timeout)
            results.extend(_parse_ddg_html(raw_html, max_results=max_results))
        except Exception:
            pass

    return results[:max_results]


def print_web_sources(web_results: Sequence[Dict[str, str]], show_snippets: bool = False) -> None:
    if not web_results:
        print(f"{C_DIM}(No web lookup results retrieved; continuing with local vault only.){C_RESET}")
        return
    print(f"\n{C_MAGENTA}Web Sources:{C_RESET}")
    for idx, item in enumerate(web_results, 1):
        url_part = f" — {item['url']}" if item.get("url") else ""
        print(f"  {C_BOLD}[W{idx}]{C_RESET} [{item.get('source', 'Web')}] {item.get('title', '')}{url_part}")
        if show_snippets and item.get("snippet"):
            print(f"      {item['snippet']}")
