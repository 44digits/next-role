# Browser extension and bookmarklet

## Problem and approach

While viewing a job description in Chrome or Firefox, the user should be able to
create a next-role job for it with as little copying as possible. They can also
attach a PDF of the description as a record.

Put the import form in next-role itself rather than in the extension. A new
session-authenticated **import page** (`/jobs/import/`) accepts initial values
from query parameters. A bookmarklet or extension extracts what it can from the
job page, then opens the import page in a popup window beside the job tab. The
user checks or corrects the fields, copying and pasting from the job tab where
needed, optionally attaches a PDF, and submits a normal Django form.

This keeps authentication, CSRF, validation, and the job-creation rules in
Django. The client side stays a thin, replaceable "extract and open" layer. No
API tokens are stored in the browser, and the user is assumed to be logged in to
next-role. If the session has expired, the standard login redirect returns to
the prefilled import page.

**PDFs are created by the user, not by next-role or the extension.** The user
makes their own PDF of the job description, for example with the browser's
Print → Save as PDF (Firefox Reader View first gives a cleaner result). They can
attach it on the import page if they want. Neither the extension nor the server
captures pages or generates PDFs.

Deliver in phases:

1. The import page with optional PDF upload, plus a bookmarklet that prefills it.
   This works in every browser with no extension. **Done** (implementation steps 1–3 below).
2. A cross-browser Manifest V3 extension with better extraction and a toolbar
   button.
3. Optional: a docked side panel instead of a popup window.

## Proposed scope and behavior

- **Import page (Django, `tracker` app)**
  - Add a login-required `GET/POST /jobs/import/` view and template that fit the
    popup's small window (narrow single-column layout).
  - Fields:
    - job title (required)
    - posting URL (required; saved as the `Job posting` job link)
    - company name (required)
    - company website link (required only when the company does not already
      exist, which preserves the "each company has one or more links" rule)
    - notes (optional)
    - job description PDF (optional file upload)
  - Read initial values from the query parameters `url`, `title`, `company`, and
    `company_url`. Query values are only initial form data: nothing is saved
    until the user submits the form with a valid CSRF token.
  - Suggest existing companies as the user types the company name (a datalist is
    enough), so the import page does not create near-duplicate companies.
  - Before creating anything, check the posting URL:
    - **already tracked:** show "Already tracked" with a link to that job, and
      offer to attach the PDF to it.
    - **tombstoned:** say the job was deleted, and point to the **Deleted job
      postings** admin entry to re-enable it.
  - Normalize the posting URL on the server: strip tracking parameters
    (`utm_*`, `gclid`, `fbclid`, `ref`/`source` where they are only tracking)
    and the fragment. Keep the normalized URL editable and visible in the form.
  - On success:
    - Create the job in the Job found stage.
    - If a PDF was attached, store it as a `JobDocument` of kind
      `job_description`, using the existing PDF validation (10 MB limit, `%PDF-`
      header check) and `pdfplumber` text extraction, so it shows in the job's
      document preview and document search.
    - Show a confirmation with links to the new job and to the board, plus a
      "Close window" button.
  - If the PDF fails validation, keep the other entered values and show the
    error next to the file field. The user re-selects only the file.
  - Add a link to the import page and the bookmarklet from the next-role UI (for
    example, the "new job" page). That page generates the bookmarklet with the
    current site origin built in.
- **Shared import logic**
  - Move the create-or-reuse logic from `JobImportAPIView.post` into a service
    function (for example `tracker/importing.py`) covering:
    - duplicate lookup
    - tombstone check
    - company get-or-create
    - company links
    - job creation
    - job links
  - The API and the import page both call it. Attaching the optional PDF stays
    in the import view.
  - API behavior, including exact URL matching, stays unchanged unless a
    separate decision applies the URL normalizer there too.
- **Bookmarklet (phase 1)**
  - A small self-contained `javascript:` URL. It must not load scripts from
    next-role, because strict Content-Security-Policy headers on job sites would
    block an injected `<script src>`.
  - Extraction order:
    1. schema.org `JobPosting` JSON-LD (`title`, `hiringOrganization.name`,
       `hiringOrganization.sameAs`/`url`)
    2. `og:title` / `og:site_name`
    3. `document.title`
    4. the current text selection, used as the title if the user selected
       something before clicking
  - Open `<origin>/jobs/import/?url=…&title=…&company=…&company_url=…` with
    `window.open` in a named popup window (about 480×800, placed to the right of
    the job tab where possible). Reuse the same window name so repeated clicks
    don't open stacks of windows.
  - Keep query values short: never put the description in the URL.
