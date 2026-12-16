#!/usr/bin/env python3
"""Static site generator for ilypopv.uk (replaces Jekyll).

Usage:
    uv run build.py              # build, serve on http://127.0.0.1:4000, rebuild on change
    uv run build.py build        # build into _site/ and exit
    uv run build.py --production # same, plus analytics and absolute URLs (what CI runs)
    uv run build.py --no-open    # serve without opening the browser

Content model (unchanged from the Jekyll days):
    * ``_config.yml``                    site config and per-collection front-matter defaults
    * ``_pages/``                        standalone pages (permalink in front matter)
    * ``_publications`` ``_talks`` ``_research`` ``_tools`` ``_teaching``
                                         collections, one file per item
    * ``_data/*.yml``                    navigation, UI text
    * ``templates/``                     Jinja2 layouts and partials
    * ``_sass/`` + ``assets/css/main.scss``   compiled in-process with libsass
"""

from __future__ import annotations

import datetime as dt
import html
import http.server
import re
import shutil
import socketserver
import sys
import threading
import time
import webbrowser
from collections.abc import Iterator
from pathlib import Path
from typing import Any, cast
from zoneinfo import ZoneInfo

import sass
import yaml
from jinja2 import Environment, FileSystemLoader, Undefined
from markdown_it import MarkdownIt
from markdown_it.renderer import RendererHTML
from markdown_it.token import Token
from mdit_py_plugins.anchors import anchors_plugin

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "_site"
FRONT_RE = re.compile(r"\A---[ \t]*\n(.*?\n)?---[ \t]*\n?", re.S)
DATE_NAME_RE = re.compile(r"^(\d{4}-\d{2}-\d{2})-")

STATIC_DIRS = ("files", "images", "assets")
STATIC_FILES = ("favicon.ico", "CNAME")
STATIC_SKIP = frozenset({"assets/css/main.scss", "assets/js/_main.js"})
WATCHED = (
    "_pages", "_publications", "_talks", "_research", "_tools", "_teaching",
    "_data", "_sass", "templates", "assets", "images",
)  # fmt: skip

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

Doc = dict[str, Any]
"""A page or collection item: front matter plus computed keys (``url``, ``date``, ``raw``...)."""


# --------------------------------------------------------------------------- markdown


def slugify(text: str) -> str:
    """Builds a heading id the way kramdown's ``auto_ids`` does.

    Args:
        text: Heading text.

    Returns:
        Lowercased text with punctuation dropped and whitespace turned into hyphens.
        Trailing hyphens are kept on purpose (``"English 🇬🇧"`` becomes ``"english-"``)
        so existing anchors keep working.
    """
    s = re.sub(r"[^\w\s-]", "", text.lower(), flags=re.UNICODE)
    return re.sub(r"\s", "-", s)


def make_markdown() -> MarkdownIt:
    """Creates the Markdown renderer, configured to mimic kramdown's output.

    Returns:
        A CommonMark parser with raw HTML, tables, strikethrough, smart quotes,
        heading anchors, and kramdown/rouge-style ``<code>`` classes for inline code.
    """
    md = MarkdownIt("commonmark", {"html": True, "typographer": True, "xhtmlOut": True})
    md.enable(["table", "strikethrough", "replacements", "smartquotes"])
    md.use(anchors_plugin, min_level=1, max_level=6, slug_func=slugify)

    def code_inline(
        self: RendererHTML,
        tokens: list[Token],
        idx: int,
        options: Any,
        env: Any,  # noqa: ANN401
    ) -> str:
        """Renders inline code with the class kramdown/rouge used to emit."""
        code = html.escape(tokens[idx].content, quote=False)
        return f'<code class="language-plaintext highlighter-rouge">{code}</code>'

    md.add_render_rule("code_inline", code_inline)
    return md


MD = make_markdown()


