# Job Fetcher

The fetcher is a separate, one-shot Python command-line program. It reads a JSON
configuration from standard input, fetches listings through registered site
adapters, filters them, and submits matches to the authenticated Next Role
job-import API. It does not connect to the tracker database or run its own
scheduler.

## Configuration

Each company entry requires its name, one or more company links, and one or
more sites. Keywords are optional and use case-insensitive substring matching
against a posting's title and description; omit them (or use `[]`) to accept
every posting the adapter returns. Set `keyword_match` to `any` or `all` per
company. `locations` is optional; when configured, known non-matching locations
are skipped, while an unknown posting location is included and logged.

Each site specifies an adapter identifier and URL. Optional `search_inputs`
are passed to that adapter for site-specific fields such as country or location.
`max_pages` defaults to 100 and bounds pagination. Site adapters are Python
modules in the project-level `adapters/` directory; each module must define a
`register(registry)` function. The directory is Git-ignored, so adapter code is
local to the working tree and must be copied to each machine that runs the
fetcher.

Example configuration (replace the adapter identifier after an adapter has
been implemented):

```json
{
  "companies": [
    {
      "name": "Acme",
      "links": [
        { "label": "Website", "url": "https://acme.example" }
      ],
      "keywords": ["Python", "Django"],
      "keyword_match": "any",
      "locations": ["Remote", "Toronto"],
      "sites": [
        {
          "adapter": "replace-with-implemented-adapter",
          "url": "https://careers.acme.example/jobs",
          "search_inputs": { "country": "CA" },
          "max_pages": 50
        }
      ]
    }
  ]
}
```

## Local invocation

Install the independently managed project dependencies and run its tests:

```sh
cd job_fetcher
uv sync
PYTHONPATH=src uv run python -m unittest discover -s tests
uv run ruff check src tests
uv run ruff format --check src tests
```

Start the tracker app, create a scraper service user's API token as described in
the root README, export the API URL and token, and pipe your JSON configuration
file through standard input:

```sh
export JOB_IMPORT_API_URL='http://127.0.0.1:8000'
export JOB_IMPORT_API_TOKEN='replace-with-service-token'
PYTHONPATH=src uv run --no-dev python -m job_fetcher \
  < /path/to/job-fetcher-config.json
```

On the Raspberry Pi, the root README's systemd timer runs the same command on a
schedule, reading the URL and token from the project's `.env` file. The API
token is kept separate from the JSON configuration and out of Git.

For a future Lambda deployment, `job_fetcher.lambda_handler.handler(event,
context)` accepts the event as the same JSON configuration object. A scheduled
event should pass that object as its input. API credentials remain environment
secrets.

## Run report

Writing an HTML report is optional and off by default. Pass `--report-dir DIR`
to write one report per run into `DIR` (created if it is missing):

```sh
PYTHONPATH=src uv run --no-dev python -m job_fetcher \
  --report-dir ~/.local/share/next-role/reports \
  < /path/to/job-fetcher-config.json
```

Each report is named `next-role-job-fetcher_YYMMDD-HHMMSS.html` from the run's
local start time, and is a single self-contained page showing:

- the heading `next-role Job Fetcher <date>`
- the number of new jobs and the number of jobs found
- every configured company, sorted by new jobs (most first), then jobs
  found (most first), then name, with its jobs found and new jobs
- site failures, with each site's URL and error

"Jobs found" counts postings that passed the company's keyword and location
filters and were submitted to the tracker; "new jobs" are those the tracker had
not seen before. Without `--report-dir`, nothing is written. If the report
cannot be written, the run logs `report_failed` and exits nonzero; otherwise it
logs `report_written` with the file path. See
[example-report.html](./example-report.html) for a demo report made from
fictional data.

## Adapters, errors, and logs

Implement `SiteAdapter.fetch_page(site, cursor)` in a Python module under
`adapters/`, then register it with the module's `register(registry)` function.
Prefer a site's documented public API/feed; otherwise implement site-specific
HTML retrieval and parsing. Adapters should raise `SiteScrapeError` for request
or parsing failures. For job boards that list many employers, an adapter may
set `JobPosting.company` to the posting's hiring organization; the job-import
client then sends that name instead of the configured company name (the
configured company links are still sent). Do not bypass login, anti-bot
controls, site terms, robots guidance, or rate limits.

See [example.md](./example.md) for a generic JSON-feed adapter, its registration,
and matching configuration and response examples.

The fetcher writes structured JSON logs to stdout. A site or posting failure is
recorded with company/site context and does not stop later companies from
running. The final summary reports imports, duplicates, skips, and failures;
the process exits nonzero after the run if any site or posting failed. Transient
job-import API errors are retried with bounded backoff.
