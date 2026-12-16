#!/usr/bin/env python3
"""Static site generator for ilypopv.uk (replaces Jekyll).

    uv run build.py              # build, serve on http://127.0.0.1:4000, rebuild on change
    uv run build.py build        # build into _site/ and exit
    uv run build.py --production # same, plus analytics (what CI runs)
    uv run build.py --no-open    # serve without opening the browser

Content model (unchanged from the Jekyll days):
  * _config.yml                       site config + collection/front-matter defaults
  * _pages/                           standalone pages (permalink in front matter)
  * _publications _talks _research
    _tools _teaching                  collections, one Markdown file per item
  * _data/*.yml                       navigation, ui text
  * templates/                        Jinja2 layouts and partials
  * _sass/ + assets/css/main.scss     compiled with libsass (PyPI `libsass`)
"""
from __future__ import annotations

import datetime as dt
import html
import json
import re
import shutil
import webbrowser
import sys
import time
from pathlib import Path
from zoneinfo import ZoneInfo

import sass
import yaml
from jinja2 import Environment, FileSystemLoader, StrictUndefined, Undefined
from markdown_it import MarkdownIt
from mdit_py_plugins.anchors import anchors_plugin

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_site"
FRONT_RE = re.compile(r"\A---[ \t]*\n(.*?\n)?---[ \t]*\n?", re.S)
DATE_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-")

# --------------------------------------------------------------------------- markdown


def slugify(text: str) -> str:
    """kramdown-style auto_ids: lowercase, drop punctuation, spaces -> hyphens."""
    s = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.U)
    return re.sub(r"\s", "-", s)


def make_markdown() -> MarkdownIt:
    md = MarkdownIt("commonmark", {"html": True, "typographer": True, "xhtmlOut": True})
    md.enable(["table", "strikethrough", "replacements", "smartquotes"])
    md.use(anchors_plugin, min_level=1, max_level=6, slug_func=slugify)

    def code_inline(self, tokens, idx, options, env):
        tok = tokens[idx]
        return f'<code class="language-plaintext highlighter-rouge">{html.escape(tok.content, quote=False)}</code>'

    md.add_render_rule("code_inline", code_inline)
    return md


MD = make_markdown()


def markdownify(text) -> str:
    if text is None or text is Undefined:
        return ""
    return MD.render(str(text))


def md_inline(text) -> str:
    """markdownify, then drop the wrapping <p> and newlines (Liquid: strip_newlines | remove <p>)."""
    out = markdownify(text).replace("\n", "")
    return out.replace("<p>", "").replace("</p>", "")


def strip_html(s: str) -> str:
    return re.sub(r"<[^>]*>", "", s)


def escape_once(s: str) -> str:
    return html.escape(html.unescape(s), quote=True).replace("&#x27;", "&#39;")


def plain(text) -> str:
    """markdownify | strip_html | strip_newlines | escape_once, as the SEO include did."""
    if text is None or text is Undefined:
        return ""
    return escape_once(re.sub(r"\s+", " ", strip_html(markdownify(text)).replace("\n", " ")).strip())


def build_toc(content_md: str) -> str:
    """Nested <ul> of the page's headings (kramdown `{:toc}` look-alike)."""
    tokens = MD.parse(content_md)
    heads = [
        (int(t.tag[1]), t.attrGet("id"), "".join(c.content for c in tokens[i + 1].children or []))
        for i, t in enumerate(tokens) if t.type == "heading_open"
    ]
    if not heads:
        return ""
    base = min(h[0] for h in heads)
    out, prev = [], None
    for level, hid, text in heads:
        d = level - base
        if prev is None:
            out.append('<ul class="toc__menu" id="markdown-toc">')
        elif d > prev:
            out.append("<ul>")
        elif d == prev:
            out.append("</li>")
        else:
            out.append("</li></ul>" * (prev - d) + "</li>")
        out.append(f'<li><a href="#{hid}" id="markdown-toc-{hid}">{text}</a>')
        prev = d
    out.append("</li>" + "</ul></li>" * prev + "</ul>")
    return (
        '<aside class="sidebar__right"><nav class="toc"><header><h4 class="nav__title">'
        '<i class="fas fa-file-alt"></i> On This Page</h4></header>' + "".join(out) + "</nav></aside>"
    )


