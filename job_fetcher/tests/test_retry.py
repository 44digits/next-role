import http.client
import json
import socket
import tempfile
import unittest
import urllib.error
from datetime import datetime
from pathlib import Path

from job_fetcher.adapters import (
    PaginationError,
    SiteScrapeError,
    UnknownAdapterError,
    is_retryable,
)
from job_fetcher.config import parse_config
from job_fetcher.models import RunSummary
from job_fetcher.retry import retry_filename, write_retry_config

STARTED_AT = datetime(2026, 12, 3, 6, 5, 9)


def caused_by(cause):
    error = SiteScrapeError("failed")
    error.__cause__ = cause
    return error


def http_error(code):
    return urllib.error.HTTPError("https://x.example", code, "error", {}, None)


def sample_config():
    return parse_config(
        {
            "companies": [
                {
                    "name": "Acme",
                    "links": [{"label": "Website", "url": "https://acme.example"}],
                    "keywords": ["GIS"],
                    "sites": [
                        {"adapter": "a", "url": "https://acme.example/one"},
                        {"adapter": "b", "url": "https://acme.example/two"},
                    ],
                }
            ]
        }
    )


class RetryableTests(unittest.TestCase):
    def test_rate_limits_server_and_network_errors_are_retryable(self):
        for cause in (
            http_error(429),
            http_error(503),
            http_error(504),
            http_error(408),
            urllib.error.URLError("connection refused"),
            TimeoutError("timed out"),
            socket.timeout("timed out"),
            http.client.IncompleteRead(b"partial"),
            ConnectionResetError(),
        ):
            with self.subTest(cause=cause):
                self.assertTrue(is_retryable(caused_by(cause)))

    def test_client_parse_and_config_errors_are_not_retryable(self):
        for error in (
            caused_by(http_error(404)),
            caused_by(http_error(403)),
            caused_by(json.JSONDecodeError("bad", "", 0)),
            SiteScrapeError("bad search_inputs"),
            PaginationError("repeated cursor"),
            UnknownAdapterError("no adapter"),
        ):
            with self.subTest(error=error):
                self.assertFalse(is_retryable(error))

    def test_implicit_context_is_checked(self):
        try:
            try:
                raise http_error(429)
            except urllib.error.HTTPError:
                raise SiteScrapeError("rate limited")  # noqa: B904
        except SiteScrapeError as error:
            self.assertTrue(is_retryable(error))

    def test_explicit_flag_wins(self):
        self.assertTrue(is_retryable(SiteScrapeError("skipped", retryable=True)))
        error = SiteScrapeError("not retryable", retryable=False)
        error.__cause__ = http_error(429)
        self.assertFalse(is_retryable(error))


class RetryFileTests(unittest.TestCase):
    def test_filename_uses_run_start(self):
        self.assertEqual(
            retry_filename(STARTED_AT), "next-role-job-fetcher-retry_261203-060509.json"
        )

    def test_writes_only_failed_sites_and_keeps_company_fields(self):
        company = sample_config().companies[0]
        summary = RunSummary(
            started_at=STARTED_AT, retry_sites=[(company, company.sites[1])]
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = write_retry_config(Path(temporary) / "retry", summary)
            payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(len(payload["companies"]), 1)
        entry = payload["companies"][0]
        self.assertEqual(entry["name"], "Acme")
        self.assertEqual(entry["keywords"], ["GIS"])
        self.assertEqual(
            entry["links"], [{"label": "Website", "url": "https://acme.example"}]
        )
        self.assertEqual(
            [site["url"] for site in entry["sites"]], ["https://acme.example/two"]
        )
        self.assertEqual(parse_config(payload).companies[0].sites, (company.sites[1],))

    def test_leaves_credential_search_inputs_out(self):
        company = parse_config(
            {
                "companies": [
                    {
                        "name": "USGS",
                        "links": [{"label": "Careers", "url": "https://usgs.example"}],
                        "sites": [
                            {
                                "adapter": "usajobs",
                                "url": "https://www.usajobs.gov/search/results/",
                                "search_inputs": {
                                    "organizations": ["IN08"],
                                    "api_key": "secret-key",
                                    "api_email": "me@example.com",
                                },
                            }
                        ],
                    }
                ]
            }
        ).companies[0]
        summary = RunSummary(
            started_at=STARTED_AT, retry_sites=[(company, company.sites[0])]
        )
        with tempfile.TemporaryDirectory() as temporary:
            path = write_retry_config(Path(temporary), summary)
            text = path.read_text(encoding="utf-8")

        self.assertNotIn("secret-key", text)
        self.assertNotIn("me@example.com", text)
        site = json.loads(text)["companies"][0]["sites"][0]
        self.assertEqual(site["search_inputs"], {"organizations": ["IN08"]})
        # The retry run's config is untouched.
        self.assertEqual(company.sites[0].search_inputs["api_key"], "secret-key")

    def test_writes_empty_list_when_nothing_failed(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = write_retry_config(
                Path(temporary), RunSummary(started_at=STARTED_AT)
            )
            payload = json.loads(path.read_text(encoding="utf-8"))

        self.assertEqual(payload, {"companies": []})
        self.assertEqual(parse_config(payload).companies, ())

    def test_existing_retry_files_are_kept(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            old = directory / "next-role-job-fetcher-retry_261201-060000.json"
            old.write_text('{"companies": []}\n', encoding="utf-8")

            write_retry_config(directory, RunSummary(started_at=STARTED_AT))

            self.assertEqual(
                sorted(path.name for path in directory.iterdir()),
                [
                    "next-role-job-fetcher-retry_261201-060000.json",
                    "next-role-job-fetcher-retry_261203-060509.json",
                ],
            )


if __name__ == "__main__":
    unittest.main()