def markdownify(text: object) -> str:
    """Renders Markdown to HTML (Jinja filter, same name as Liquid's).

    Args:
        text: Markdown source. ``None`` and Jinja's ``Undefined`` render as empty.

    Returns:
        Block-level HTML (paragraphs wrapped in ``<p>`` tags).
    """
    if text is None or isinstance(text, Undefined):
        return ""
    return MD.render(str(text))


def md_inline(text: object) -> str:
    """Renders Markdown and strips the wrapping paragraph (Jinja filter).

    Args:
        text: Markdown source.

    Returns:
        HTML with ``<p>`` tags and newlines removed, for use inside other elements.
    """
    out = markdownify(text).replace("\n", "")
    return out.replace("<p>", "").replace("</p>", "")


def strip_html(s: str) -> str:
    """Removes HTML tags from a string.

    Args:
        s: HTML fragment.

    Returns:
        The fragment's text without tags.
    """
    return re.sub(r"<[^>]*>", "", s)


def escape_once(s: str) -> str:
    """Escapes HTML without double-escaping existing entities.

    Args:
        s: Text that may already contain entities.

    Returns:
        Text safe for an HTML attribute.
    """
    return html.escape(html.unescape(s), quote=True).replace("&#x27;", "&#39;")


def plain(text: object) -> str:
    """Turns Markdown into one line of attribute-safe text (Jinja filter).

    Used for ``<title>``, ``og:*`` and ``itemprop`` values.

    Args:
        text: Markdown source.

    Returns:
        Text with tags removed, whitespace collapsed and entities escaped once.
    """
    if text is None or isinstance(text, Undefined):
        return ""
    collapsed = re.sub(r"\s+", " ", strip_html(markdownify(text)).replace("\n", " "))
    return escape_once(collapsed.strip())


def build_toc(content_md: str) -> str:
    """Builds a table of contents from a Markdown document's headings.

    Mirrors the markup of kramdown's ``{:toc}`` so existing styles apply.

    Args:
        content_md: Markdown source.

    Returns:
        An ``<aside>`` with nested lists, or an empty string if there are no headings.
    """
    tokens = MD.parse(content_md)
    heads = [
        (int(t.tag[1]), t.attrGet("id"), "".join(c.content for c in tokens[i + 1].children or []))
        for i, t in enumerate(tokens)
        if t.type == "heading_open"
    ]
    if not heads:
        return ""
    base = min(level for level, _, _ in heads)
    out: list[str] = []
    prev: int | None = None
    for level, hid, text in heads:
        depth = level - base
        if prev is None:
            out.append('<ul class="toc__menu" id="markdown-toc">')
        elif depth > prev:
            out.append("<ul>")
        elif depth == prev:
            out.append("</li>")
        else:
            out.append("</li></ul>" * (prev - depth) + "</li>")
        out.append(f'<li><a href="#{hid}" id="markdown-toc-{hid}">{text}</a>')
        prev = depth
    out.append("</li>" + "</ul></li>" * (prev or 0) + "</ul>")
    return (
        '<aside class="sidebar__right"><nav class="toc"><header><h4 class="nav__title">'
        '<i class="fas fa-file-alt"></i> On This Page</h4></header>' + "".join(out) + "</nav></aside>"
    )


# --------------------------------------------------------------------------- content


class Config:
    """Site configuration: ``_config.yml`` plus ``_data/*.yml``.

    Attributes:
        data: The mapping exposed to templates as ``site``.
        tz: Time zone from the ``timezone`` key, applied to dates without one.
    """

    def __init__(self) -> None:
        """Reads the configuration and data files from disk."""
        self.data: dict[str, Any] = yaml.safe_load((ROOT / "_config.yml").read_text())
        self.tz = ZoneInfo(self.data.get("timezone", "UTC"))
        self.data["time"] = dt.datetime.now(self.tz)
        self.data["data"] = {p.stem: yaml.safe_load(p.read_text()) for p in sorted((ROOT / "_data").glob("*.yml"))}


