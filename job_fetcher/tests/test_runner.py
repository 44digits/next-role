import http.client
import logging
import unittest
import urllib.error

from job_fetcher.adapters import AdapterRegistry, SiteScrapeError
from job_fetcher.api_client import APIClientError
from job_fetcher.config import parse_config
from job_fetcher.models import ImportResult, JobPosting, PostingPage
from job_fetcher.runner import JobFetcher


def site_config(companies):
    return parse_config({"companies": companies})


def company(name, adapter, *, url=None, keywords=None):
    return {
        "name": name,
        "links": [{"label": "Website", "url": f"https://{name.lower()}.example"}],
        "keywords": keywords or ["python"],
        "sites": [
            {
                "adapter": adapter,
                "url": url or f"https://{name.lower()}.example/jobs",
                "max_pages": 5,
            }
        ],
    }


class FakeAdapter:
    def __init__(self, pages):
        self.pages = pages
        self.cursors = []

    def fetch_page(self, site, cursor):
        self.cursors.append(cursor)
        if isinstance(self.pages, Exception):
            raise self.pages
        index = 0 if cursor is None else int(cursor)
        return self.pages[index]


class FakeImporter:
    def __init__(self, results=None):
        self.results = list(results or [])
        self.submissions = []

    def submit(self, company_config, posting):
        self.submissions.append((company_config.name, posting.url))
        if self.results:
            result = self.results.pop(0)
            if isinstance(result, Exception):
                raise result
            return result
        return ImportResult(job_id=len(self.submissions), created=True, status="found")


def quiet_logger():
    logger = logging.Logger("test.job_fetcher")
    logger.addHandler(logging.NullHandler())
    logger.propagate = False
    return logger


