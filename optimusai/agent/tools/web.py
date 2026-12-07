"""Outils web : récupération de page (avec garde SSRF) et recherche DuckDuckGo."""
from __future__ import annotations

import asyncio
import html
import ipaddress
import re
import socket
from urllib.parse import parse_qs, unquote, urlparse

import httpx

from .base import Tool, ToolContext, truncate

UA = "Mozilla/5.0 (compatible; EspritCodeAgent/1.0; +https://github.com/EspritCode/EspritCode_Agent_Harness)"


async def assert_public_url(url: str) -> None:
    """Refuse localhost, réseaux privés et métadonnées cloud (protection SSRF)."""
    u = urlparse(url)
    if u.scheme not in ("http", "https") or not u.hostname:
        raise PermissionError("seules les URL http(s) sont autorisées.")
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(u.hostname, u.port or (443 if u.scheme == "https" else 80),
                                       type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise PermissionError(f"résolution DNS impossible : {e}")
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if (ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast
                or ip.is_reserved or ip.is_unspecified):
            raise PermissionError(f"adresse non publique refusée ({ip}).")


def html_to_text(raw: str) -> str:
    raw = re.sub(r"(?is)<(script|style|noscript|svg|head).*?</\1>", " ", raw)
    raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|tr|h[1-6])>", "\n", raw)
    raw = re.sub(r"(?s)<[^>]+>", " ", raw)
    raw = html.unescape(raw)
    raw = re.sub(r"[ \t\r\f\v]+", " ", raw)
    return re.sub(r"\n\s*\n+", "\n\n", raw).strip()


class WebFetch(Tool):
    name = "web_fetch"
    description = "Télécharge une page web publique et retourne son texte."
    parameters = {"type": "object", "properties": {"url": {"type": "string"}}, "required": ["url"]}
    read_only = True

    async def run(self, ctx: ToolContext, url: str) -> str:
        await assert_public_url(url)
        async with httpx.AsyncClient(timeout=30, follow_redirects=False, headers={"User-Agent": UA}) as c:
            for _ in range(5):  # redirections suivies à la main : chaque saut est revalidé
                r = await c.get(url)
                if r.is_redirect:
                    url = str(r.next_request.url) if r.next_request else r.headers["location"]
                    await assert_public_url(url)
                    continue
                break
            r.raise_for_status()
        ctype = r.headers.get("content-type", "")
        text = html_to_text(r.text) if "html" in ctype else r.text
        return truncate(f"URL: {url}\n\n{text}", 12000)


class WebSearch(Tool):
    name = "web_search"
    description = "Recherche sur le web (DuckDuckGo) ; retourne titres, URL et extraits."
    parameters = {"type": "object", "properties": {"query": {"type": "string"},
                                                   "count": {"type": "integer"}}, "required": ["query"]}
    read_only = True

    async def run(self, ctx: ToolContext, query: str, count: int = 6) -> str:
        async with httpx.AsyncClient(timeout=20, headers={"User-Agent": UA}) as c:
            r = await c.post("https://html.duckduckgo.com/html/", data={"q": query})
            r.raise_for_status()
        results = []
        pattern = re.compile(
            r'<a[^>]+class="result__a"[^>]+href="([^"]+)"[^>]*>(.*?)</a>.*?'
            r'class="result__snippet"[^>]*>(.*?)</a>', re.S)
        for href, title, snippet in pattern.findall(r.text):
            if "uddg=" in href:
                href = unquote(parse_qs(urlparse(href).query).get("uddg", [href])[0])
            results.append(f"- {html_to_text(title)}\n  {href}\n  {html_to_text(snippet)}")
            if len(results) >= int(count):
                break
        return "\n".join(results) or "Aucun résultat."