def split_front_matter(text: str) -> tuple[dict[str, Any] | None, str]:
    """Splits a file into its YAML front matter and body.

    Args:
        text: Full file contents.

    Returns:
        ``(front_matter, body)``. Front matter is ``None`` when the file has none.
    """
    m = FRONT_RE.match(text)
    if not m:
        return None, text
    return yaml.safe_load(m.group(1) or "") or {}, text[m.end() :]


def as_datetime(value: object, tz: ZoneInfo) -> dt.datetime | None:
    """Coerces a YAML date, datetime or ISO string into an aware datetime.

    Args:
        value: Value from front matter or a filename.
        tz: Zone assumed when the value carries none.

    Returns:
        A timezone-aware datetime, or ``None`` if ``value`` is ``None``.
    """
    if value is None:
        return None
    if isinstance(value, dt.datetime):
        return value if value.tzinfo else value.replace(tzinfo=tz)
    if isinstance(value, dt.date):
        return dt.datetime(value.year, value.month, value.day, tzinfo=tz)
    return dt.datetime.fromisoformat(str(value)).replace(tzinfo=tz)


def apply_defaults(front: dict[str, Any], kind: str, defaults: list[dict[str, Any]]) -> dict[str, Any]:
    """Merges ``defaults`` from ``_config.yml`` under a document's own front matter.

    Args:
        front: The document's front matter.
        kind: Collection name, or ``"pages"``.
        defaults: The ``defaults`` list from the config.

    Returns:
        Front matter with scope defaults filled in; the document's own keys win.
    """
    merged: dict[str, Any] = {}
    for d in defaults:
        if d.get("scope", {}).get("type") == kind:
            merged.update(d.get("values", {}))
    merged.update(front)
    return merged


def url_to_file(url: str) -> Path:
    """Maps a URL to its output path relative to the site root.

    Args:
        url: A permalink such as ``/cv/``, ``/404.html`` or ``/teaching/foo``.

    Returns:
        ``cv/index.html`` for a trailing slash, the path itself for ``.html``,
        otherwise the path with ``.html`` appended (GitHub Pages serves it extension-less).
    """
    if url.endswith("/"):
        return Path(url.lstrip("/")) / "index.html"
    if url.endswith(".html"):
        return Path(url.lstrip("/"))
    return Path(url.lstrip("/") + ".html")


