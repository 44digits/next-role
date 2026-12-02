"""Create jobs from imported postings.

Shared by the token-authenticated JSON API and the session-authenticated
import page, so both apply the same duplicate and tombstone rules.
"""

from dataclasses import dataclass

from django.db import transaction

from .models import Company, CompanyLink, DeletedJobPosting, Job, JobLink

POSTING_LABEL = "Job posting"


@dataclass(frozen=True)
class ImportResult:
    """The outcome of importing a posting URL.

    created:  a new job was created (``job`` is set)
    existing: a job already has this posting URL (``job`` is set)
    deleted:  a deleted job's tombstone blocks the URL (``deleted_job_id`` is set)
    """

    outcome: str
    job: Job | None = None
    deleted_job_id: int | None = None

    @property
    def created(self):
        return self.outcome == "created"


def find_posting(posting_url):
    """Return an existing or deleted result for the URL, or None if it is new."""
    job = Job.objects.select_related("company").filter(links__url=posting_url).first()
    if job:
        return ImportResult("existing", job=job)
    deleted = DeletedJobPosting.objects.filter(url=posting_url).first()
    if deleted:
        return ImportResult("deleted", deleted_job_id=deleted.original_job_id)
    return None


def import_job(*, company_name, company_links, title, job_links, notes=""):
    """Create a job in the Job found stage unless its posting URL is known.

    ``company_links`` and ``job_links`` are lists of ``{"label", "url"}``
    dicts; ``job_links`` must contain exactly one ``Job posting`` link. The
    company is matched by exact name and created if missing. Company links
    are added if the company does not already have them.
    """
    posting_urls = [link["url"] for link in job_links if link["label"] == POSTING_LABEL]
    if len(posting_urls) != 1:
        raise ValueError(f"Expected exactly one {POSTING_LABEL!r} link")

    with transaction.atomic():
        known = find_posting(posting_urls[0])
        if known:
            return known

        company, _ = Company.objects.get_or_create(name=company_name)
        for link in company_links:
            CompanyLink.objects.get_or_create(
                company=company,
                label=link["label"],
                url=link["url"],
            )

        job = Job.objects.create(company=company, title=title, notes=notes)
        JobLink.objects.bulk_create(
            [
                JobLink(job=job, label=link["label"], url=link["url"])
                for link in job_links
            ]
        )
    return ImportResult("created", job=job)