class RunnerTests(unittest.TestCase):
    def test_site_failure_is_logged_and_runner_continues_to_next_company(self):
        config = site_config(
            [
                company("Broken Co", "broken"),
                company("Working Co", "working"),
            ]
        )
        broken_adapter = FakeAdapter(SiteScrapeError("site timed out"))
        working_adapter = FakeAdapter(
            [
                PostingPage(
                    (
                        JobPosting(
                            title="Python developer",
                            url="https://working.example/jobs/1",
                        ),
                    )
                )
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("broken", broken_adapter)
        adapters.register("working", working_adapter)
        importer = FakeImporter()

        summary = JobFetcher(
            config,
            adapters,
            importer,
            quiet_logger(),
            run_id="run-test",
        ).run()

        self.assertEqual(summary.failures, 1)
        self.assertEqual(summary.imported, 1)
        self.assertEqual(summary.exit_code, 1)
        self.assertEqual(
            importer.submissions, [("Working Co", "https://working.example/jobs/1")]
        )

    def test_unexpected_adapter_exception_fails_only_that_site(self):
        config = site_config(
            [
                company("Broken Co", "broken"),
                company("Working Co", "working"),
            ]
        )
        error = http.client.IncompleteRead(b"partial")
        working_adapter = FakeAdapter(
            [
                PostingPage(
                    (
                        JobPosting(
                            title="Python developer",
                            url="https://working.example/jobs/1",
                        ),
                    )
                )
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("broken", FakeAdapter(error))
        adapters.register("working", working_adapter)
        importer = FakeImporter()

        summary = JobFetcher(
            config, adapters, importer, quiet_logger(), run_id="run-test"
        ).run()

        self.assertEqual(summary.failures, 1)
        self.assertEqual(summary.imported, 1)
        site_error = summary.company_stats[0].site_errors[0]
        self.assertIn("IncompleteRead", site_error.error)
        self.assertTrue(site_error.retryable)
        self.assertEqual(
            importer.submissions, [("Working Co", "https://working.example/jobs/1")]
        )

    def test_retryable_failures_are_collected_for_the_retry_config(self):
        rate_limited = company("Limited", "limited")
        rate_limited["sites"].append(
            {"adapter": "working", "url": "https://limited.example/other"}
        )
        config = site_config(
            [
                rate_limited,
                company("BadInput", "bad_input"),
                company("Down", "down"),
            ]
        )
        too_many = urllib.error.HTTPError(
            "https://limited.example/jobs", 429, "Too Many Requests", {}, None
        )
        limited_error = SiteScrapeError("rate limited")
        limited_error.__cause__ = too_many
        adapters = AdapterRegistry()
        adapters.register("limited", FakeAdapter(limited_error))
        adapters.register("working", FakeAdapter([PostingPage(())]))
        adapters.register(
            "bad_input", FakeAdapter(SiteScrapeError("bad search_inputs"))
        )
        adapters.register(
            "down", FakeAdapter(SiteScrapeError("skipped", retryable=True))
        )

        summary = JobFetcher(
            config, adapters, FakeImporter(), quiet_logger(), run_id="run-test"
        ).run()

        self.assertEqual(summary.failures, 3)
        retry = summary.retry_config()
        self.assertEqual(
            [
                (item.name, [site.url for site in item.sites])
                for item in retry.companies
            ],
            [
                ("Limited", ["https://limited.example/jobs"]),
                ("Down", ["https://down.example/jobs"]),
            ],
        )
        self.assertEqual(retry.companies[0].keywords, ("python",))
        self.assertFalse(summary.company_stats[1].site_errors[0].retryable)

    def test_empty_config_runs_nothing(self):
        summary = JobFetcher(
            site_config([]),
            AdapterRegistry(),
            FakeImporter(),
            quiet_logger(),
            run_id="run-test",
        ).run()

        self.assertEqual(summary.exit_code, 0)
        self.assertEqual(summary.sites, 0)
        self.assertEqual(summary.retry_config().companies, ())

    def test_pagination_fetches_pages_and_stops_at_terminal_page(self):
        config = site_config([company("Acme", "paged")])
        adapter = FakeAdapter(
            [
                PostingPage(
                    (JobPosting("Python one", "https://jobs.example/1"),),
                    next_cursor="1",
                ),
                PostingPage((JobPosting("Python two", "https://jobs.example/2"),)),
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("paged", adapter)

        summary = JobFetcher(config, adapters, FakeImporter(), quiet_logger()).run()

        self.assertEqual(adapter.cursors, [None, "1"])
        self.assertEqual(summary.pages, 2)
        self.assertEqual(summary.imported, 2)
        self.assertEqual(summary.failures, 0)

    def test_repeated_pagination_cursor_is_a_site_failure(self):
        config = site_config([company("Acme", "loop")])
        adapter = FakeAdapter(
            [
                PostingPage((), next_cursor="1"),
                PostingPage((), next_cursor="1"),
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("loop", adapter)

        summary = JobFetcher(config, adapters, FakeImporter(), quiet_logger()).run()

        self.assertEqual(summary.failures, 1)
        self.assertEqual(summary.exit_code, 1)

    def test_page_limit_stops_site_without_error_and_keeps_its_postings(self):
        config = site_config(
            [
                {
                    **company("Slow Co", "slow"),
                    "sites": [
                        {
                            "adapter": "slow",
                            "url": "https://slow.example/jobs",
                            "max_pages": 2,
                        }
                    ],
                },
                company("Fast Co", "fast"),
            ]
        )
        slow = FakeAdapter(
            [
                PostingPage(
                    (JobPosting("Python one", "https://slow.example/1"),),
                    next_cursor="1",
                ),
                PostingPage(
                    (JobPosting("Python two", "https://slow.example/2"),),
                    next_cursor="2",
                ),
                PostingPage(
                    (JobPosting("Python three", "https://slow.example/3"),),
                ),
            ]
        )
        fast = FakeAdapter(
            [PostingPage((JobPosting("Python engineer", "https://fast.example/1"),))]
        )
        adapters = AdapterRegistry()
        adapters.register("slow", slow)
        adapters.register("fast", fast)
        importer = FakeImporter()

        with self.assertLogs("test.page_limit", level="INFO") as logs:
            logger = logging.getLogger("test.page_limit")
            summary = JobFetcher(config, adapters, importer, logger).run()

        self.assertEqual(slow.cursors, [None, "1"])
        self.assertEqual(summary.failures, 0)
        self.assertEqual(summary.exit_code, 0)
        self.assertEqual(summary.pages, 3)
        self.assertEqual(
            [url for _, url in importer.submissions],
            [
                "https://slow.example/1",
                "https://slow.example/2",
                "https://fast.example/1",
            ],
        )
        self.assertEqual(summary.retry_sites, [])
        self.assertIn("page_limit_reached", [r.getMessage() for r in logs.records])

    def test_page_limit_counts_pages_per_search(self):
        class SearchAdapter:
            """Two searches with three pages each; cursors are "<search>:<page>"."""

            def __init__(self):
                self.cursors = []

            def fetch_page(self, site, cursor):
                self.cursors.append(cursor)
                search, page = map(int, (cursor or "0:1").split(":"))
                following = "1:1" if search == 0 else None
                posting = JobPosting(
                    f"Python {search}-{page}", f"https://jobs.example/{search}/{page}"
                )
                next_cursor = f"{search}:{page + 1}" if page < 3 else following
                return PostingPage(
                    (posting,), next_cursor=next_cursor, next_search_cursor=following
                )

        config = site_config(
            [
                {
                    **company("Acme", "search"),
                    "sites": [
                        {
                            "adapter": "search",
                            "url": "https://acme.example/jobs",
                            "max_pages": 2,
                        }
                    ],
                }
            ]
        )
        adapter = SearchAdapter()
        adapters = AdapterRegistry()
        adapters.register("search", adapter)

        summary = JobFetcher(config, adapters, FakeImporter(), quiet_logger()).run()

        # Each search stops after two pages; the second search still runs.
        self.assertEqual(adapter.cursors, [None, "0:2", "1:1", "1:2"])
        self.assertEqual(summary.pages, 4)
        self.assertEqual(summary.imported, 4)
        self.assertEqual(summary.failures, 0)

    def test_page_count_restarts_when_adapter_moves_to_next_search(self):
        config = site_config(
            [
                {
                    **company("Acme", "search"),
                    "sites": [
                        {
                            "adapter": "search",
                            "url": "https://acme.example/jobs",
                            "max_pages": 1,
                        }
                    ],
                }
            ]
        )
        # One page per search: the adapter's own next cursor starts each search.
        adapter = FakeAdapter(
            [
                PostingPage((), next_cursor="1", next_search_cursor="1"),
                PostingPage((), next_cursor="2", next_search_cursor="2"),
                PostingPage((), next_cursor="9"),
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("search", adapter)

        summary = JobFetcher(config, adapters, FakeImporter(), quiet_logger()).run()

        self.assertEqual(adapter.cursors, [None, "1", "2"])
        self.assertEqual(summary.failures, 0)

    def test_invalid_next_search_cursor_is_a_site_failure(self):
        config = site_config([company("Acme", "bad")])
        adapter = FakeAdapter([PostingPage((), next_search_cursor="")])
        adapters = AdapterRegistry()
        adapters.register("bad", adapter)

        summary = JobFetcher(config, adapters, FakeImporter(), quiet_logger()).run()

        self.assertEqual(summary.failures, 1)

    def test_import_error_is_counted_and_later_postings_continue(self):
        config = site_config([company("Acme", "test")])
        adapter = FakeAdapter(
            [
                PostingPage(
                    (
                        JobPosting("Python one", "https://jobs.example/1"),
                        JobPosting("Python two", "https://jobs.example/2"),
                    )
                )
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("test", adapter)
        importer = FakeImporter(
            [
                APIClientError("service unavailable"),
                ImportResult(job_id=2, created=True, status="found"),
            ]
        )

        summary = JobFetcher(config, adapters, importer, quiet_logger()).run()

        self.assertEqual(summary.failures, 1)
        self.assertEqual(summary.imported, 1)
        self.assertEqual(len(importer.submissions), 2)

    def test_keyword_misses_are_skipped_without_api_calls(self):
        config = site_config([company("Acme", "test", keywords=["golang"])])
        adapter = FakeAdapter(
            [PostingPage((JobPosting("Python engineer", "https://jobs.example/1"),))]
        )
        adapters = AdapterRegistry()
        adapters.register("test", adapter)
        importer = FakeImporter()

        summary = JobFetcher(config, adapters, importer, quiet_logger()).run()

        self.assertEqual(summary.skipped_keywords, 1)
        self.assertEqual(importer.submissions, [])

    def test_company_stats_count_found_and_new_jobs_per_company(self):
        config = site_config(
            [
                company("Alpha", "alpha"),
                company("Broken Co", "broken"),
            ]
        )
        alpha_adapter = FakeAdapter(
            [
                PostingPage(
                    (
                        JobPosting(
                            title="Python developer",
                            url="https://alpha.example/jobs/1",
                        ),
                        JobPosting(
                            title="Senior Python engineer",
                            url="https://alpha.example/jobs/2",
                        ),
                        JobPosting(
                            title="Accountant",
                            url="https://alpha.example/jobs/3",
                        ),
                    )
                )
            ]
        )
        adapters = AdapterRegistry()
        adapters.register("alpha", alpha_adapter)
        adapters.register("broken", FakeAdapter(SiteScrapeError("site timed out")))
        importer = FakeImporter(
            [
                ImportResult(job_id=1, created=True, status="found"),
                ImportResult(job_id=2, created=False, status="found"),
            ]
        )

        summary = JobFetcher(
            config, adapters, importer, quiet_logger(), run_id="run-test"
        ).run()

        alpha, broken = summary.company_stats
        self.assertEqual((alpha.name, alpha.found, alpha.new), ("Alpha", 2, 1))
        self.assertEqual(alpha.site_errors, [])
        self.assertEqual((broken.name, broken.found, broken.new), ("Broken Co", 0, 0))
        self.assertEqual(len(broken.site_errors), 1)
        self.assertEqual(broken.site_errors[0].adapter, "broken")
        self.assertEqual(broken.site_errors[0].error, "site timed out")
        self.assertIsNotNone(summary.started_at)
        self.assertLessEqual(summary.started_at, summary.finished_at)


if __name__ == "__main__":
    unittest.main()
