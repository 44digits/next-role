import re
from pathlib import PurePath
from uuid import uuid4

from django.core.exceptions import ValidationError
from django.db import models, transaction
from django.db.models.functions import Lower
from django.utils import timezone


class Company(models.Model):
    name = models.CharField(max_length=200, unique=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = [Lower("name")]

    def __str__(self):
        return self.name


class CompanyLink(models.Model):
    company = models.ForeignKey(Company, on_delete=models.CASCADE, related_name="links")
    label = models.CharField(max_length=120)
    url = models.URLField()

    class Meta:
        ordering = ["label"]

    def __str__(self):
        return f"{self.company}: {self.label}"


class Contact(models.Model):
    company = models.ForeignKey(
        Company, on_delete=models.CASCADE, related_name="contacts"
    )
    first_name = models.CharField(max_length=100)
    last_name = models.CharField(max_length=100)
    title = models.CharField(max_length=160, blank=True)
    email = models.EmailField(blank=True)
    phone = models.CharField(max_length=40, blank=True)
    linkedin_url = models.URLField(blank=True)
    notes = models.TextField(blank=True)
    last_contacted_at = models.DateTimeField(null=True, blank=True, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["last_name", "first_name"]

    def __str__(self):
        return self.full_name

    @property
    def full_name(self):
        return f"{self.first_name} {self.last_name}".strip()

    def linked_jobs(self):
        """Jobs this contact has an interaction on, most recently updated first."""
        return (
            Job.objects.filter(interactions__contact=self)
            .select_related("company")
            .distinct()
        )


class Job(models.Model):
    class Status(models.TextChoices):
        FOUND = "found", "Job found"
        APPLIED = "applied", "Applied"
        ACKNOWLEDGED = "acknowledged", "Acknowledged"
        RECRUITER_SCREEN = "recruiter_screen", "Recruiter screen"
        INTERVIEW = "interview", "Interview"
        OFFER = "offer", "Offer extended"
        DENIED = "denied", "Rejected"

    company = models.ForeignKey(Company, on_delete=models.PROTECT, related_name="jobs")
    title = models.CharField(max_length=200)
    is_priority = models.BooleanField(default=False)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-updated_at", "company__name", "title"]
        permissions = [
            ("import_job_postings", "Can import job postings via the API"),
        ]

    def __str__(self):
        return f"{self.title} at {self.company}"

    def linked_contacts(self):
        """Contacts with an interaction on this job, sorted by name.

        Uses prefetched interactions (with their contacts) when present.
        """
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get("interactions")
        if prefetched is None:
            return list(
                Contact.objects.filter(interactions__job=self)
                .select_related("company")
                .distinct()
            )
        contacts = {i.contact_id: i.contact for i in prefetched if i.contact_id}
        return sorted(
            contacts.values(), key=lambda c: (c.last_name, c.first_name, c.pk)
        )

    @property
    def status(self):
        prefetched = getattr(self, "_prefetched_objects_cache", {}).get(
            "status_history"
        )
        if prefetched is not None:
            return prefetched[0].to_status if prefetched else self.Status.FOUND
        return (
            self.status_history.values_list("to_status", flat=True).first()
            or self.Status.FOUND
        )

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        with transaction.atomic():
            super().save(*args, **kwargs)
            if is_new:
                JobStatusHistory.objects.create(
                    job=self,
                    from_status="",
                    to_status=self.Status.FOUND,
                )

    def record_status(self, status):
        if status not in self.Status.values:
            raise ValidationError({"to_status": "Choose a valid job status."})
        with transaction.atomic():
            previous_status = self.status
            if previous_status == status:
                return
            JobStatusHistory.objects.create(
                job=self,
                from_status=previous_status,
                to_status=status,
            )
            getattr(self, "_prefetched_objects_cache", {}).pop("status_history", None)
            self.save(update_fields=["updated_at"])


class JobStatusHistory(models.Model):
    job = models.ForeignKey(
        Job, on_delete=models.CASCADE, related_name="status_history"
    )
    from_status = models.CharField(
        max_length=32, choices=Job.Status.choices, blank=True
    )
    to_status = models.CharField(max_length=32, choices=Job.Status.choices)
    changed_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-changed_at", "-pk"]
        verbose_name_plural = "job status histories"

    def __str__(self):
        return f"{self.job}: {self.get_to_status_display()}"


class JobLink(models.Model):
    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="links")
    label = models.CharField(max_length=120)
    url = models.URLField()

    class Meta:
        ordering = ["label"]

    def __str__(self):
        return f"{self.job}: {self.label}"


class DeletedJobPosting(models.Model):
    url = models.URLField(unique=True)
    original_job_id = models.PositiveBigIntegerField()
    deleted_at = models.DateTimeField(default=timezone.now)

    class Meta:
        ordering = ["-deleted_at", "url"]

    def __str__(self):
        return self.url


class Interaction(models.Model):
    class Kind(models.TextChoices):
        EMAIL = "email", "Email"
        LINKEDIN = "linkedin", "LinkedIn message"
        PHONE = "phone", "Phone call"
        ACKNOWLEDGEMENT = "acknowledgement", "Acknowledgement"
        INTERVIEW = "interview", "Interview"
        OTHER = "other", "Other"

    contact = models.ForeignKey(
        Contact,
        on_delete=models.SET_NULL,
        related_name="interactions",
        null=True,
        blank=True,
    )
    job = models.ForeignKey(
        Job,
        on_delete=models.SET_NULL,
        related_name="interactions",
        null=True,
        blank=True,
    )
    kind = models.CharField(max_length=16, choices=Kind.choices)
    occurred_at = models.DateTimeField(default=timezone.now)
    notes = models.TextField(blank=True)

    class Meta:
        ordering = ["-occurred_at", "-pk"]

    def clean(self):
        if not self.job_id and not self.contact_id:
            raise ValidationError("Choose a contact, a job, or both.")

    def save(self, *args, **kwargs):
        with transaction.atomic():
            previous_contact_id = None
            if self.pk:
                previous_contact_id = (
                    type(self)
                    .objects.filter(pk=self.pk)
                    .values_list("contact_id", flat=True)
                    .first()
                )
            super().save(*args, **kwargs)
            self._refresh_contact_dates(previous_contact_id, self.contact_id)

    @staticmethod
    def _refresh_contact_dates(*contact_ids):
        for contact_id in set(filter(None, contact_ids)):
            last_contacted_at = Interaction.objects.filter(
                contact_id=contact_id
            ).aggregate(latest=models.Max("occurred_at"))["latest"]
            Contact.objects.filter(pk=contact_id).update(
                last_contacted_at=last_contacted_at
            )

    def __str__(self):
        if self.contact_id:
            return f"{self.get_kind_display()} with {self.contact}"
        if self.job_id:
            return f"{self.get_kind_display()} for {self.job}"
        return self.get_kind_display()


MAX_DOCUMENT_SIZE = 10 * 1024 * 1024


def validate_document_size(upload):
    if upload.size > MAX_DOCUMENT_SIZE:
        raise ValidationError(f"{upload.name} is larger than 10 MB.")


def is_pdf(upload):
    header = upload.read(5)
    upload.seek(0)
    return header == b"%PDF-"


def validate_pdf_upload(upload):
    validate_document_size(upload)
    if not upload.name.lower().endswith(".pdf"):
        raise ValidationError("Only PDF files are allowed.")
    if not is_pdf(upload):
        raise ValidationError("The uploaded file does not appear to be a PDF.")


def sanitize_extracted_text(text):
    return (text or "").replace("\x00", "")


def job_document_upload_path(instance, filename):
    # Store under a random name, keeping a tidy copy of the original extension.
    suffix = PurePath(filename).suffix.lower()
    if not re.fullmatch(r"\.[a-z0-9]{1,10}", suffix):
        suffix = ""
    return f"job-documents/{instance.job_id}/{uuid4().hex}{suffix}"


class JobDocument(models.Model):
    class Kind(models.TextChoices):
        JOB_DESCRIPTION = "job_description", "Job description"
        RESUME = "resume", "Resume"
        APPLICATION = "application", "Job application"
        COVER_LETTER = "cover_letter", "Cover letter"
        OTHER = "other", "Other"

    job = models.ForeignKey(Job, on_delete=models.CASCADE, related_name="documents")
    kind = models.CharField(max_length=20, choices=Kind.choices)
    original_name = models.CharField(max_length=255)
    extracted_text = models.TextField(blank=True)
    file = models.FileField(
        upload_to=job_document_upload_path,
        validators=[validate_document_size],
    )
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at"]

    def save(self, *args, **kwargs):
        self.extracted_text = sanitize_extracted_text(self.extracted_text)
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.get_kind_display()} for {self.job}"
