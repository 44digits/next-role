"""End-to-end tests for the built bookmarklet, run in headless Chromium and Firefox.

Run from browser-extension/:
    uv run python -m unittest discover -s tests

Each test serves a fixture page over local HTTP, appends the built
bookmarklet (decoded from its javascript: URL, so the real artifact is
tested) with window.open and alert stubbed, and reads back what it did.
Set CHROMIUM or FIREFOX to choose a browser binary. Firefox is driven
through Selenium, which fetches geckodriver on first use if it isn't on PATH.
"""

import html
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from functools import partial
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

import build_bookmarklet  # noqa: E402

try:
    from selenium import webdriver
    from selenium.webdriver.common.by import By
except ImportError:  # pragma: no cover - selenium is a dev dependency
    webdriver = None

FIXTURES = Path(__file__).resolve().parent / "fixtures"
ORIGIN = "https://next-role.test"
CHROMIUM = (
    os.environ.get("CHROMIUM")
    or shutil.which("chromium")
    or shutil.which("google-chrome")
)
FIREFOX = (
    os.environ.get("FIREFOX") or shutil.which("firefox") or shutil.which("firefox-esr")
)

STUBS = """<script>
window.__calls = {open: [], alert: [], errors: []};
window.__openResults = [];
window.addEventListener("error", function (event) {
  window.__calls.errors.push(String(event.message));
});
window.open = function (url, name, features) {
  window.__calls.open.push([url, name, features]);
  var result = window.__openResults.shift();
  return result === undefined ? {focus: function () {}} : result;
};
window.alert = function (message) { window.__calls.alert.push(message); };
</script>"""

REPORT = """<script>
var pre = document.createElement("pre");
pre.id = "nextrole-result";
pre.textContent = JSON.stringify(window.__calls);
document.body.appendChild(pre);
</script>"""

SELECT_PICK = """<script>
var range = document.createRange();
range.selectNodeContents(document.getElementById("pick"));
window.getSelection().addRange(range);
</script>"""

BLOCK_POPUPS = "<script>window.__openResults = [null, null];</script>"


class QuietHandler(SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class BookmarkletCases:
    """Browser-independent cases; subclasses implement load_result()."""

    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.tmp = tempfile.TemporaryDirectory()
        cls.pages = Path(cls.tmp.name) / "pages"
        cls.pages.mkdir()
        url = build_bookmarklet.build_url(ORIGIN)
        cls.code = unquote(url.removeprefix("javascript:"))
        handler = partial(QuietHandler, directory=str(cls.pages))
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=cls.server.serve_forever, daemon=True).start()
        cls.base = f"http://127.0.0.1:{cls.server.server_address[1]}"

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()
        cls.tmp.cleanup()
        super().tearDownClass()

    def load_result(self, page_url):
        """Load page_url and return the text of the #nextrole-result element."""
        raise NotImplementedError

    def run_page(self, fixture, query="", setup=""):
        page = (FIXTURES / fixture).read_text()
        injected = STUBS + setup + f"<script>{self.code}</script>" + REPORT
        name = f"{self.id().rsplit('.', 1)[-1]}-{fixture}"
        (self.pages / name).write_text(page.replace("</body>", injected + "</body>"))
        page_url = f"{self.base}/{name}{query}"
        calls = json.loads(self.load_result(page_url))
        self.assertEqual(calls["errors"], [])
        return calls, page_url

    def import_params(self, calls):
        self.assertTrue(calls["open"], "window.open was not called")
        url, name, features = calls["open"][0]
        parts = urlsplit(url)
        self.assertEqual(f"{parts.scheme}://{parts.netloc}", ORIGIN)
        self.assertEqual(parts.path, "/jobs/import/")
        self.assertEqual(name, "next-role-import")
        self.assertIn("popup=yes", features)
        self.assertIn("width=480", features)
        return {key: values[0] for key, values in parse_qs(parts.query).items()}

    def test_json_ld_posting(self):
        calls, page_url = self.run_page(
            "greenhouse.html", "?gh_src=abc&utm_source=x&id=7&UTM_Medium=y#apply"
        )
        params = self.import_params(calls)
        self.assertEqual(params["title"], "GIS Analyst")
        self.assertEqual(params["company"], "Acme Mapping & Survey")
        self.assertEqual(params["company_url"], "https://acme.example/")
        self.assertEqual(params["url"], page_url.split("?")[0] + "?id=7")
        self.assertEqual(calls["alert"], [])

    def test_selection_overrides_title(self):
        calls, _ = self.run_page("greenhouse.html", setup=SELECT_PICK)
        params = self.import_params(calls)
        self.assertEqual(params["title"], "Senior GIS Analyst (Remote)")
        self.assertEqual(params["company"], "Acme Mapping & Survey")

    def test_graph_array_type_and_bad_json_ld(self):
        calls, _ = self.run_page("graph.html")
        params = self.import_params(calls)
        self.assertEqual(params["title"], "Geospatial Engineer")
        self.assertEqual(params["company"], "Contoso")
        # javascript: sameAs is ignored in favour of the http(s) url.
        self.assertEqual(params["company_url"], "https://contoso.example/")

    def test_open_graph_skips_job_board_site_name(self):
        calls, _ = self.run_page("linkedin.html", "?trk=public_jobs&refId=abc")
        params = self.import_params(calls)
        self.assertEqual(
            params["title"], "Contoso hiring GIS Developer in Denver, CO | LinkedIn"
        )
        self.assertNotIn("company", params)
        self.assertNotIn("company_url", params)
        self.assertNotIn("?", params["url"])

    def test_document_title_and_site_name(self):
        calls, _ = self.run_page("plain.html")
        params = self.import_params(calls)
        self.assertEqual(params["title"], "Senior Cartographer")
        self.assertEqual(params["company"], "Fabrikam")

    def test_hash_route_is_kept(self):
        calls, _ = self.run_page("plain.html", "?utm_campaign=z#/jobs/42")
        params = self.import_params(calls)
        self.assertTrue(
            params["url"].endswith("/test_hash_route_is_kept-plain.html#/jobs/42")
        )

    def test_blocked_popup_falls_back_then_alerts(self):
        calls, _ = self.run_page("plain.html", setup=BLOCK_POPUPS)
        self.assertEqual(
            [call[1] for call in calls["open"]], ["next-role-import", "_blank"]
        )
        self.assertEqual(len(calls["alert"]), 1)
        self.assertIn("Allow pop-ups", calls["alert"][0])


