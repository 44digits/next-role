# Job application and contacts manager

## Problem and approach

Build a Python web application for organizing job opportunities, application progress, job-related PDFs, company contacts, interactions, and search/analytics. Provide a drag-and-drop kanban board with jobs grouped by their current application status. Start with manually entered job links; keep the design small enough to self-host on a low-end 32-bit Raspberry Pi without building automated job discovery into the first release.

Use Django for its integrated data modeling, forms, authentication foundation, and admin; SQLite for relational data; and server-rendered pages for a focused CRUD-oriented first release. Run the application directly from the command line with `uv` and Gunicorn, supervised by systemd, with no container runtime. Keep the SQLite database and uploaded PDFs on the host's persistent storage, behind a storage abstraction so object storage can be introduced later.

## Database relationship diagram

```mermaid
erDiagram
    JOB_DOCUMENT {
        int id PK
        int job_id FK
        string kind
        string original_name
        string file_path
        text extracted_text
        datetime uploaded_at
    }

    COMPANY {
        int id PK
        string name
        text notes
    }

    COMPANY_LINK {
        int id PK
        int company_id FK
        string label
        string url
    }

    JOB {
        int id PK
        int company_id FK
        string title
        text notes
    }

    JOB_LINK {
        int id PK
        int job_id FK
        string label
        string url
    }

    CONTACT {
        int id PK
        int company_id FK
        string first_name
        string last_name
        string title
        string email
        string phone
        datetime last_contacted_at
    }

    JOB_STATUS_HISTORY {
        int id PK
        int job_id FK
        string from_status
        string to_status
        datetime changed_at
    }

    INTERACTION {
        int id PK
        int job_id FK "nullable"
        int contact_id FK "nullable"
        string kind
        datetime occurred_at
        text notes
    }

    COMPANY ||--o{ JOB : has
    JOB ||--o{ JOB_DOCUMENT : has
    COMPANY ||--o{ CONTACT : has
    COMPANY ||--|{ COMPANY_LINK : has
    JOB ||--|{ JOB_LINK : has
    JOB ||--|{ JOB_STATUS_HISTORY : records
    CONTACT o|--o{ INTERACTION : has
    JOB o|--o{ INTERACTION : records
```

- **Jobs and interactions**
  - Every interaction has zero or one job and zero or one contact, and at least one of the two.
  - An interaction's job may be empty, for example for an old conversation about a job that is not tracked.
  - Deleting a job keeps its interactions and clears their job.
- **Links**
  - Each company and each job must have one or more links, stored in separate link tables.
- **Job and contact relationships**
  - Interactions are the only link between jobs and contacts; there is no separate job/contact table.
  - A job's contacts are the contacts it shares interactions with, and a contact's jobs are the jobs it shares interactions with.
  - The contact and job on an interaction may belong to different companies, so a recruiter at an agency can be linked to jobs at the companies they recruit for.
- **Status history**
  - Job status and status-change times are stored in `JOB_STATUS_HISTORY`.
  - `JOB` has no separate status, found-date, or applied-date fields.
- **Contacts and documents**
  - `CONTACT.last_contacted_at` is maintained from interaction history.
  - Document file bytes live in configured storage.
  - Document metadata and extracted text live in the database.

## Scope decisions

- **Application and deployment**
  - Initial release is single-user/private deployment. Do not build multi-tenant account management.
  - Add and edit job postings manually. Defer automated job-site discovery.
- **Jobs and application tracking**
  - Track the current application stage and preserve stage-change history.
  - Provide a drag-and-drop kanban jobs board with the stages Job Found, Applied, Acknowledged, Recruiter Screen, Interview, Offer Extended, and Rejected. Moving a card or changing status on the job detail page creates an audit-history entry.
  - Provide a detailed job view with company and position details, attached documents with PDF preview, associated contacts, and a chronological feed combining status changes and interactions.
  - Provide a confirmed delete action on the job detail page that removes the job and its related records and uploaded PDF files.
  - Do not store job location, description, or salary range; store job and company URLs as related links rather than columns on their parent records.
