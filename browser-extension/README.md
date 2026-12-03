# next-role browser bookmarklet

A bookmarklet that opens next-role's job import page, prefilled from the job
description you're viewing. See
[browser_extension_plan.md](./browser_extension_plan.md) for the full design,
including the later browser extension.

## Install

In next-role, open the jobs board and click **Import bookmarklet**
(`/jobs/import/bookmarklet/`). Then drag the **+ next-role** button to your
bookmarks bar. That page builds the bookmarklet for the address you're
viewing next-role at, using the same build script described below. If the
address changes, reinstall the bookmark from there.

The bookmarklet opens next-role's `/jobs/import/` page. That page:

- requires you to be logged in;
- normalizes the posting URL;
- matches the company name to an existing company, ignoring case (a website is
  required only for a new company);
- optionally attaches a job description PDF.

For a posting that's already tracked, submitting only attaches the PDF. A
deleted posting can't be imported again until its entry is removed under
**Deleted job postings** in Django admin.

## Build

You only need a standalone build to install the bookmarklet without opening
next-role first.

The build uses only the Python standard library. This folder is its own uv
project, with its environment in `browser-extension/.venv`. Run these commands
from `browser-extension/`; `uv run` creates the environment on first use, or
create it with:

```sh
uv sync
```

Then build:

```sh
uv run python build_bookmarklet.py --origin https://your-next-role.example
```

Without `--origin`, the build uses `$NEXT_ROLE_ORIGIN`, then
`http://localhost:8000`. Output goes to `dist/` (ignored by Git):

- `dist/install.html`: open it in your browser and drag the **+ next-role**
  button to the bookmarks bar.
- `dist/bookmarklet.txt`: the `javascript:` URL, to paste into a bookmark's
  URL field by hand.

Rebuild and reinstall the bookmark whenever the source or the origin changes.

## What it does

Clicking the bookmark on a job page:

1. Reads the job title, company name, and company website from the page's
   schema.org `JobPosting` JSON-LD. If text is selected, it's used as the title.
   Otherwise the title falls back to `og:title`, then the page title. The
   company name falls back to `og:site_name`, unless that names a job board
   such as LinkedIn or Greenhouse.
2. Takes the page URL as the posting URL. It removes tracking parameters
   (`utm_*`, `gclid`, `gh_src`, `trk`, and similar) and the fragment, but keeps
   hash routes like `#/jobs/42`.
3. Opens `<origin>/jobs/import/?url=…&title=…&company=…&company_url=…` in a
   480×800 popup window, to the right of the browser window where it fits.
   If pop-ups are blocked, it tries a new tab, then shows an alert.

Nothing is saved until you submit the import page. To keep a PDF of the
description, print the job page to PDF (Firefox Reader View first gives a
cleaner result) and attach it on the import page.

## Source layout

- `src/extract/extract.js`: the shared page extractor
- `src/bookmarklet/bookmarklet.js`: builds the import URL and opens the window
- `build_bookmarklet.py`: joins and compacts the sources into the
  `javascript:` URL

Browsers remove newlines from bookmark URLs, so the source must:

- use `/* */` comments only, never `//`;
- end every statement with a semicolon;
- never contain two slashes in a row.

The build rejects `//`. The tests catch the other mistakes by running the
built code.

## Tests

The tests serve synthetic job pages from `tests/fixtures/` over local HTTP.
They run the built bookmarklet in headless Chromium and headless Firefox with
`window.open` stubbed, and check the import URL it would open:

```sh
uv run python -m unittest discover -s tests -v
```

Chromium is run directly. Firefox is driven through Selenium, a dev dependency
that `uv sync` and `uv run` install. On first run, Selenium downloads
geckodriver to `~/.cache/selenium` if it isn't already on `PATH`.

Set `CHROMIUM` or `FIREFOX` to use a different browser binary. Each browser's
tests are skipped if that browser isn't installed.