- **Extension (phase 2)**
  - Use [WXT](https://wxt.dev) with TypeScript to build MV3 packages for Chrome
    and Firefox from one source tree. WXT handles the manifest differences
    between the browsers, the `browser.*` vs `chrome.*` APIs, dev reloading, and
    zipping.
  - Permissions:
    - `activeTab` and `scripting`: read the current page only when the user
      clicks the toolbar button or uses the context-menu item.
    - `storage`: keep the next-role base URL, entered on the options page.
    - No host permissions. The extension never sends requests to next-role; it
      only opens the import page.
  - On click, inject the extractor into the active tab and get back the
    extracted fields, then open the import page in a popup window
    (`windows.create({type: "popup"})`) beside the current window.
  - Share the extractor module with the bookmarklet build, so the two extract
    identically.
  - Firefox needs `browser_specific_settings.gecko.id` and a minimum version
    with MV3 support. Chrome uses a background service worker, and Firefox a
    background script, as WXT generates.
- **Side panel (phase 3, optional)**
  - Chrome `sidePanel` and Firefox `sidebar_action` show an extension page that
    embeds the import page in an iframe.
  - This needs a framing exemption for the import view only (a
    `frame-ancestors` CSP naming the extension origins instead of
    `X-Frame-Options: DENY`). It must also work under third-party cookie
    restrictions on the session cookie.
  - Check that the file picker works inside the panel.
  - Only build it if the popup window proves awkward. The rest of the app stays
    unframeable.
- **Security and privacy**
  - No API tokens or passwords in the extension or bookmarklet. Authentication
    is the existing next-role session, with Django's CSRF protection on the
    import form.
  - The extension reads a page only on an explicit user action (`activeTab`).
    The only data it passes on is the few prefill fields, in the URL of the
    next-role origin the user configured.
  - Nothing is created from a GET request. Creation always needs the user's form
    submission.
  - Uploaded PDFs go through the existing validators. next-role never fetches
    job pages or renders third-party HTML, so there's no server-side request
    forgery or HTML-sanitizing risk to manage.
  - Keep `X-Frame-Options: DENY` for everything unless phase 3 is built.
- **Distribution (single user, private)**
  - Chrome: load unpacked from the WXT build output in developer mode. Publish
    to the Chrome Web Store only if wider distribution is wanted later.
  - Firefox: sign the extension as **unlisted** on addons.mozilla.org (AMO) and
    install the signed `.xpi`. Use `web-ext run` or a temporary add-on during
    development.
  - Bookmarklet: drag the link from the next-role page to the bookmarks bar.

## Folder layout

```text
browser-extension/
  browser_extension_plan.md
  README.md                  setup, build, load, sign, bookmarklet, and PDF tips
  package.json               WXT, TypeScript, test tooling
  wxt.config.ts              manifest settings for Chrome and Firefox
  src/
    extract/                 shared extractors (JSON-LD, Open Graph, title, selection, URL cleanup)
    entrypoints/
      background.ts          toolbar/context-menu handling, popup-window placement
      options/               next-role base URL setting
    bookmarklet/             bookmarklet entry, built to a minified javascript: URL
  tests/
    fixtures/                saved job pages (Greenhouse, Lever, Workday, LinkedIn, plain HTML)
```

The Django import view, template, service function, and URL normalizer live in
the `tracker` app, not in this folder.

## Implementation plan

1. Move the API's create-or-reuse logic into a shared service function. Keep the
   API tests passing unchanged.
2. Add the posting-URL normalizer and the import page:
   - form and prefill from query parameters
   - company suggestions
   - duplicate and tombstone handling
   - optional PDF upload stored as a `job_description` document
   - confirmation page
   - Add Django tests.
3. Add the bookmarklet:
   - shared extractor
   - build step producing the `javascript:` URL
   - generated drag link in the next-role UI
   - Test manually on a few real job boards in Chrome and Firefox.
4. Set up the WXT project:
   - options page for the base URL
   - toolbar button and context-menu item
   - popup-window opening
   - Load it unpacked in Chrome and with `web-ext run` in Firefox.
5. Document setup, building, loading, Firefox signing, bookmarklet installation,
   and how to make a good job-description PDF in `browser-extension/README.md`.
   Add the extension to the root README's Subprojects section.
6. Optional: side panel with a framing exemption for the import view only.

## Testing

- **Django:**
  - service function: create, existing URL, tombstone, company reuse
  - URL normalizer cases
  - import view:
    - login required and redirect back with the query string kept
    - CSRF required
    - prefill
    - validation, including a company link required only for a new company
  - PDF attachment:
    - none attached
    - a valid PDF stored as `job_description` with extracted text
    - a non-PDF or oversize file rejected, with the other fields kept
    - a PDF attached to an already-tracked job
- **Extension and bookmarklet:**
  - Vitest unit tests for the extractors and URL cleanup against saved fixture
    pages.
- **End to end:** Playwright with Chromium loading the unpacked extension
  against a local next-role:
  1. click the toolbar button on a fixture job page
  2. check the popup's prefilled fields
  3. attach a PDF
  4. submit
  5. check the job and its document exist
  - Test Firefox manually with `web-ext run` before each signed release.

## Notes and considerations

- Many sites provide schema.org `JobPosting` JSON-LD (Greenhouse, Lever, Workday,
  LinkedIn, Indeed and others), but coverage and accuracy vary. The import page
  is always the place to correct fields, so extraction only has to be good, not
  perfect.
- `window.open` from a bookmarklet can be blocked if the click isn't treated as
  a user gesture, or by popup blockers. Fall back to opening the import page in
  a new tab.
- Very strict sites may block bookmarklets entirely. The extension doesn't have
  that limit.
- Automatic PDF creation was considered and left out by decision. Options were:
  - Chrome's `debugger` + `Page.printToPDF`: needs an alarming permission and
    shows a "being debugged" banner.
  - Firefox's `tabs.saveAsPDF()`: only saves to disk.
  - Server-side rendering of a Readability snapshot: needs WeasyPrint, HTML
    sanitizing, and server-side request forgery protection.

  User-made PDFs are exact copies and add none of those costs. Revisit only if
  manual PDFs become a burden.
- Open decisions:
  - Whether the JSON API should also use the URL normalizer.
  - The default popup size and position.
