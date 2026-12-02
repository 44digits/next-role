"""Build the next-role bookmarklet as a javascript: URL.

Usage:
    uv run python build_bookmarklet.py [--origin https://next-role.example] [--out dist]

The origin defaults to $NEXT_ROLE_ORIGIN, then http://localhost:8000. Outputs:
    dist/bookmarklet.txt  the javascript: URL, to paste into a bookmark
    dist/install.html     a page with a link to drag to the bookmarks bar

Standard library only, so it runs without Node.
"""

import argparse
import html
import json
import os
import re
import sys
from pathlib import Path
from urllib.parse import quote, urlsplit

ROOT = Path(__file__).resolve().parent
SOURCES = [
    ROOT / "src" / "extract" / "extract.js",
    ROOT / "src" / "bookmarklet" / "bookmarklet.js",
]
ORIGIN_PLACEHOLDER = "__NEXT_ROLE_ORIGIN__"
DEFAULT_ORIGIN = "http://localhost:8000"
# Characters left readable in the URL. Everything else, including "%", "#",
# quotes, spaces and backslashes, is percent-encoded.
URL_SAFE = "!$&'()*+,;=:@/?~-_.{}[]<>|^"


class BuildError(Exception):
    pass


def normalize_origin(origin):
    parts = urlsplit(origin.strip())
    if parts.scheme not in ("http", "https") or not parts.netloc:
        raise BuildError(f"Origin must be an http(s) URL, got {origin!r}")
    if parts.path not in ("", "/") or parts.query or parts.fragment:
        raise BuildError(f"Origin must not have a path, query or fragment: {origin!r}")
    return f"{parts.scheme}://{parts.netloc}"


def compact_source(source):
    """Strip comments and newlines; browsers drop newlines from bookmarks."""
    code = re.sub(r"/\*.*?\*/", "", source, flags=re.DOTALL)
    if "//" in code:
        line = next(line for line in code.splitlines() if "//" in line)
        raise BuildError(
            "Source contains '//', which breaks once newlines are removed: "
            f"{line.strip()}"
        )
    lines = (line.strip() for line in code.splitlines())
    return " ".join(line for line in lines if line)


def build_code(origin):
    """Return the bookmarklet's JavaScript, before URL encoding."""
    origin = normalize_origin(origin)
    code = " ".join(compact_source(path.read_text()) for path in SOURCES)
    if code.count(ORIGIN_PLACEHOLDER) != 1:
        raise BuildError(f"Expected exactly one {ORIGIN_PLACEHOLDER} placeholder")
    code = code.replace(ORIGIN_PLACEHOLDER, json.dumps(origin))
    return f"(function(){{{code}}})();"


def build_url(origin):
    return "javascript:" + quote(build_code(origin), safe=URL_SAFE)


def install_page(url, origin):
    return f"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<title>next-role bookmarklet</title>
<style>
  body {{ font: 16px/1.5 system-ui, sans-serif; max-width: 40rem;
    margin: 3rem auto; padding: 0 1rem; }}
  a.bookmarklet {{ display: inline-block; padding: .5rem 1rem; border-radius: .5rem;
    background: #1f6feb; color: #fff; text-decoration: none; font-weight: 600; }}
  code {{ background: #eee; padding: .1rem .3rem; border-radius: .25rem; }}
</style>
</head>
<body>
<h1>next-role bookmarklet</h1>
<p>Drag this button to your bookmarks bar:</p>
<p><a class="bookmarklet" href="{html.escape(url, quote=True)}">+ next-role</a></p>
<p>It opens the import page at <code>{html.escape(origin)}</code>.</p>
<p>On a job description page, click the bookmark. The import page opens in a
small window, filled in from the job page. Check the fields, optionally attach
a PDF of the description, and submit.</p>
<p>Chrome hides the bookmarks bar by default; press Ctrl+Shift+B (Cmd+Shift+B
on macOS) to show it.</p>
</body>
</html>
"""


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--origin",
        default=os.environ.get("NEXT_ROLE_ORIGIN", DEFAULT_ORIGIN),
        help="next-role origin, e.g. https://next-role.example",
    )
    parser.add_argument("--out", default=str(ROOT / "dist"), help="output directory")
    args = parser.parse_args(argv)
    try:
        origin = normalize_origin(args.origin)
        url = build_url(origin)
    except BuildError as error:
        print(f"error: {error}", file=sys.stderr)
        return 1
    out = Path(args.out)
    out.mkdir(parents=True, exist_ok=True)
    (out / "bookmarklet.txt").write_text(url + "\n")
    (out / "install.html").write_text(install_page(url, origin))
    print(f"Built bookmarklet for {origin} ({len(url)} characters)")
    print(f"  {out / 'bookmarklet.txt'}")
    print(f"  {out / 'install.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