# --------------------------------------------------------------------------- content


class Config:
    def __init__(self):
        self.data = yaml.safe_load((ROOT / "_config.yml").read_text())
        tz = ZoneInfo(self.data.get("timezone", "UTC"))
        self.tz = tz
        self.data["time"] = dt.datetime.now(tz)
        self.data["data"] = {
            p.stem: yaml.safe_load(p.read_text()) for p in sorted((ROOT / "_data").glob("*.yml"))
        }


def split_front_matter(text: str):
    m = FRONT_RE.match(text)
    if not m:
        return None, text
    fm = yaml.safe_load(m.group(1) or "") or {}
    return fm, text[m.end():]


def as_datetime(value, tz) -> dt.datetime | None:
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=tz)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day, tzinfo=tz)
    return dt.datetime.fromisoformat(str(value)).replace(tzinfo=tz)


def apply_defaults(front: dict, kind: str, defaults: list) -> dict:
    merged: dict = {}
    for d in defaults:
        if d.get("scope", {}).get("type") == kind:
            merged.update(d.get("values", {}))
    merged.update(front)
    return merged


def url_to_file(url: str) -> Path:
    if url.endswith("/"):
        return Path(url.lstrip("/")) / "index.html"
    if url.endswith(".html"):
        return Path(url.lstrip("/"))
    return Path(url.lstrip("/") + ".html")


class Site:
    def __init__(self, production: bool):
        self.cfg = Config()
        self.production = production
        self.tz = self.cfg.tz
        conf = self.cfg.data
        if not production:
            # Dev builds are self-contained: every URL is root-relative, so the
            # local server never reaches out to the live site for CSS/JS.
            conf["url"] = ""
        self.defaults = conf.get("defaults", [])
        self.base_path = (conf.get("url") or "") + (conf.get("baseurl") or "")
        self.collections: dict[str, list[dict]] = {}
        self.pages: list[dict] = []
        self.load()
        conf["base_path"] = self.base_path
        for name, docs in self.collections.items():
            conf[name] = docs
        conf["pages"] = self.pages
        conf["collections_by_name"] = self.collections

    # -- loading --------------------------------------------------------------
    def load_doc(self, path: Path, kind: str, collection: str | None = None) -> dict:
        fm, body = split_front_matter(path.read_text())
        fm = apply_defaults(fm or {}, kind, self.defaults)
        doc = dict(fm)
        doc["path"] = str(path.relative_to(ROOT))
        doc["raw"] = body
        doc["is_markdown"] = path.suffix == ".md"
        slug = path.stem
        if collection:
            doc["collection"] = collection
            perm = fm.get("permalink") or f"/{collection}/{slug}/"
            doc["id"] = f"/{collection}/{slug}"
            m = DATE_NAME_RE.match(path.name)
            date = fm.get("date") or (m.group(1) if m else None)
            doc["date"] = as_datetime(date, self.tz)
        else:
            perm = fm.get("permalink") or f"/{slug}/"
            doc["date"] = as_datetime(fm.get("date"), self.tz)
        doc["url"] = perm
        for key in ("from", "to", "modified"):
            if key in doc:
                doc[key] = as_datetime(doc[key], self.tz)
        doc["title"] = fm.get("title")
        return doc

    def load(self):
        conf = self.cfg.data
        for name in conf.get("collections", {}):
            docs = [
                self.load_doc(p, name, name)
                for p in sorted((ROOT / f"_{name}").glob("*"))
                if p.suffix in {".md", ".html"}
            ]
            # Jekyll order: by date when present, else by path.
            docs.sort(key=lambda d: (d["date"].timestamp() if d["date"] else 0, d["path"]))
            for i, d in enumerate(docs):
                d["previous"] = docs[i - 1] if i > 0 else None
                d["next"] = docs[i + 1] if i + 1 < len(docs) else None
            self.collections[name] = docs
        for p in sorted((ROOT / "_pages").glob("*")):
            if p.suffix in {".md", ".html"}:
                self.pages.append(self.load_doc(p, "pages"))

    def all_docs(self):
        for docs in self.collections.values():
            yield from docs
        yield from self.pages