@unittest.skipUnless(CHROMIUM, "Chromium is not installed")
class ChromiumBookmarkletTests(BookmarkletCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.profile = Path(cls.tmp.name) / "chromium-profile"

    def load_result(self, page_url):
        result = subprocess.run(
            [
                CHROMIUM,
                "--headless",
                "--disable-gpu",
                "--no-first-run",
                f"--user-data-dir={self.profile}",
                "--dump-dom",
                page_url,
            ],
            capture_output=True,
            text=True,
            timeout=60,
        )
        match = re.search(r'<pre id="nextrole-result">(.*?)</pre>', result.stdout, re.S)
        self.assertIsNotNone(
            match, f"No result in page output:\n{result.stderr[-2000:]}"
        )
        return html.unescape(match.group(1))


@unittest.skipUnless(FIREFOX, "Firefox is not installed")
@unittest.skipUnless(webdriver, "Selenium is not installed (uv sync installs it)")
class FirefoxBookmarkletTests(BookmarkletCases, unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        options = webdriver.FirefoxOptions()
        options.add_argument("-headless")
        options.binary_location = FIREFOX
        try:
            cls.driver = webdriver.Firefox(options=options)
        except Exception:
            cls.tearDownClass()
            raise

    @classmethod
    def tearDownClass(cls):
        driver = getattr(cls, "driver", None)
        if driver is not None:
            driver.quit()
        super().tearDownClass()

    def load_result(self, page_url):
        self.driver.get(page_url)
        return self.driver.find_element(By.ID, "nextrole-result").text


class BuildTests(unittest.TestCase):
    def test_url_has_no_raw_newlines_or_fragments(self):
        url = build_bookmarklet.build_url("http://localhost:8000/")
        self.assertTrue(url.startswith("javascript:(function(){"))
        for character in ("\n", "\r", "#", " ", '"'):
            self.assertNotIn(character, url)
        self.assertIn(json.dumps("http://localhost:8000"), unquote(url))

    def test_rejects_bad_origins(self):
        origins = (
            "ftp://example.com",
            "localhost:8000",
            "https://x.example/app",
            "https://x.example/?a=1",
        )
        for origin in origins:
            with (
                self.subTest(origin=origin),
                self.assertRaises(build_bookmarklet.BuildError),
            ):
                build_bookmarklet.build_url(origin)

    def test_rejects_line_comments(self):
        with self.assertRaises(build_bookmarklet.BuildError):
            build_bookmarklet.compact_source("var a = 1; // comment\nvar b = 2;")


if __name__ == "__main__":
    unittest.main()
