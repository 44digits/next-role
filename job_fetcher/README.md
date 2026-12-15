# Job Fetcher

The fetcher is a separate, one-shot Python command-line program. It reads a JSON
configuration from a file (`--config`) or standard input, fetches listings through registered site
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
`max_pages` defaults to 2 and caps how many pages are fetched for each search
on that site: an adapter that runs one search per search term (such as
`search_terms: ["GIS", "Geospatial"]`) gets up to `max_pages` pages for every
term. When a search reaches the cap it stops there without an error, keeping
the postings already found; the run logs `page_limit_reached` and goes on to
the site's next search, if any. Site adapters are Python modules in the
project-level `adapters/` directory; each module must define a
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
the root README, export the API URL and token, and pass your JSON configuration
file with `--config PATH` (or pipe it through standard input, which is read when
`--config` is not given):

```sh
export JOB_IMPORT_API_URL='http://127.0.0.1:8000'
export JOB_IMPORT_API_TOKEN='replace-with-service-token'
PYTHONPATH=src uv run --no-dev python -m job_fetcher \
  --config /path/to/job-fetcher-config.json
```

A configuration with an empty company list (`{"companies": []}`) is valid; the
run fetches nothing and exits zero.

### Command-line options

All options are optional.

| Option | Effect |
| --- | --- |
| `--config PATH` | Read the JSON configuration from `PATH`, such as the main config or a retry file. Without it, the configuration is read from standard input. |
| `--report-dir DIR` | Write an HTML run report to `DIR`; see [Run report](#run-report). |
| `--retry-dir DIR` | Write a retry file to `DIR` listing the sites that failed with a rate limit, server or network error; see [Retry file](#retry-file). |
| `-h`, `--help` | Show the options and exit. |

`DIR` is created if it is missing. The exit status is 0 when every site and
posting succeeded, 1 when any failed or an output file could not be written,
and 2 when the configuration cannot be read or is invalid, or startup fails.

On the Raspberry Pi, the root README's systemd timer runs the fetcher on a
schedule, piping the configuration through standard input and reading the URL
and token from the project's `.env` file. The API token is kept separate from
the JSON configuration and out of Git.

The `usajobs` adapter needs a USAJOBS Search API key and the email address it
was issued to. Set them per site as the `api_key` and `api_email` search
inputs, or as `USAJOBS_API_KEY` and `USAJOBS_EMAIL` in `.env` (or exported for
a local run); a search input that is unset or blank falls back to its
environment variable. Without either, USAJOBS sites fail with a configuration
error and the rest of the run goes ahead.

For a future Lambda deployment, `job_fetcher.lambda_handler.handler(event,
context)` accepts the event as the same JSON configuration object. A scheduled
event should pass that object as its input. API credentials remain environment
secrets.

## Run report

Writing an HTML report is optional and off by default. Pass `--report-dir DIR`
to write one report per run into `DIR` (created if it is missing):

```sh
PYTHONPATH=src uv run --no-dev python -m job_fetcher \
  --config /path/to/job-fetcher-config.json \
  --report-dir ~/.local/share/next-role/reports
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

## Retry file

Some site failures clear up on their own: rate limits (HTTP 429), server errors
(5xx), timeouts and dropped connections. Pass `--retry-dir DIR` to write, at the
end of each run, a configuration listing only those sites, so a later run can
fetch just them:

```sh
PYTHONPATH=src uv run --no-dev python -m job_fetcher \
  --config /path/to/job-fetcher-config.json \
  --report-dir ~/.local/share/next-role/reports \
  --retry-dir ~/.local/share/next-role/retry
```

Each file is named `next-role-job-fetcher-retry_YYMMDD-HHMMSS.json` from the
run's local start time and uses the normal configuration format: every company
with a retryable failure, with all its fields but only its failed sites. Other
failures, such as invalid `search_inputs`, parse errors and unknown adapters,
are left out because a rerun would fail the same way; they still appear in the
report. When nothing needs a retry, the file holds `{"companies": []}`.

Credential search inputs (`api_key` and `api_email`) are never written to a
retry file, so a secret in the main configuration stays there. A retried site
that needs credentials therefore reads them from the environment: for USAJOBS,
set `USAJOBS_API_KEY` and `USAJOBS_EMAIL` if its sites may be retried.

Files are never overwritten or deleted, so clean them up separately. To rerun
the newest one later:

```sh
PYTHONPATH=src uv run --no-dev python -m job_fetcher \
  --config "$(ls -t ~/.local/share/next-role/retry/*.json | head -1)" \
  --report-dir ~/.local/share/next-role/reports \
  --retry-dir ~/.local/share/next-role/retry
```

If the file cannot be written, the run logs `retry_config_failed` and exits
nonzero; otherwise it logs `retry_config_written` with the file path.

## Adapters, errors, and logs

Implement `SiteAdapter.fetch_page(site, cursor)` in a Python module under
`adapters/`, then register it with the module's `register(registry)` function.
An adapter that runs several searches should also set
`PostingPage.next_search_cursor` to the cursor that starts its next search
(or leave it `None` on the last search), so the runner can count `max_pages`
per search and jump there when a search reaches the cap.
Prefer a site's documented public API/feed; otherwise implement site-specific
HTML retrieval and parsing. Adapters should raise `SiteScrapeError` for request
or parsing failures, chained (`raise ... from error`) to the underlying error.
The runner decides from that cause whether a failure belongs in the retry file;
an adapter can decide itself with `SiteScrapeError(..., retryable=True)`. For job boards that list many employers, an adapter may
set `JobPosting.company` to the posting's hiring organization; the job-import
client then sends that name instead of the configured company name (the
configured company links are still sent). Do not bypass login, anti-bot
controls, site terms, robots guidance, or rate limits.

See [example.md](./example.md) for a generic JSON-feed adapter, its registration,
and matching configuration and response examples.

The fetcher writes structured JSON logs to stdout. A site or posting failure is
recorded with company/site context, including whether it is `retryable`, and
does not stop later companies from running. The final summary reports imports, duplicates, skips, and failures;
the process exits nonzero after the run if any site or posting failed. Transient
job-import API errors are retried with bounded backoff.