class Site:
    """All content of the site, loaded and cross-linked.

    Attributes:
        cfg: Loaded configuration.
        production: True for deployable builds (absolute URLs, analytics).
        base_path: URL prefix for absolute links (empty in development builds).
        collections: Collection name to its documents, in display order.
        pages: Standalone pages from ``_pages/``.
    """

    def __init__(self, production: bool) -> None:
        """Loads every collection and page.

        Args:
            production: Whether this build is meant to be deployed.
        """
        self.cfg = Config()
        self.production = production
        self.tz = self.cfg.tz
        conf = self.cfg.data
        if not production:
            # Dev builds are self-contained: every URL is root-relative, so the
            # local server never reaches out to the live site for CSS/JS.
            conf["url"] = ""
        self.defaults: list[dict[str, Any]] = conf.get("defaults", [])
        self.base_path = (conf.get("url") or "") + (conf.get("baseurl") or "")
        self.collections: dict[str, list[Doc]] = {}
        self.pages: list[Doc] = []
        self.load()
        conf["base_path"] = self.base_path
        conf.update(self.collections)
        conf["pages"] = self.pages
        conf["collections_by_name"] = self.collections

    def load_doc(self, path: Path, kind: str, collection: str | None = None) -> Doc:
        """Reads one content file and computes its derived keys.

        Args:
            path: Markdown or HTML file with optional front matter.
            kind: Key into the config's ``defaults`` (collection name or ``"pages"``).
            collection: Collection name, or ``None`` for a standalone page.

        Returns:
            The document: front matter plus ``url``, ``date``, ``raw``, ``is_markdown``
            and, for collection items, ``collection`` and ``id``.
        """
        fm, body = split_front_matter(path.read_text())
        front = apply_defaults(fm or {}, kind, self.defaults)
        doc: Doc = dict(front)
        doc["path"] = str(path.relative_to(ROOT))
        doc["raw"] = body
        doc["is_markdown"] = path.suffix == ".md"
        slug = path.stem
        if collection:
            doc["collection"] = collection
            doc["id"] = f"/{collection}/{slug}"
            permalink = front.get("permalink") or f"/{collection}/{slug}/"
            # Like Jekyll, a collection item without `date:` takes it from a YYYY-MM-DD- filename prefix.
            m = DATE_NAME_RE.match(path.name)
            doc["date"] = as_datetime(front.get("date") or (m.group(1) if m else None), self.tz)
        else:
            permalink = front.get("permalink") or f"/{slug}/"
            doc["date"] = as_datetime(front.get("date"), self.tz)
        doc["url"] = permalink
        for key in ("from", "to", "modified"):
            if key in doc:
                doc[key] = as_datetime(doc[key], self.tz)
        doc["title"] = front.get("title")
        return doc

    def load(self) -> None:
        """Loads all collections (sorted, with previous/next links) and pages."""
        for name in self.cfg.data.get("collections", {}):
            docs = [
                self.load_doc(p, name, name)
                for p in sorted((ROOT / f"_{name}").glob("*"))
                if p.suffix in {".md", ".html"}
            ]
            # Same order as Jekyll: by date when present, else by path.
            docs.sort(key=lambda d: (d["date"].timestamp() if d["date"] else 0, d["path"]))
            for i, d in enumerate(docs):
                d["previous"] = docs[i - 1] if i > 0 else None
                d["next"] = docs[i + 1] if i + 1 < len(docs) else None
            self.collections[name] = docs
        self.pages = [
            self.load_doc(p, "pages") for p in sorted((ROOT / "_pages").glob("*")) if p.suffix in {".md", ".html"}
        ]

    def all_docs(self) -> Iterator[Doc]:
        """Iterates over every collection item, then every page.

        Yields:
            Documents in output order.
        """
        for docs in self.collections.values():
            yield from docs
        yield from self.pages


# --------------------------------------------------------------------------- rendering


def date_filter(value: object, fmt: str = "%B %d, %Y") -> str:
    """Formats a date (Jinja filter, strftime syntax like Liquid's ``date``).

    Args:
        value: A date, datetime or ISO string.
        fmt: strftime format.

    Returns:
        The formatted date, or an empty string for empty values.
    """
    if not value or isinstance(value, Undefined):
        return ""
    if isinstance(value, str):
        value = dt.datetime.fromisoformat(value)
    if not isinstance(value, dt.date):  # datetime is a date subclass
        return ""
    return value.strftime(fmt)


def xmlschema(value: dt.datetime) -> str:
    """Formats a datetime as ISO 8601 with a colon in the UTC offset.

    Args:
        value: An aware datetime.

    Returns:
        For example ``2026-01-30T00:00:00+01:00``.
    """
    s = value.strftime("%Y-%m-%dT%H:%M:%S%z")
    return s[:-2] + ":" + s[-2:]


def make_env(site: Site) -> Environment:
    """Creates the Jinja environment used for layouts, partials and page bodies.

    Autoescape is off on purpose: front-matter fields carry trusted inline HTML.

    Args:
        site: The loaded site, exposed to templates as ``site`` and ``base_path``.

    Returns:
        A configured environment with the site's filters and globals.
    """
    env = Environment(  # noqa: S701 - trusted content, see docstring
        loader=FileSystemLoader(ROOT / "templates"),
        autoescape=False,
        extensions=["jinja2.ext.do"],
        trim_blocks=True,
        lstrip_blocks=True,
    )
    env.filters.update(
        markdownify=markdownify,
        md_inline=md_inline,
        plain=plain,
        date=date_filter,
        xmlschema=xmlschema,
    )
    # Jinja's stubs type `globals` too narrowly for arbitrary template data.
    cast(dict[str, Any], env.globals).update(site=site.cfg.data, base_path=site.base_path, production=site.production)
    return env


