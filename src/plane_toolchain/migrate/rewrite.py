"""Pure HTML rewriting for backfill.

Rewrites member mentions (CE user id to Cloud user id), links to CE work items and Pages
(CE host URLs to Cloud app URLs, through the State maps) and replaces embedded CE images
with a short placeholder paragraph. Everything else is copied byte for byte. A reference that
cannot be mapped is left in place and reported on the result.
"""

from __future__ import annotations

import html
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from urllib.parse import urlsplit

from plane_toolchain.migrate.state import State

IMAGE_PLACEHOLDER = "<p><em>[image not migrated]</em></p>"
_LINK_RE = re.compile(
    r"^/(?P<ws>[^/]+)/projects/(?P<p>[^/]+)/(?P<k>issues|pages)/(?P<id>[^/]+)(?P<tail>/?)$"
)
_BROWSE_RE = re.compile(r"^/(?P<ws>[^/]+)/browse/(?P<ident>[^/]+)/?$")


def app_url_for(cloud_api_url: str) -> str:
    """Browser base for a Cloud API base (api.plane.so -> app.plane.so)."""
    parts = urlsplit(cloud_api_url.rstrip("/"))
    host = parts.netloc
    if host.startswith("api."):
        host = "app." + host[4:]
    return f"{parts.scheme}://{host}"


@dataclass
class RewriteContext:
    state: State
    ce_url: str
    ce_workspace: str
    app_url: str
    cloud_workspace: str


@dataclass
class RewriteResult:
    html: str
    images: int = 0
    mentions: int = 0
    links: int = 0
    unmapped_mentions: list[str] = field(default_factory=list)
    unmapped_links: list[str] = field(default_factory=list)


def _attr(attrs: list[tuple[str, str | None]], name: str) -> str | None:
    for key, value in attrs:
        if key == name:
            return value
    return None


def _build(tag: str, attrs: list[tuple[str, str | None]], selfclose: bool) -> str:
    parts = [tag]
    for key, value in attrs:
        parts.append(key if value is None else f'{key}="{html.escape(value, quote=True)}"')
    return "<" + " ".join(parts) + ("/>" if selfclose else ">")


class _Rewriter(HTMLParser):
    def __init__(self, ctx: RewriteContext):
        super().__init__(convert_charrefs=False)
        self.ctx = ctx
        self.out: list[str] = []
        self.res = RewriteResult("")
        self._skip = 0  # depth inside an <image-component>
        self._ce_host = urlsplit(ctx.ce_url).netloc

    # --- helpers -----------------------------------------------------------------
    def _is_ce_asset(self, src: str) -> bool:
        if src.startswith("/api/assets/"):
            return True
        parts = urlsplit(src)
        return parts.netloc == self._ce_host and parts.path.startswith("/api/assets/")

    def _map_href(self, href: str) -> str | None:
        parts = urlsplit(href)
        if parts.netloc != self._ce_host:
            return None
        if parts.path.split("/")[1:2] != [self.ctx.ce_workspace]:
            return None
        m = _BROWSE_RE.match(parts.path)
        if m:
            self.res.unmapped_links.append(f"browse:{m['ident']}")
            return None
        m = _LINK_RE.match(parts.path)
        if not m:
            return None
        kind = "workitem" if m["k"] == "issues" else "page"
        label = f"{'issue' if kind == 'workitem' else 'page'}:{m['id']}"
        cp = self.ctx.state.get("project", m["p"])
        cid = self.ctx.state.get(kind, m["id"])
        if not cp or not cid:
            self.res.unmapped_links.append(label)
            return None
        new = (
            f"{self.ctx.app_url}/{self.ctx.cloud_workspace}/projects/{cp}/{m['k']}/{cid}{m['tail']}"
        )
        if parts.query:
            new += "?" + parts.query
        if parts.fragment:
            new += "#" + parts.fragment
        return new

    def _start(self, tag: str, attrs, raw: str, selfclose: bool) -> None:
        if self._skip:
            if tag == "image-component" and not selfclose:
                self._skip += 1
            return
        if tag == "image-component":
            self.res.images += 1
            self.out.append(IMAGE_PLACEHOLDER)
            if not selfclose:
                self._skip = 1
            return
        if tag == "img":
            src = _attr(attrs, "src")
            if src and self._is_ce_asset(src):
                self.res.images += 1
                self.out.append(IMAGE_PLACEHOLDER)
                return
        if tag == "mention-component" and _attr(attrs, "entity_name") == "user_mention":
            ident = _attr(attrs, "entity_identifier") or ""
            cloud = self.ctx.state.get("member", ident)
            if cloud:
                new = [(k, cloud if k == "entity_identifier" else v) for k, v in attrs]
                self.out.append(_build(tag, new, selfclose))
                self.res.mentions += 1
            else:
                self.res.unmapped_mentions.append(ident)
                self.out.append(raw)
            return
        if tag == "a":
            href = _attr(attrs, "href")
            if href:
                new_href = self._map_href(href)
                if new_href:
                    new = [(k, new_href if k == "href" else v) for k, v in attrs]
                    self.out.append(_build(tag, new, selfclose))
                    self.res.links += 1
                    return
        self.out.append(raw)

    # --- parser callbacks --------------------------------------------------------
    def handle_starttag(self, tag, attrs):
        self._start(tag, attrs, self.get_starttag_text() or "", False)

    def handle_startendtag(self, tag, attrs):
        self._start(tag, attrs, self.get_starttag_text() or "", True)

    def handle_endtag(self, tag):
        if self._skip:
            if tag == "image-component":
                self._skip -= 1
            return
        self.out.append(f"</{tag}>")

    def _raw(self, text: str) -> None:
        if not self._skip:
            self.out.append(text)

    def handle_data(self, data):
        self._raw(data)

    def handle_entityref(self, name):
        self._raw(f"&{name};")

    def handle_charref(self, name):
        self._raw(f"&#{name};")

    def handle_comment(self, data):
        self._raw(f"<!--{data}-->")

    def handle_decl(self, decl):
        self._raw(f"<!{decl}>")

    def handle_pi(self, data):
        self._raw(f"<?{data}>")

    def unknown_decl(self, data):
        self._raw(f"<![{data}]>")


def rewrite_html(text: str, ctx: RewriteContext) -> RewriteResult:
    """Rewrite one HTML fragment. Never raises on malformed input."""
    if not text:
        return RewriteResult("")
    parser = _Rewriter(ctx)
    parser.feed(text)
    parser.close()
    parser.res.html = "".join(parser.out)
    return parser.res
