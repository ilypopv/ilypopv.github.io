# My Personal Homepage

Source of my academic homepage, <https://ilypopv.uk>: publications, talks, teaching, research, software and CV.

<a href="https://ilypopv.uk/"><img src="images/preview_master.png" title="Please welcome!" width="50%"/></a>

## Run locally

Requires [uv](https://docs.astral.sh/uv/).

```bash
uv sync                    # once
source .venv/bin/activate
serve                      # or: uv run build.py
```

The site opens at <http://127.0.0.1:4000> and rebuilds when a file changes. `CLAUDE.md` describes how the build
works and how to add content.

## History

**2026-12-16: moved from Jekyll to my own site generator.**
Until then the site was a fork of [AcademicPages](https://github.com/academicpages/academicpages.github.io), built
by the Jekyll that GitHub Pages runs. Now `build.py` (Python: Jinja2, markdown-it-py, libsass) builds it and
GitHub Actions deploys it. Content, markup, styles and page URLs are unchanged; the canonical URL now points at
`ilypopv.uk`.