- **API integrations**
  - Provide an authenticated REST API for integrations, such as the job fetcher, to submit job postings as new jobs in the Job found stage, resolving an existing company or creating it when needed.
  - Authenticate with Django REST Framework token authentication using a dedicated non-staff service account limited to the job-ingestion endpoint. Send credentials in the `Authorization: Token <service-token>` header over HTTPS; store the token in deployment secrets and revoke or rotate it manually because tokens do not expire automatically.
  - Compare submitted job posting URLs with existing job posting URLs; an exact match is an existing job, while a different URL is accepted without additional duplicate checks.
  - Example JSON payload:

    ```json
    {
      "company": {
        "name": "Acme",
        "links": [
          {
            "label": "Website",
            "url": "https://acme.example"
          }
        ]
      },
      "job": {
        "title": "Backend Engineer",
        "links": [
          {
            "label": "Job posting",
            "url": "https://careers.acme.example/jobs/123"
          }
        ],
        "notes": ""
      }
    }
    ```
- **Companies, contacts, and interactions**
  - Model companies, jobs, contacts, and interactions so each job can have zero or more contacts through its interactions; allow contacts to be associated with multiple jobs at any company.
  - Provide a filterable contact directory by company, last-contact date, and role/title. Automatically maintain each contact's last-contacted date when an interaction is recorded.
  - Highlight contacts not contacted in more than 30, 60, and 180 days; include contacts never contacted.
  - Provide a global quick-interaction action on every page for logging email, LinkedIn message, phone call, acknowledgement, interview, or other activity. Any contact can be combined with any job, and the job may be left empty.
  - Require each interaction to refer to a contact, a job, or both, and do not track interaction direction. Include acknowledgement as an interaction kind.
  - Allow each interaction to be edited or deleted from the contact detail page and the job detail page.
- **Documents and search**
  - Store PDFs on persistent local storage through a replaceable storage interface.
  - Support job/application documents such as resumes and submitted application files.
  - Accept multiple PDF documents per job, including job descriptions, resumes, and cover letters. Extract text during upload for keyword search across documents.
- **Reports and analytics**
  - Report application counts grouped by current status for applications applied within a selected date range.
  - Provide analytics for application funnel conversion (Applied to Acknowledged to Recruiter Screen to Interview to Offer Extended), weekly interactions by type, and stale contacts.

## Todos

- **Foundation and data model**

   1. Establish the Django project, `uv`-managed development setup, and SQLite configuration.
   2. Extend the data model for interaction types, contact last-contacted dates, document text extraction, and analytics; add migrations and relationship validation.

- **Core workflows**

   <ol start="3">
   <li>Implement the job, company, and contact workflows, including a drag-and-drop status board, detailed job activity feed, filterable contact directory, and an authenticated REST API for integrations.</li>
   <li>Implement global quick interaction logging.</li>
   </ol>

- **Documents and reporting**

   <ol start="5">
   <li>Implement multi-file PDF upload, preview, download, deletion, text extraction, and keyword search using persistent storage.</li>
   <li>Add application funnel, weekly outreach, application status/date-range, and stale-contact reports.</li>
   </ol>

- **Verification and documentation**

   <ol start="7">
   <li>Add focused tests and setup/usage documentation; verify the app and core workflows.</li>
   </ol>

## Notes and considerations

- **Deployment and extensibility**
  - Keep application configuration externalized in environment variables so the same code runs in local development and on the Raspberry Pi; do not bind the design to a particular hosting provider.
- **Application stages**
  - Use a controlled, code-defined stage vocabulary of Job Found, Applied, Acknowledged, Recruiter Screen, Interview, Offer Extended, and Rejected.
  - Preserve historical transitions rather than only overwriting the current stage.
  - User-defined stages are outside the first-release scope.
- **Interactions**
  - Store interaction date, type (email, LinkedIn message, phone, acknowledgement, interview, or other), notes, optional job, and optional contact; at least one of job and contact is required.
  - The contact and job may belong to different companies.
- **Reporting**
  - Base the application report's date filter on the first status-history entry for Applied.
  - Group application report results by each job's latest status-history entry.
  - Define funnel stages consistently and make the conversion denominator explicit.
  - Report all weekly interaction counts grouped by type.
- **Contacts**
  - Calculate contact last-contacted dates from interaction records.
  - Keep the displayed/stored value synchronized when interactions are created, updated, or removed.
  - Use calendar-day thresholds of 30, 60, and 180 days, and include contacts with no interaction history.