# --------------------------------------------------------------------------- rendering


def date_filter(value, fmt="%B %d, %Y"):
    if not value or value is Undefined:
        return ""
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value)
    return value.strftime(fmt)


def xmlschema(value):
    s = value.strftime("%Y-%m-%dT%H:%M:%S%z")
    return s[:-2] + ":" + s[-2:]


def make_env(site: Site) -> Environment:
    env = Environment(
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=False,  # front matter carries trusted inline HTML, as under Liquid
        undefined=Undefined,
        extensions=["jinja2.ext.do"],
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(
        markdownify=markdownify, md_inline=md_inline, plain=plain, date=date_filter, xmlschema=xmlschema,
    )
    env.globals.update(site=site.cfg.data, base_path=site.base_path, production=site.production)
    return env


def render_doc(site: Site, env: Environment, doc: dict) -> str:
    conf = site.cfg.data
    ctx = {"page": doc}

    # Body: Jinja first (pages only; collection items are plain Markdown), then Markdown.
    body = doc["raw"]
    if not doc.get("collection") and ("{%" in body or "{{" in body):
        body = env.from_string(body).render(**ctx)
    if doc["is_markdown"]:
        if doc.get("toc"):
            doc["toc_html"] = build_toc(body)
        content = markdownify(body)
    else:
        content = body

    if doc.get("collection"):
        # Jekyll excerpt: everything up to the first blank line, rendered.
        first = doc["raw"].split("\n\n", 1)[0].strip()
        excerpt = markdownify(first) if first else ""
        doc["excerpt"] = excerpt.strip() if doc["is_markdown"] else first
        doc["excerpt_text"] = strip_html(excerpt).strip()

    # SEO values the head partial needs
    seo_url = site.base_path
    canonical = (seo_url + doc["url"]).replace("/index.html", "/")
    page_title = doc.get("title")
    ctx.update(
        content=content,
        canonical_url=canonical,
        seo_url=seo_url,
        seo_title=plain(f"{page_title} {conf['title_separator']} {conf['title']}") if page_title else None,
    )
    layout = doc.get("layout")
    if not layout:
        return content
    return env.get_template(f"{layout}.html").render(**ctx)


# --------------------------------------------------------------------------- output


def write(path: Path, text: str | bytes):
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(text, str):
        path.write_text(text)
    else:
        path.write_bytes(text)


def build_sass():
    # libsass is the engine GitHub Pages used for this stylesheet, so the output
    # matches the old build exactly. precision=10 matches jekyll-sass-converter.
    scss = FRONT_RE.sub("", (ROOT / "assets/css/main.scss").read_text(), count=1)
    css = sass.compile(string=scss, include_paths=[str(ROOT / "_sass")], output_style="compressed", precision=10)
    write(OUT / "assets/css/main.css", css)


STATIC_DIRS = ["files", "images", "assets"]
STATIC_FILES = ["favicon.ico", "CNAME"]
STATIC_SKIP = {"assets/css/main.scss", "assets/js/_main.js"}


def copy_static():
    for name in STATIC_DIRS:
        src = ROOT / name
        for p in src.rglob("*"):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_dir() or rel in STATIC_SKIP or rel.startswith("assets/js/plugins/") or p.name == ".DS_Store":
                continue
            dest = OUT / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, dest)
    for name in STATIC_FILES:
        if (ROOT / name).exists():
            shutil.copy2(ROOT / name, OUT / name)


REDIRECT = """<!DOCTYPE html>
<html lang="en-US">
  <meta charset="utf-8">
  <title>Redirecting&hellip;</title>
  <link rel="canonical" href="{url}">
  <script>location="{url}"</script>
  <meta http-equiv="refresh" content="0; url={url}">
  <meta name="robots" content="noindex">
  <h1>Redirecting&hellip;</h1>
  <a href="{url}">Click here if you are not redirected.</a>
</html>
"""


