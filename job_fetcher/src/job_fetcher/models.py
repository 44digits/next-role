from dataclasses import dataclass, field, replace
from datetime import datetime

from .config import CompanyConfig, FetcherConfig, SiteConfig


@dataclass(frozen=True)
class JobPosting:
    title: str
    url: str
    description: str = ""
    location: str | None = None
    # Hiring organization when the site lists several employers; overrides the
    # configured company name on import.
    company: str | None = None


@dataclass(frozen=True)
class PostingPage:
    postings: tuple[JobPosting, ...]
    next_cursor: str | None = None
    # For adapters that run one search per term: the cursor that starts the
    # next search, if there is one. The runner counts max_pages per search and
    # jumps here when a search reaches the limit.
    next_search_cursor: str | None = None


@dataclass(frozen=True)
class ImportResult:
    job_id: int
    created: bool
    status: str


@dataclass(frozen=True)
class SiteError:
    site_url: str
    adapter: str
    error: str
    # Whether a later run could succeed (a rate limit, server or network error).
    retryable: bool = False


@dataclass
class CompanyStats:
    name: str
    # Postings that passed the company's filters and were submitted for import.
    found: int = 0
    new: int = 0
    site_errors: list[SiteError] = field(default_factory=list)


@dataclass
class RunSummary:
    companies: int = 0
    sites: int = 0
    pages: int = 0
    postings_seen: int = 0
    imported: int = 0
    duplicates: int = 0
    skipped_keywords: int = 0
    skipped_location: int = 0
    location_unknown: int = 0
    failures: int = 0
    company_stats: list[CompanyStats] = field(default_factory=list)
    # Sites that failed with a retryable error, in run order.
    retry_sites: list[tuple[CompanyConfig, SiteConfig]] = field(default_factory=list)
    started_at: datetime | None = None
    finished_at: datetime | None = None

    @property
    def exit_code(self) -> int:
        return 1 if self.failures else 0

    def retry_config(self) -> FetcherConfig:
        """The config for a later run: each company with only its failed sites."""
        sites: dict[int, list[SiteConfig]] = {}
        companies: dict[int, CompanyConfig] = {}
        for company, site in self.retry_sites:
            companies.setdefault(id(company), company)
            sites.setdefault(id(company), []).append(site)
        return FetcherConfig(
            companies=tuple(
                replace(company, sites=tuple(sites[key]))
                for key, company in companies.items()
            )
        )

    def as_dict(self) -> dict[str, int]:
        return {
            "companies": self.companies,
            "sites": self.sites,
            "pages": self.pages,
            "postings_seen": self.postings_seen,
            "imported": self.imported,
            "duplicates": self.duplicates,
            "skipped_keywords": self.skipped_keywords,
            "skipped_location": self.skipped_location,
            "location_unknown": self.location_unknown,
            "failures": self.failures,
        }