- **Documents**
  - Store document metadata and extracted text in the relational database.
  - Store file bytes in the configured storage backend.
  - Extract searchable text from PDFs with pdfplumber.
  - Retain the uploaded PDF as the source of truth.

## Change: command-line deployment on a 32-bit Raspberry Pi

### Problem and approach

The app is hosted on a low-end Raspberry Pi running a 32-bit OS on a home
network. Docker Compose and PostgreSQL cost memory and SD-card writes that a
1 GB (or 512 MB) board cannot spare, and Docker adds little for a single-user
app on one machine. The database has already moved to SQLite.

Remove the Docker infrastructure and run everything from the command line:
`uv` installs Python 3.13 and the locked dependencies into the project's
`.venv`, Gunicorn serves the Django app, and systemd user units keep the web
server running and schedule the job fetcher. Data lives outside the checkout
in `~/.local/share/next-role/` (`db.sqlite3` and `media/`).

### Decisions

- **Target hardware**: ARMv7 boards (Raspberry Pi 2, 3, or Zero 2 W) running
  32-bit Raspberry Pi OS Lite. ARMv6 boards (Pi 1, Zero, Zero W) are out of
  scope: neither `uv`-managed Python builds nor most binary wheels exist for
  ARMv6.
- **Python and dependencies**: keep `uv` and the lockfiles; `uv` installs a
  managed Python 3.13 for ARMv7. Verified against `uv.lock`:
  - `psycopg-binary` has no ARMv7 wheel and no source distribution, so
    `uv sync` fails while `psycopg[binary]` is a dependency. Remove it.
  - Pillow (pulled in by pdfplumber) and cffi (pulled in by cryptography via
    pdfminer.six) have no ARMv7 wheels and build from source on the Pi. Document
    the build packages (`build-essential`, `libffi-dev`, `libjpeg-dev`,
    `zlib1g-dev`) and expect a slow first `uv sync`.
  - cryptography, pypdfium2, charset-normalizer, and ruff ship ARMv7 wheels;
    everything else is pure Python.
- **Database**: SQLite only. Remove the PostgreSQL settings branch (`DB_HOST`
  and related variables) along with the driver.
- **Web server**: Gunicorn with WhiteNoise for static files, 2 sync workers
  (1 on 512 MB boards) and `--max-requests` to cap memory growth after PDF text
  extraction. A systemd user service (with lingering enabled) starts it at boot
  and restarts it on failure.
- **HTTP on the home network**: production settings currently force HTTPS
  whenever `DJANGO_DEBUG` is false. Add a `DJANGO_HTTPS` setting (default
  `true`) that gates the SSL redirect, secure cookies, and HSTS so the Pi can
  serve plain HTTP on a trusted LAN. Do not expose it to the internet; use a VPN
  such as Tailscale or WireGuard for remote access.
- **Configuration**: keep environment variables, loaded from the project's
  git-ignored `.env` by systemd (`EnvironmentFile=`) and by `uv run --env-file`
  for management commands.
- **Job fetcher**: run it as a plain process from its own `uv` environment,
  scheduled by a systemd user timer (`Persistent=true`) that feeds the JSON
  configuration on standard input. It still talks to the tracker only through
  the job-import API.
- **Backups**: a nightly SQLite `.backup` plus a copy of `media/` to another
  machine.

### Todos

- [x] Delete `Dockerfile`, `.dockerignore`, `compose.yaml`, `job_fetcher/Dockerfile`,
      and `job_fetcher/.dockerignore`.
- [x] Remove `psycopg[binary]` from `pyproject.toml`, re-lock with `uv lock`, and
      remove the PostgreSQL branch from `config/settings.py`.
- [x] Add the `DJANGO_HTTPS` setting and tests for both values.
- [x] Replace `.env.example` with Pi production values (`DJANGO_DEBUG=false`,
      `DJANGO_HTTPS=false`, LAN host names and origins, and
      `JOB_IMPORT_API_URL=http://127.0.0.1:8000`); drop `WEB_PORT`.
- [x] Add `db.sqlite3-wal` and `db.sqlite3-shm` to `.gitignore` (WAL mode creates
      them next to the database).
