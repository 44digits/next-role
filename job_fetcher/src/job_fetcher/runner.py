import logging
from datetime import datetime
from uuid import uuid4

from .adapters import AdapterRegistry, PaginationError, SiteScrapeError, is_retryable
from .api_client import APIClientError
from .config import CompanyConfig, FetcherConfig, SiteConfig
from .filtering import match_posting
from .logging_utils import log_event
from .models import (
    CompanyStats,
    JobPosting,
    PostingPage,
    RunSummary,
    SiteError,
)


class JobFetcher:
    def __init__(
        self,
        config: FetcherConfig,
        adapters: AdapterRegistry,
        api_client,
        logger: logging.Logger,
        *,
        run_id: str | None = None,
    ) -> None:
        self.config = config
        self.adapters = adapters
        self.api_client = api_client
        self.logger = logger
        self.run_id = run_id or str(uuid4())

    def run(self) -> RunSummary:
        summary = RunSummary(
            companies=len(self.config.companies),
            started_at=datetime.now().astimezone(),
        )
        log_event(
            self.logger,
            logging.INFO,
            "run_started",
            run_id=self.run_id,
            companies=summary.companies,
        )

        for company in self.config.companies:
            stats = CompanyStats(name=company.name)
            summary.company_stats.append(stats)
            for site in company.sites:
                summary.sites += 1
                try:
                    self._process_site(company, site, summary, stats)
                except SiteScrapeError as error:
                    summary.failures += 1
                    retryable = is_retryable(error)
                    if retryable:
                        summary.retry_sites.append((company, site))
                    stats.site_errors.append(
                        SiteError(
                            site_url=site.url,
                            adapter=site.adapter,
                            error=str(error),
                            retryable=retryable,
                        )
                    )
                    log_event(
                        self.logger,
                        logging.ERROR,
                        "site_failed",
                        run_id=self.run_id,
                        company=company.name,
                        adapter=site.adapter,
                        site_url=site.url,
                        phase=error.phase,
                        error_type=type(error).__name__,
                        retryable=retryable,
                        error=str(error),
                    )

        summary.finished_at = datetime.now().astimezone()
        log_event(
            self.logger,
            logging.INFO if summary.exit_code == 0 else logging.ERROR,
            "run_finished",
            run_id=self.run_id,
            exit_code=summary.exit_code,
            **summary.as_dict(),
        )
        return summary

    def _process_site(
        self,
        company: CompanyConfig,
        site: SiteConfig,
        summary: RunSummary,
        stats: CompanyStats,
    ) -> None:
        adapter = self.adapters.resolve(site.adapter)
        cursor = None
        seen_cursors: set[str] = set()
        # max_pages caps the pages fetched for each search: adapters that run
        # one search per term report where the next search starts
        # (next_search_cursor), and the count restarts there.
        search_pages = 0
        page_number = 0

        while True:
            page_number += 1
            search_pages += 1
            try:
                page = adapter.fetch_page(site, cursor)
            except SiteScrapeError:
                raise
            except Exception as error:
                # An adapter bug or an unexpected transport error (such as
                # http.client.IncompleteRead, which is not an OSError) must
                # fail only this site, not the whole run.
                raise SiteScrapeError(
                    f"Adapter {site.adapter!r} raised {type(error).__name__}: {error}",
                    phase="fetch",
                ) from error
            if not isinstance(page, PostingPage):
                raise SiteScrapeError(
                    f"Adapter {site.adapter!r} returned an invalid page."
                )
            summary.pages += 1
            log_event(
                self.logger,
                logging.INFO,
                "page_fetched",
                run_id=self.run_id,
                company=company.name,
                adapter=site.adapter,
                site_url=site.url,
                page=page_number,
                phase="fetch",
                postings=len(page.postings),
            )
            for posting in page.postings:
                self._process_posting(company, site, posting, summary, stats)

            next_cursor = page.next_cursor
            next_search = page.next_search_cursor
            for value, name in ((next_cursor, "next"), (next_search, "next search")):
                if value is not None and (not isinstance(value, str) or not value):
                    raise PaginationError(
                        f"Adapter {site.adapter!r} returned an invalid {name} cursor."
                    )
            if next_cursor is not None and next_cursor == next_search:
                search_pages = 0  # the adapter moved on to its next search
            elif next_cursor is not None and search_pages >= site.max_pages:
                # max_pages is a cap, not an error: stop this search after its
                # last allowed page, keep what was found, and go on to the
                # next search if there is one.
                log_event(
                    self.logger,
                    logging.INFO,
                    "page_limit_reached",
                    run_id=self.run_id,
                    company=company.name,
                    adapter=site.adapter,
                    site_url=site.url,
                    max_pages=site.max_pages,
                    phase="fetch",
                )
                next_cursor = next_search
                search_pages = 0
            if next_cursor is None:
                return
            if next_cursor in seen_cursors:
                raise PaginationError(
                    f"Adapter {site.adapter!r} repeated a pagination cursor."
                )
            seen_cursors.add(next_cursor)
            cursor = next_cursor

    def _process_posting(
        self,
        company: CompanyConfig,
        site: SiteConfig,
        posting: JobPosting,
        summary: RunSummary,
        stats: CompanyStats,
    ) -> None:
        summary.postings_seen += 1
        result = match_posting(company, posting)
        context = {
            "run_id": self.run_id,
            "company": company.name,
            "adapter": site.adapter,
            "site_url": site.url,
            "posting_url": posting.url,
        }
        if result.location_unknown:
            summary.location_unknown += 1
            log_event(
                self.logger,
                logging.WARNING,
                "posting_location_unknown",
                phase="filtering",
                **context,
            )
        if not result.accepted:
            if result.reason == "keywords":
                summary.skipped_keywords += 1
            elif result.reason == "location":
                summary.skipped_location += 1
            log_event(
                self.logger,
                logging.INFO,
                "posting_skipped",
                phase="filtering",
                reason=result.reason,
                **context,
            )
            return

        stats.found += 1
        try:
            import_result = self.api_client.submit(company, posting)
        except APIClientError as error:
            summary.failures += 1
            log_event(
                self.logger,
                logging.ERROR,
                "posting_import_failed",
                phase="job_import",
                error_type=type(error).__name__,
                error=str(error),
                **context,
            )
            return

        if import_result.created:
            summary.imported += 1
            stats.new += 1
            event = "posting_imported"
        else:
            summary.duplicates += 1
            event = "posting_duplicate"
        log_event(
            self.logger,
            logging.INFO,
            event,
            phase="job_import",
            job_id=import_result.job_id,
            **context,
        )
