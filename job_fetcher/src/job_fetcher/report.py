"""Optional HTML report of a single fetcher run."""

from datetime import datetime
from html import escape
from pathlib import Path

from .models import CompanyStats, RunSummary

_FILENAME_FORMAT = "next-role-job-fetcher_%y%m%d-%H%M%S.html"
_HEADING_DATE_FORMAT = "%Y-%m-%d %H:%M"

_STYLE = """
:root {
  color-scheme: light dark;
  --bg: #ffffff; --fg: #1f2328; --muted: #59636e; --rule: #d1d9e0;
  --stripe: #f6f8fa; --accent: #0969da; --bad: #cf222e;
}
@media (prefers-color-scheme: dark) {
  :root {
    --bg: #0d1117; --fg: #e6edf3; --muted: #9198a1; --rule: #3d444d;
    --stripe: #151b23; --accent: #4493f8; --bad: #f85149;
  }
}
* { box-sizing: border-box; }
body {
  margin: 0; background: var(--bg); color: var(--fg);
  font: 16px/1.5 system-ui, -apple-system, "Segoe UI", sans-serif;
}
main { max-width: 46rem; margin: 0 auto; padding: 2rem 1.25rem 3rem; }
h1 { font-size: 1.6rem; margin: 0 0 1rem; }
h2 { font-size: 1.15rem; margin: 2.25rem 0 0.5rem; }
.totals { margin: 0; font-size: 1.05rem; }
.totals p { margin: 0.15rem 0; }
.totals strong { font-variant-numeric: tabular-nums; }
table { width: 100%; border-collapse: collapse; }
th, td { padding: 0.45rem 0.6rem; text-align: left; vertical-align: top; }
thead th {
  font-size: 0.85rem; color: var(--muted); font-weight: 600;
  border-bottom: 1px solid var(--rule);
}
tbody tr:nth-child(even) { background: var(--stripe); }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
td.zero { color: var(--muted); }
td.url { overflow-wrap: anywhere; }
td.url a { color: var(--accent); }
td.error { color: var(--bad); overflow-wrap: anywhere; }
p.none { color: var(--muted); margin: 0.25rem 0; }
"""


def report_filename(started_at: datetime) -> str:
    return started_at.strftime(_FILENAME_FORMAT)


def sorted_companies(stats: list[CompanyStats]) -> list[CompanyStats]:
    """Most new jobs first, then most jobs found, then name (case-insensitive)."""
    return sorted(
        stats, key=lambda item: (-item.new, -item.found, item.name.casefold())
    )


def render_report(summary: RunSummary) -> str:
    started_at = summary.started_at or datetime.now().astimezone()
    heading = f"next-role Job Fetcher {started_at.strftime(_HEADING_DATE_FORMAT)}"
    jobs_found = sum(item.found for item in summary.company_stats)

    return "\n".join(
        [
            "<!DOCTYPE html>",
            '<html lang="en">',
            "<head>",
            '<meta charset="utf-8">',
            '<meta name="viewport" content="width=device-width, initial-scale=1">',
            f"<title>{escape(heading)}</title>",
            f"<style>{_STYLE}</style>",
            "</head>",
            "<body>",
            "<main>",
            f"<h1>{escape(heading)}</h1>",
            '<div class="totals">',
            f"<p>Number of new jobs: <strong>{summary.imported}</strong></p>",
            f"<p>Number of jobs found: <strong>{jobs_found}</strong></p>",
            "</div>",
            _companies_section(summary.company_stats),
            _failures_section(summary.company_stats),
            "</main>",
            "</body>",
            "</html>",
            "",
        ]
    )


def write_report(directory: Path, summary: RunSummary) -> Path:
    started_at = summary.started_at or datetime.now().astimezone()
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / report_filename(started_at)
    path.write_text(render_report(summary), encoding="utf-8")
    return path


def _companies_section(stats: list[CompanyStats]) -> str:
    if not stats:
        return '<h2>Companies</h2>\n<p class="none">None</p>'
    rows = "\n".join(
        "<tr>"
        f"<td>{escape(item.name)}</td>"
        f"{_count_cell(item.found)}"
        f"{_count_cell(item.new)}"
        "</tr>"
        for item in sorted_companies(stats)
    )
    return (
        "<h2>Companies</h2>\n<table>\n<thead><tr>"
        '<th scope="col">Company</th>'
        '<th scope="col" class="num">Jobs found</th>'
        '<th scope="col" class="num">New jobs</th>'
        f"</tr></thead>\n<tbody>\n{rows}\n</tbody>\n</table>"
    )


def _failures_section(stats: list[CompanyStats]) -> str:
    failures = [(item.name, error) for item in stats for error in item.site_errors]
    if not failures:
        return '<h2>Site failures</h2>\n<p class="none">None</p>'
    rows = "\n".join(
        "<tr>"
        f"<td>{escape(name)}</td>"
        f'<td class="url"><a href="{escape(error.site_url)}">'
        f"{escape(error.site_url)}</a></td>"
        f'<td class="error">{escape(error.error)}</td>'
        "</tr>"
        for name, error in failures
    )
    return (
        "<h2>Site failures</h2>\n<table>\n<thead><tr>"
        '<th scope="col">Company</th>'
        '<th scope="col">Site</th>'
        '<th scope="col">Error</th>'
        f"</tr></thead>\n<tbody>\n{rows}\n</tbody>\n</table>"
    )


def _count_cell(value: int) -> str:
    css = "num zero" if value == 0 else "num"
    return f'<td class="{css}">{value}</td>'
