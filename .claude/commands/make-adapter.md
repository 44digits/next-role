---
description: Create a job_fetcher site adapter for a company's careers page
argument-hint: <company name> <careers URL> [title keywords; default GIS, Geospatial or FME]
---
Create a job_fetcher adapter from this request:

$ARGUMENTS

From the request above, work out the company name, the careers-page URL and the
title keywords (for example "GIS or Geospatial in the title"). If the company
name or URL is missing, ask before doing anything else. If no keywords are given,
default to "GIS", "Geospatial" or "FME" in the title
(`keywords: ["GIS", "Geospatial", "FME"]`, `keyword_match: "any"`).

Follow the existing conventions:

1. Read `job_fetcher/README.md` and `job_fetcher/example.md`. Then read the
   existing adapters in `job_fetcher/adapters/` (for example `paycor.py`,
   `paylocity.py` and `governmentjobs.py`) and their tests in
   `job_fetcher/adapters/tests/`.
2. Identify the platform behind the URL (Paycom, Paycor, Workday, Greenhouse
   and so on).
   - If an adapter for that platform already exists, reuse it. Only add a config
     entry, and extend the adapter only if this site needs it.
   - Otherwise, write a new module in `job_fetcher/adapters/`. Name it after the
     platform if it is a shared ATS, or after the company if the site is unique.
     The module needs a `register(registry)` function.
3. Inspect the live site to find the real data source. Prefer a JSON or API
   endpoint over parsing HTML. Do not bypass login, anti-bot controls, site
   terms, robots guidance or rate limits. Raise `SiteScrapeError` or
   `PaginationError` on failures.
4. Add a test file, `job_fetcher/adapters/tests/test_<module>.py`, in the same
   style as the existing tests. Use recorded or synthetic responses, with no
   live network calls.
5. Add or update the company's entry in
   `job_fetcher/adapters/job_fetcher_config.json`. Include `links` and
   `keywords`, set `keyword_match: "any"`, and add `sites` with the adapter id
   and URL. Use `search_inputs` if the site supports server-side filtering.
   Then add the company name, exactly as written in the config's `name`, to
   `job_fetcher/adapters/CompanyList.txt` (one name per line). Keep the list
   in case-insensitive alphabetical order and do not add a duplicate if the
   company is already listed.
6. From `job_fetcher/`, run the adapter tests together with the existing suite
   (`PYTHONPATH=src uv run python -m unittest discover -s adapters/tests` and
   `PYTHONPATH=src uv run python -m unittest discover -s tests`), then run `uv run ruff check` and `uv run ruff format --check` on `src`,
   `tests` and `adapters`.
7. Do one live fetch of the first page. Report how many postings matched the
   keywords and list a few of their titles.

Do not commit. Finish with a summary of the files you added or changed
(including `CompanyList.txt`), the test results, and the live-fetch results.
