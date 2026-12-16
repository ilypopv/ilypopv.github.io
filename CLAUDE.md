# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## What this is

A personal academic homepage served at **https://ilypopv.uk** (`CNAME`). It started as a hard fork of
[academicpages](https://github.com/academicpages/academicpages.github.io) (itself minimal-mistakes) and was
built with Jekyll until the migration to a **custom Python generator** (`build.py`). The theme's HTML, CSS and
JS were kept; only the build pipeline was replaced. There is no Ruby anywhere in the repo.

Deployed by `.github/workflows/pages.yml` (uv + Python 3.12): every PR runs the full production build (the gate), a push to `main`
builds and deploys via GitHub Pages "GitHub Actions" source. A broken template raises in `build.py` and fails
the job, so it cannot reach production. **The repo's Pages setting must stay on "GitHub Actions"**; switching
it back to "Deploy from a branch" serves the raw sources.

## Commands

```bash
uv sync                  # first run: creates .venv from pyproject.toml / uv.lock
uv run build.py          # build, serve on http://127.0.0.1:4000, open the browser, rebuild on change
serve                    # same, as a console script, once the env is active (`source .venv/bin/activate`)
uv run build.py --no-open    # same without opening the browser
uv run build.py build    # build into _site/ and exit
uv run build.py --production # build + analytics snippet (what CI runs)
npm install && npm run build:js   # only when touching assets/js (see footguns)
```

`serve` is `[project.scripts]` in `pyproject.toml` (`build:cli`); the project installs itself editable into `.venv`
via setuptools (`py-modules = ["build"]`), so edits to `build.py` apply immediately. Python deps live in `pyproject.toml` (locked in `uv.lock`, committed). Node is needed *only* for the JS
bundle, never for the site build.

```bash
uv run ruff check . && uv run ruff format --check .   # lint + format (Google-style docstrings, rule set D)
uv run ty check                                       # type check
```

**There is no test suite.** CI runs ruff and ty in a `lint` job; deploy needs both `lint` and `build` to pass, so a lint failure blocks the release.
Verification of a site change = build, then look at the page. To check a refactor is
behaviour-preserving, build before and after (same flags) and `diff -rq` the two `_site/` trees (only
`feed.xml`'s `<updated>` timestamp should differ).

## How the build works (`build.py`, one file)

1. `_config.yml` + `_data/*.yml` become the `site` object in templates (`site.author`, `site.data.navigation`,
   `site.time`, ...). Only the keys the templates read are in the config; there are no Jekyll keys any more.
2. Content is loaded from `_pages/` (standalone pages) and five collections `_publications _talks _research
   _tools _teaching`, each file = YAML front matter + body. `defaults` in `_config.yml` supply `layout`,
   `author_profile` by collection.
3. Per document: body is rendered through **Jinja only for pages** (collection items are never templated, so
   `{{` in a talk is literal), then **Markdown** (markdown-it-py, CommonMark + tables + smart quotes) for `.md`;
   `.html` pages skip Markdown. Result is wrapped by `templates/<layout>.html` (`single`, `archive`, `talk`),
   all extending `default.html`.
4. Sass is compiled in-process by `libsass` (PyPI) from `assets/css/main.scss`; static dirs
   (`files/ images/ assets/`) plus `favicon.ico`/`CNAME` are copied; `sitemap.xml`, `robots.txt`, an empty
   Atom `feed.xml`, and `redirect_from` stubs are generated.

Jinja autoescape is **off on purpose**: front-matter fields carry trusted inline HTML (`<i>`, `<b>`, `<img>`)
exactly as they did under Liquid. Filters: `markdownify`, `md_inline` (markdownify minus `<p>`/newlines),
`plain` (text for meta attributes), `date('%B %d, %Y')`, `xmlschema`.

## Content architecture

Collections: `_publications` (22), `_talks` (9), `_research` (8), `_tools` (4), `_teaching` (4); `_pages` (11).
**They do not share front-matter conventions**: read the target collection's existing files and copy its
*newest* file as the template.

Listing HTML lives in one macro file, `templates/archive_item.html`: `archive_item(post, is_last)` has one
`{% elif post.collection == '...' %}` branch per collection, `talk_item` renders talks. Pages call it:
`{% from "archive_item.html" import archive_item %}{% for post in site.research %}...`.
`templates/certificates_grid.html` is a macro fed from `_pages/cpds.md` front matter (`cpds.en`, `cpds.ru`);
there is no `_certificates` collection.

### URLs and sort order come from filenames

- Collection item URL is `permalink:` if set, else `/<collection>/<filename-stem>/`. A permalink ending in `/`
  writes `index.html`; one ending in `.html` is used as is; **anything else gets `.html` appended** (so
  `permalink: /teaching/foo` writes `teaching/foo.html`, served extension-less by GitHub Pages).
- `date` = front-matter `date:`, else the `YYYY-MM-DD-` filename prefix, else none. Items are sorted by
  `(date, path)` ascending; list pages loop `|reverse` (publications, teaching, talks) or forward (research,
  tools). `_research`/`_tools` use bare `research-N.md` / `tool-N.md`, so chronology depends on keeping N
  monotonic. `previous`/`next` (pagination nav on item pages) follow the same order.
- **Renaming a publication's date prefix changes both its position and its URL**, breaking external links.
- `_talks/2024-11-24-talk-5.md` has `date: 2025-02-22`; front-matter `date:` wins over the filename.
- Talks 4-6 still carry a commented-out `#permalink:` line, all stale-pointing at talk-4. Don't uncomment it;
  copy from talks 7-9 and let the default apply.
- Teaching items set explicit permalinks without trailing slash; one is `/NGS-Handbook`, which collides in name
  with a separate project repo served under the same host. Omitting the key silently moves a bookmarked URL.

### Front-matter templates

Publications (`YYYY-MM-DD-paper-N.md`): `title` (HTML ok), `collection: publications`, `paperurl`, `authors`
(HTML, `<b>Popov I.V.</b>` bolds self), `journal`, `year`, optional `doi` (drives the shields.io badge),
`github` ("Data Analysis Repo" link) or `code` ("Code" link). `github:` and `code:` are different branches with
different link text, not aliases. No bibtex/`citation:` convention.

Talks (`YYYY-MM-DD-talk-N.md`, layout `talk`): `title`, `collection: talks`, `venue`, `conference`, `date`,
`location`. Body = the links paragraph; its first paragraph is also shown as the listing excerpt.

Research (`research-N.md`): `title`, `from`, `to`, `info` (Markdown), `venue`, `logo` (raw `<img>` string),
`external_url`. Tools (`tool-N.md`): `title`, `about`, `status`, `downloads` (pepy URL), `version` (PyPI URL),
optional `stars`, `codecov`, `doi`, `logo`, `external_url`. Tool badges are built by string splits on those
URLs in `archive_item.html` (`/projects/` for pepy, `/project/` for PyPI, `github.com/` + `/stargazers` for
stars); new items **must** use those exact URL shapes or the badge URL silently breaks.

Excerpt: for collection items the first blank-line-separated chunk of the body, rendered. Listings always emit
`<p class="archive__item-excerpt">` around it, even when empty, and the markup can nest `<p>` in `<p>`; this is
kept deliberately for pixel parity with the Jekyll output.

Assets: PDFs under `files/<Category>/`, per-item images `images/<collection>/<slug>.png`.

## Footguns

- **`assets/js/main.min.js` is a hand-built artifact committed to git.** `build.py` copies it verbatim and
  excludes `assets/js/_main.js` and `assets/js/plugins/`. Editing either has *no effect* until you run
  `npm run build:js` and commit the regenerated bundle.
- **Sass is libsass, deliberately.** It is the engine GitHub Pages used for this stylesheet, so the CSS is
  semantically identical to the old build (checked rule by rule). It is deprecated upstream and has no `@use`;
  `@import` keeps working. `build_sass()` passes `precision=10` to match the old number formatting. Switching
  to Dart Sass later means silencing/fixing `@import` deprecations and mixed-decls changes, and note that the
  PyPI `dart-sass` wheel ships non-executable binaries and does not work.
- **Only `--production` output is deployable.** Without the flag, `url` is blanked so every link is
  root-relative (self-contained for localhost) and the analytics snippet is omitted; canonical/og/sitemap/feed
  URLs are then relative too. CI passes `--production`. Missing GA4 locally is expected.
- **No HTML minification** (Jekyll's `compress.html` is gone). Output is larger on disk; GitHub gzips it.
- `_site/`, `.venv/`, `node_modules/` are git-ignored; `uv.lock` is committed and CI runs `uv sync --locked`.

## Styles

`assets/css/main.scss` is the entry (its `---` front matter is stripped before compiling). Import order matters:
`vendor/breakpoint` first (`_variables.scss` calls `breakpoint-set()`), then `layout/variables`, then
`layout/theme` (light/dark tokens: colors live in CSS custom properties; `_variables.scss` keeps a `-lit` Sass twin of each color so `mix()`/`lighten()` still work at build time. Never pass a themed `var()` variable into a color function; the rule is spelled out in the header of `_theme.scss`). `_sass/layout/_variables.scss` is the knob file for fonts, colors,
breakpoints, `$masthead-height`; every font variable aliases `"IBM Plex Mono"`, and changing it also needs the
Google Fonts `<link>` in `templates/head.html`. `_sass/vendor/` is untouched third-party code: override via
`_variables.scss`, never in place. Author sidebar links come from `author:` in `_config.yml`; blank a value to
hide a link. Icons are hardcoded Font Awesome 5.5 / Academicons tags, fonts self-hosted in `assets/fonts/`.

## Known leftovers (kept for parity, safe to clean up deliberately)

- `templates/default.html` hardcodes a second `<title>`/`og:*`/`twitter:*` block after `seo.html`'s, so every
  page has two `<title>` elements. It exists because `og:image` has no source otherwise; fixing it needs a
  site-level `og_image` plus removing the static block.
- `templates/head_custom.html` loads MathJax 2.7.4 from a CDN on every page; no content uses LaTeX. It also
  loads `assets/css/academicons.css` (separate stylesheet, four font formats) for two icons.
- Content hardcodes absolute `ilypopv.github.io/...` URLs (talk PDFs, a publication, the about page). They work
  via the 301 to `ilypopv.uk` but should become root-relative.
- `/NGS-Handbook/` and `/PHH-25/` on the same host are **other repositories**; this site neither builds nor
  can see them.
- `_includes/`-era dead code (comments, breadcrumbs, hero images, TOC sidebar, related posts, read-time) was
  dropped in the migration rather than ported. `terms.md`'s TOC is generated by `build_toc()` (`toc: true`).

## Python style

`build.py` follows ruff's rule set in `pyproject.toml` (pycodestyle, pyflakes, isort, bugbear, pyupgrade, simplify,
pathlib, pydocstyle with `convention = "google"`): every function, class and method has a Google-style docstring
(`Args:` / `Returns:` / `Yields:`), line length 120, type hints everywhere. `target-version` is `py39`, so use
`from __future__ import annotations` and avoid runtime `X | Y` unions.

## Commits

Conventional Commits with optional scope (`feat(build):`, `fix(config):`, `ci:`, `chore:`, `docs:`); the
pre-2026-05 history is terse lowercase and is not the convention to follow.