def write_extras(site: Site):
    conf = site.cfg.data
    base = site.base_path
    now = site.cfg.data["time"]
    # redirects (jekyll-redirect-from)
    for doc in site.pages:
        for src in doc.get("redirect_from") or []:
            target = base + doc["url"]
            write(OUT / url_to_file(src if src.endswith(("/", ".html")) or src == "/" else src), REDIRECT.format(url=target))
    # sitemap.xml
    urls = []
    for doc in site.all_docs():
        if doc.get("sitemap") is False or doc["url"] == "/404.html":
            continue
        loc = (base + doc["url"]).replace("/index.html", "/")
        last = doc.get("date")
        urls.append(f"<url>\n<loc>{loc}</loc>\n" + (f"<lastmod>{xmlschema(last)}</lastmod>\n" if last else "") + "</url>")
    write(OUT / "sitemap.xml",
          '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
          'xsi:schemaLocation="http://www.sitemaps.org/schemas/sitemap/0.9 http://www.sitemaps.org/schemas/sitemap/0.9/sitemap.xsd" '
          'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>\n")
    write(OUT / "robots.txt", f"Sitemap: {base}/sitemap.xml\n")
    # empty Atom feed (no posts on this site, but head.html links to it)
    author = conf["author"]
    write(OUT / "feed.xml",
          '<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom" >'
          f'<link href="{base}/feed.xml" rel="self" type="application/atom+xml" />'
          f'<link href="{base}/" rel="alternate" type="text/html" />'
          f'<updated>{xmlschema(now)}</updated><id>{base}/feed.xml</id>'
          f'<title type="html">{conf["title"]}</title><subtitle>{conf["description"]}</subtitle>'
          f'<author><name>{author["name"]}</name><email>{author["email"]}</email></author></feed>\n')


def build(production: bool = False):
    t0 = time.time()
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir()
    site = Site(production)
    env = make_env(site)
    count = 0
    for doc in site.all_docs():
        if doc.get("output") is False:
            continue
        write(OUT / url_to_file(doc["url"]), render_doc(site, env, doc))
        count += 1
    copy_static()
    build_sass()
    write_extras(site)
    print(f"built {count} pages into {OUT.relative_to(ROOT)}/ in {time.time() - t0:.1f}s")


def serve(port: int = 4000, open_browser: bool = True):
    import http.server
    import socketserver
    import threading

    def snapshot():
        paths = [p for d in ("_pages", "_publications", "_talks", "_research", "_tools", "_teaching",
                             "_data", "_sass", "templates", "assets", "images") for p in (ROOT / d).rglob("*")]
        paths += [ROOT / "_config.yml", ROOT / "build.py"]
        return sum(p.stat().st_mtime_ns for p in paths if p.is_file())

    build()

    def watch():
        last = snapshot()
        while True:
            time.sleep(1)
            cur = snapshot()
            if cur != last:
                last = cur
                try:
                    build()
                except Exception as e:  # keep serving; show the error
                    print("build failed:", e)

    threading.Thread(target=watch, daemon=True).start()

    class Handler(http.server.SimpleHTTPRequestHandler):
        def __init__(self, *a, **kw):
            super().__init__(*a, directory=str(OUT), **kw)

        def translate_path(self, path):
            p = super().translate_path(path)
            if not Path(p).exists() and Path(p + ".html").exists():
                return p + ".html"  # extension-less permalinks, like GitHub Pages
            return p

    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), Handler) as httpd:
        print(f"serving http://127.0.0.1:{port}/  (Ctrl+C to stop)")
        if open_browser:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        httpd.serve_forever()


if __name__ == "__main__":
    args = set(sys.argv[1:])
    if "build" in args or "--production" in args:
        build(production="--production" in args)
    else:
        try:
            serve(open_browser="--no-open" not in args)
        except KeyboardInterrupt:
            print()