- [ ] Verify on the Pi: `uv sync --no-dev --locked` completes, migrations and
      `collectstatic` run, the Gunicorn service survives a reboot, PDF upload and
      text extraction work, and the fetcher timer imports a posting.
- [x] Move the existing data from the Docker host (`data/db/db.sqlite3` and
      `data/media/`) to `~/.local/share/next-role/` on the Pi.

### Risks and open questions

- Building Pillow and cffi from source on a Pi 3 can take tens of minutes and
  needs free memory; zram swap helps. If it proves too slow, evaluate piwheels'
  prebuilt ARMv7 wheels, which would need `uv` index configuration and a lock
  that includes them.
- `cryptography`'s ARMv7 wheel requires glibc 2.31 or newer, which current
  Raspberry Pi OS releases provide.
- SD-card wear: prefer a high-endurance card or USB storage, keep logs in RAM
  (`journald` `Storage=volatile` or log2ram), and mount with `noatime`.

## Change: recruiters from agencies

### Problem and approach

Some recruiters run their own agency and recruit for jobs at other companies.
The agency is not hiring, and the recruiter does not work for the company with
the job. The original model required every contact on a job to belong to the
job's company, so such a recruiter could not be linked to the jobs they bring.
Some interactions are also about jobs that are no longer tracked, but every
interaction required a job.

### Decisions

- **Agencies are companies**: there is one company list. A recruiting agency is
  an ordinary company and its recruiters are ordinary contacts at it. No agency
  flag or agency field on jobs.
- **Every job keeps one company**: the employer. Job entry points (web forms,
  bookmarklet import, import API, job fetcher) are unchanged.
- **Interactions link jobs and contacts**: the `JOB_CONTACT` table is removed.
  An interaction can join any contact to any job, whatever their companies.
- **Optional job**: an interaction needs a contact, a job, or both. Deleting a
  job keeps its interactions and clears their job.
- **Migration**: each existing job/contact association with no interaction for
  the same pair became an "Other" interaction dated when the association was
  made, so no link was lost.

### Todos

- [x] Make `INTERACTION.job_id` nullable with `SET NULL` on delete, and migrate
      existing job/contact associations to interactions.
- [x] Remove `JOB_CONTACT`, the same-company validation, and the job form's
      contacts field.
- [x] Show a job's contacts and a contact's jobs from their interactions, with
      the contact's company when it differs from the job's.
- [x] Let the quick-interaction dialog pair any contact with any job or no job.
- [ ] Run the migrations on the Pi.

## Change: edit and delete interactions

### Problem and approach

Interactions can only be created. A wrong date, kind, note, contact, or job
cannot be corrected, and an entry logged by mistake cannot be removed. Add
edit and delete actions to each interaction in the contact page's interaction
history and in the job page's activity feed.

### Decisions

- **Where**: an Edit link and a Delete button on every interaction listed on
  the contact detail page and in the job detail activity feed. Status-history
  entries in the feed stay read-only.
- **Edit**: a separate page reusing `InteractionForm` and `form_page.html`, at
  `interactions/<pk>/edit/`. All fields are editable, including the contact
  and job; the contact-or-job rule still applies.
- **Delete**: POST-only at `interactions/<pk>/delete/`, behind a browser
  confirmation like job and link deletion. Deletion is permanent.
- **Return to the page you came from**: both actions take a `next` URL
  (checked with `url_has_allowed_host_and_scheme`) and redirect back to it,
  falling back to the contact page, then the job page, then the board. After
  an edit that moves the interaction to another contact or job, it simply
  disappears from the page you return to.
- **Last-contacted dates**: no new logic; `Interaction.save()` and the
  `post_delete` signal already refresh the old and new contacts' dates.

### Todos

- [x] Add `interaction_update` and `interaction_delete` views and URLs.
- [x] Add Edit and Delete controls to interactions on `contact_detail.html`
      and in the activity feed on `job_detail.html`, passing the current page
      as `next`.
- [x] Tests: editing and deleting from each page redirect back; changing the
      contact or date updates both contacts' `last_contacted_at`; deletion
      updates it; GET on delete is rejected; an off-site `next` is ignored;
      the contact-or-job rule is enforced on edit.