def render_doc(site: Site, env: Environment, doc: Doc) -> str:
    """Renders one document to a full HTML page.

    The body goes through Jinja first (pages only; collection items are plain Markdown),
    then Markdown if the file is ``.md``, and is finally wrapped in its layout.

    Args:
        site: The loaded site.
        env: Jinja environment from :func:`make_env`.
        doc: The document to render. Gains ``excerpt``, ``excerpt_text`` and ``toc_html``.

    Returns:
        The page's HTML, or the bare content when the document has no layout.
    """
    conf = site.cfg.data
    ctx: dict[str, Any] = {"page": doc}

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

    page_title = doc.get("title")
    ctx.update(
        content=content,
        canonical_url=(site.base_path + doc["url"]).replace("/index.html", "/"),
        seo_url=site.base_path,
        seo_title=plain(f"{page_title} {conf['title_separator']} {conf['title']}") if page_title else None,
    )
    layout = doc.get("layout")
    if not layout:
        return content
    return env.get_template(f"{layout}.html").render(**ctx)


# --------------------------------------------------------------------------- output


def write(path: Path, data: str | bytes) -> None:
    """Writes a file, creating parent directories.

    Args:
        path: Destination.
        data: Text or bytes to write.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if isinstance(data, str):
        path.write_text(data)
    else:
        path.write_bytes(data)


def build_sass() -> None:
    """Compiles ``assets/css/main.scss`` into ``_site/assets/css/main.css``.

    libsass is the engine GitHub Pages used for this stylesheet, so the output
    matches the old build; ``precision=10`` matches jekyll-sass-converter.
    """
    scss = FRONT_RE.sub("", (ROOT / "assets/css/main.scss").read_text(), count=1)
    css = sass.compile(string=scss, include_paths=[str(ROOT / "_sass")], output_style="compressed", precision=10)
    write(OUT / "assets/css/main.css", css)


def copy_static() -> None:
    """Copies images, files and prebuilt assets into the output directory.

    Skips Sass sources and the un-bundled JS (``assets/js/_main.js``, ``assets/js/plugins/``).
    """
    for name in STATIC_DIRS:
        for p in (ROOT / name).rglob("*"):
            rel = p.relative_to(ROOT).as_posix()
            if p.is_dir() or rel in STATIC_SKIP or rel.startswith("assets/js/plugins/") or p.name == ".DS_Store":
                continue
            (OUT / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, OUT / rel)
    for name in STATIC_FILES:
        if (ROOT / name).exists():
            shutil.copy2(ROOT / name, OUT / name)


def write_redirects(site: Site) -> None:
    """Writes a redirect stub for every ``redirect_from`` entry in page front matter.

    Args:
        site: The loaded site.
    """
    for doc in site.pages:
        for src in doc.get("redirect_from") or []:
            write(OUT / url_to_file(src), REDIRECT.format(url=site.base_path + doc["url"]))


def write_sitemap(site: Site) -> None:
    """Writes ``sitemap.xml`` and ``robots.txt``.

    Args:
        site: The loaded site. Pages with ``sitemap: false`` and the 404 page are left out.
    """
    base = site.base_path
    urls = []
    for doc in site.all_docs():
        if doc.get("sitemap") is False or doc["url"] == "/404.html":
            continue
        loc = (base + doc["url"]).replace("/index.html", "/")
        last = doc.get("date")
        lastmod = f"<lastmod>{xmlschema(last)}</lastmod>\n" if last else ""
        urls.append(f"<url>\n<loc>{loc}</loc>\n{lastmod}</url>")
    write(
        OUT / "sitemap.xml",
        '<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns:xsi="http://www.w3.org/2001/XMLSchema-instance" '
        'xsi:schemaLocation="http://www.sitemaps.org/schemas/sitemap/0.9 '
        'http://www.sitemaps.org/schemas/sitemap/0.9/sitemap.xsd" '
        'xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n' + "\n".join(urls) + "\n</urlset>\n",
    )
    write(OUT / "robots.txt", f"Sitemap: {base}/sitemap.xml\n")


def write_feed(site: Site) -> None:
    """Writes an empty Atom feed (the site has no posts, but ``head.html`` links to it).

    Args:
        site: The loaded site.
    """
    conf = site.cfg.data
    base = site.base_path
    author = conf["author"]
    write(
        OUT / "feed.xml",
        '<?xml version="1.0" encoding="utf-8"?><feed xmlns="http://www.w3.org/2005/Atom" >'
        f'<link href="{base}/feed.xml" rel="self" type="application/atom+xml" />'
        f'<link href="{base}/" rel="alternate" type="text/html" />'
        f"<updated>{xmlschema(conf['time'])}</updated><id>{base}/feed.xml</id>"
        f'<title type="html">{conf["title"]}</title><subtitle>{conf["description"]}</subtitle>'
        f"<author><name>{author['name']}</name><email>{author['email']}</email></author></feed>\n",
    )


def build(production: bool = False) -> None:
    """Builds the whole site into ``_site/``, replacing any previous output.

    Args:
        production: Emit absolute URLs and the analytics snippet. Only output built
            with this flag is meant to be deployed.
    """
    started = time.time()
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
    write_redirects(site)
    write_sitemap(site)
    write_feed(site)
    print(f"built {count} pages into {OUT.relative_to(ROOT)}/ in {time.time() - started:.1f}s")


def _snapshot() -> int:
    """Fingerprints the watched sources by summing their modification times.

    Returns:
        A number that changes whenever a watched file is added, removed or touched.
    """
    paths = [p for d in WATCHED for p in (ROOT / d).rglob("*")]
    paths += [ROOT / "_config.yml", ROOT / "build.py"]
    return sum(p.stat().st_mtime_ns for p in paths if p.is_file())


def _watch() -> None:
    """Rebuilds the site whenever a watched source changes; runs forever."""
    last = _snapshot()
    while True:
        time.sleep(1)
        current = _snapshot()
        if current != last:
            last = current
            try:
                build()
            except Exception as e:  # noqa: BLE001 - keep serving and show the error
                print("build failed:", e)


class _Handler(http.server.SimpleHTTPRequestHandler):
    """Serves ``_site/`` and resolves extension-less permalinks like GitHub Pages."""

    def __init__(self, *args: Any, **kwargs: Any) -> None:  # noqa: ANN401
        """Points the handler at the output directory."""
        super().__init__(*args, directory=str(OUT), **kwargs)

    def translate_path(self, path: str) -> str:
        """Maps a request path to a file, trying ``<path>.html`` when it does not exist.

        Args:
            path: Request path.

        Returns:
            Local file path to serve.
        """
        p = super().translate_path(path)
        if not Path(p).exists() and Path(p + ".html").exists():
            return p + ".html"
        return p


def serve(port: int = 4000, open_browser: bool = True) -> None:
    """Builds the site, serves it on localhost and rebuilds when sources change.

    Args:
        port: TCP port to listen on.
        open_browser: Open the site in the default browser once the server is up.
    """
    build()
    threading.Thread(target=_watch, daemon=True).start()
    socketserver.TCPServer.allow_reuse_address = True
    with socketserver.TCPServer(("127.0.0.1", port), _Handler) as httpd:
        print(f"serving http://127.0.0.1:{port}/  (Ctrl+C to stop)")
        if open_browser:
            webbrowser.open(f"http://127.0.0.1:{port}/")
        httpd.serve_forever()


def main(argv: list[str]) -> None:
    """Command-line entry point.

    Args:
        argv: Arguments without the program name. ``build`` or ``--production`` builds
            and exits; anything else serves. ``--no-open`` skips opening the browser.
    """
    args = set(argv)
    if "build" in args or "--production" in args:
        build(production="--production" in args)
        return
    try:
        serve(open_browser="--no-open" not in args)
    except KeyboardInterrupt:
        print()


def cli() -> None:
    """Console-script entry point (the ``serve`` command in an activated environment)."""
    main(sys.argv[1:])


if __name__ == "__main__":
    cli()
