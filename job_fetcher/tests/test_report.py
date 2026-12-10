import io
import json
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from unittest import mock

from job_fetcher import cli
from job_fetcher.models import CompanyStats, RunSummary, SiteError
from job_fetcher.report import render_report, report_filename, write_report

STARTED_AT = datetime(2026, 12, 3, 6, 5, 9)

VALID_CONFIG = json.dumps(
    {
        "companies": [
            {
                "name": "Acme",
                "links": [{"label": "Website", "url": "https://acme.example"}],
                "sites": [{"adapter": "acme", "url": "https://acme.example/jobs"}],
            }
        ]
    }
)


def sample_summary():
    return RunSummary(
        companies=4,
        sites=4,
        imported=4,
        failures=1,
        started_at=STARTED_AT,
        company_stats=[
            CompanyStats(name="beta Corp", found=2, new=1),
            CompanyStats(name="Zeta", found=5, new=2),
            CompanyStats(name="Alpha", found=2, new=0),
            CompanyStats(name="Delta", found=4, new=1),
            CompanyStats(name="gamma", found=2, new=0),
            CompanyStats(
                name="Broken <Co>",
                site_errors=[
                    SiteError(
                        site_url="https://broken.example/jobs?a=1&b=2",
                        adapter="broken",
                        error="HTTP 500 <server error>",
                    )
                ],
            ),
        ],
    )


class ReportTests(unittest.TestCase):
    def test_filename_uses_run_start_time(self):
        self.assertEqual(
            report_filename(STARTED_AT), "next-role-job-fetcher_261203-060509.html"
        )

    def test_heading_and_totals(self):
        page = render_report(sample_summary())

        self.assertIn("<title>next-role Job Fetcher 2026-12-03 06:05</title>", page)
        self.assertIn("<h1>next-role Job Fetcher 2026-12-03 06:05</h1>", page)
        self.assertIn("Number of new jobs: <strong>4</strong>", page)
        self.assertIn("Number of jobs found: <strong>15</strong>", page)

    def test_companies_sorted_by_new_jobs_then_jobs_found_then_name(self):
        page = render_report(sample_summary())

        positions = [
            page.index(f"<td>{name}</td>")
            for name in (
                "Zeta",  # 2 new
                "Delta",  # 1 new, 4 found
                "beta Corp",  # 1 new, 2 found
                "Alpha",  # 0 new, 2 found; name breaks the tie with gamma
                "gamma",
                "Broken &lt;Co&gt;",  # 0 new, 0 found
            )
        ]
        self.assertEqual(positions, sorted(positions))

    def test_site_failures_section_is_last_and_escaped(self):
        page = render_report(sample_summary())

        self.assertGreater(page.index("Site failures"), page.index("Companies"))
        self.assertIn("HTTP 500 &lt;server error&gt;", page)
        self.assertIn("https://broken.example/jobs?a=1&amp;b=2", page)
        self.assertNotIn("<Co>", page)
        self.assertNotIn("<server error>", page)

    def test_no_failures_shows_none(self):
        summary = RunSummary(
            started_at=STARTED_AT, company_stats=[CompanyStats(name="Acme")]
        )

        page = render_report(summary)

        self.assertIn('<h2>Site failures</h2>\n<p class="none">None</p>', page)

    def test_write_report_creates_missing_directory(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary) / "reports" / "nested"

            path = write_report(directory, sample_summary())

            self.assertEqual(path.parent, directory)
            self.assertEqual(path.name, "next-role-job-fetcher_261203-060509.html")
            self.assertIn("next-role Job Fetcher", path.read_text(encoding="utf-8"))


class CommandLineReportTests(unittest.TestCase):
    def run_main(self, argv, summary=None, stdin=VALID_CONFIG):
        output = io.StringIO()
        with (
            mock.patch.object(
                cli, "run_config", return_value=summary or sample_summary()
            ) as run,
            mock.patch("sys.stdin", io.StringIO(stdin)),
            mock.patch("sys.stdout", output),
        ):
            exit_code = cli.main(argv)
        self.run_config = run
        events = [json.loads(line)["event"] for line in output.getvalue().splitlines()]
        return exit_code, events

    def test_config_option_reads_the_file_instead_of_stdin(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "retry.json"
            path.write_text('{"companies": []}', encoding="utf-8")
            exit_code, events = self.run_main(["--config", str(path)], stdin="")

        config = self.run_config.call_args.args[0]
        self.assertEqual(config.companies, ())
        self.assertNotIn("configuration_failed", events)

    def test_stdin_is_read_without_config_option(self):
        self.run_main([])

        config = self.run_config.call_args.args[0]
        self.assertEqual([company.name for company in config.companies], ["Acme"])

    def test_missing_config_file_is_a_configuration_error(self):
        exit_code, events = self.run_main(["--config", "/nonexistent/config.json"])

        self.assertEqual(exit_code, 2)
        self.assertIn("configuration_failed", events)
        self.run_config.assert_not_called()

    def test_retry_dir_option_writes_retry_config(self):
        with tempfile.TemporaryDirectory() as temporary:
            exit_code, events = self.run_main(["--retry-dir", temporary])

            files = [path.name for path in Path(temporary).iterdir()]
            payload = json.loads(
                (Path(temporary) / files[0]).read_text(encoding="utf-8")
            )
        self.assertEqual(files, ["next-role-job-fetcher-retry_261203-060509.json"])
        self.assertEqual(payload, {"companies": []})
        self.assertIn("retry_config_written", events)

    def test_unwritable_retry_dir_fails_the_run(self):
        summary = sample_summary()
        summary.failures = 0
        with tempfile.TemporaryDirectory() as temporary:
            blocker = Path(temporary) / "not-a-directory"
            blocker.write_text("", encoding="utf-8")
            exit_code, events = self.run_main(["--retry-dir", str(blocker)], summary)
        self.assertEqual(exit_code, 1)
        self.assertIn("retry_config_failed", events)

    def test_no_report_without_option(self):
        with mock.patch.object(cli, "write_report") as write:
            exit_code, events = self.run_main([])

        write.assert_not_called()
        self.assertEqual(exit_code, 1)
        self.assertNotIn("report_written", events)

    def test_report_dir_option_writes_one_report(self):
        with tempfile.TemporaryDirectory() as temporary:
            exit_code, events = self.run_main(["--report-dir", temporary])

            files = [path.name for path in Path(temporary).iterdir()]
        self.assertEqual(files, ["next-role-job-fetcher_261203-060509.html"])
        self.assertIn("report_written", events)
        self.assertEqual(exit_code, 1)  # the sample run had a site failure

    def test_unwritable_report_dir_fails_the_run(self):
        summary = sample_summary()
        summary.failures = 0
        with tempfile.TemporaryDirectory() as temporary:
            blocker = Path(temporary) / "not-a-directory"
            blocker.write_text("", encoding="utf-8")
            exit_code, events = self.run_main(["--report-dir", str(blocker)], summary)
        self.assertEqual(exit_code, 1)
        self.assertIn("report_failed", events)


if __name__ == "__main__":
    unittest.main()
