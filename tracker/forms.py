from django import forms
from django.db import transaction
from django.db.models.functions import Lower

from .models import (
    Company,
    CompanyLink,
    Contact,
    DeletedJobPosting,
    Interaction,
    Job,
    JobDocument,
    JobLink,
    is_pdf,
    sanitize_extracted_text,
    validate_document_size,
    validate_pdf_upload,
)
from .posting_urls import normalize_posting_url


class StyledModelForm(forms.ModelForm):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            widget = field.widget
            if isinstance(widget, forms.CheckboxInput):
                widget.attrs.setdefault("class", "checkbox")
            elif isinstance(widget, forms.CheckboxSelectMultiple):
                continue
            else:
                widget.attrs.setdefault("class", "input")


class CompanyForm(StyledModelForm):
    company_url = forms.URLField(label="Company URL")

    class Meta:
        model = Company
        fields = ["name", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk and not self.is_bound:
            link = self.instance.links.filter(label="Website").first()
            link = link or self.instance.links.first()
            if link:
                self.initial["company_url"] = link.url

    def save(self, commit=True):
        company = super().save(commit=commit)
        if commit:
            with transaction.atomic():
                link = company.links.filter(label="Website").first()
                if link:
                    link.url = self.cleaned_data["company_url"]
                    link.save(update_fields=["url"])
                else:
                    CompanyLink.objects.create(
                        company=company,
                        label="Website",
                        url=self.cleaned_data["company_url"],
                    )
        return company


class CompanyLinkForm(StyledModelForm):
    class Meta:
        model = CompanyLink
        fields = ["label", "url"]


class ContactForm(StyledModelForm):
    class Meta:
        model = Contact
        fields = [
            "company",
            "first_name",
            "last_name",
            "title",
            "email",
            "phone",
            "linkedin_url",
            "notes",
        ]
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}


class ContactFilterForm(forms.Form):
    company = forms.ModelChoiceField(queryset=Company.objects.all(), required=False)
    role = forms.CharField(required=False)
    inactivity = forms.ChoiceField(
        required=False,
        choices=[
            ("", "Any last-contact date"),
            ("30", "Not contacted in 30+ days"),
            ("60", "Not contacted in 60+ days"),
            ("180", "Not contacted in 180+ days"),
            ("never", "Never contacted"),
        ],
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"


class JobForm(StyledModelForm):
    posting_url = forms.URLField(
        label="Job posting URL",
        required=False,
        help_text="Leave blank for jobs sent by LinkedIn message or email.",
    )
    status = forms.ChoiceField(choices=Job.Status.choices)

    class Meta:
        model = Job
        fields = [
            "company",
            "title",
            "is_priority",
            "notes",
        ]
        labels = {"is_priority": "Priority"}
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if self.instance.pk:
            self.initial["status"] = self.instance.status
            link = self.instance.links.filter(label="Job posting").first()
            link = link or self.instance.links.first()
            if link:
                self.initial["posting_url"] = link.url
        else:
            self.initial.setdefault("status", Job.Status.FOUND)

    def clean_posting_url(self):
        url = self.cleaned_data["posting_url"]
        if not url:
            return ""
        url = normalize_posting_url(url)
        other_jobs = Job.objects.filter(links__url=url)
        if self.instance.pk:
            other_jobs = other_jobs.exclude(pk=self.instance.pk)
        if other_jobs.exists():
            raise forms.ValidationError("Another job already has this posting URL.")
        if DeletedJobPosting.objects.filter(url=url).exists():
            raise forms.ValidationError("This posting belongs to a deleted job.")
        return url

    def save(self, commit=True):
        job = super().save(commit=commit)
        if not commit:
            return job
        posting_url = self.cleaned_data["posting_url"]
        with transaction.atomic():
            if self.cleaned_data["status"] != job.status:
                job.record_status(self.cleaned_data["status"])
            link = job.links.filter(label="Job posting").first()
            if link and not posting_url:
                link.delete()
            elif link:
                link.url = posting_url
                link.save(update_fields=["url"])
            elif posting_url:
                JobLink.objects.create(job=job, label="Job posting", url=posting_url)
        return job


class JobLinkForm(StyledModelForm):
    class Meta:
        model = JobLink
        fields = ["label", "url"]


class InteractionForm(StyledModelForm):
    contact = forms.ModelChoiceField(queryset=Contact.objects.none(), required=False)
    occurred_at = forms.DateTimeField(
        input_formats=["%Y-%m-%dT%H:%M"],
        widget=forms.DateTimeInput(
            attrs={"type": "datetime-local"}, format="%Y-%m-%dT%H:%M"
        ),
    )

    class Meta:
        model = Interaction
        fields = ["contact", "job", "kind", "occurred_at", "notes"]
        widgets = {"notes": forms.Textarea(attrs={"rows": 4})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["contact"].queryset = Contact.objects.select_related("company")
        self.fields["job"].queryset = Job.objects.select_related("company").order_by(
            Lower("company__name"), Lower("title")
        )
        self.fields["job"].required = False
        self.fields["job"].empty_label = "— No job —"


class PdfReadError(Exception):
    pass


def _read_pdf_text(upload):
    import pdfplumber
    from pdfminer.pdfdocument import PDFEncryptionError, PDFPasswordIncorrect
    from pdfminer.pdfparser import PDFSyntaxError

    upload.seek(0)
    try:
        with pdfplumber.open(upload) as pdf:
            text = "\n".join(page.extract_text() or "" for page in pdf.pages).strip()
            return sanitize_extracted_text(text)
    except (
        PDFEncryptionError,
        PDFPasswordIncorrect,
        PDFSyntaxError,
        ValueError,
        OSError,
    ) as exc:
        raise PdfReadError from exc
    finally:
        upload.seek(0)


def extract_pdf_text(upload):
    """Validate an uploaded PDF and return its extracted text."""
    validate_pdf_upload(upload)
    try:
        return _read_pdf_text(upload)
    except PdfReadError as exc:
        raise forms.ValidationError(
            f"{upload.name} could not be read as a PDF."
        ) from exc


def extract_document_text(upload):
    """Validate an uploaded document of any type and return its searchable text.

    Text is extracted from PDFs only. A PDF that can't be read (encrypted or
    damaged, say) is still accepted, just without text.
    """
    validate_document_size(upload)
    if not is_pdf(upload):
        return ""
    try:
        return _read_pdf_text(upload)
    except PdfReadError:
        return ""


class MultipleFileInput(forms.ClearableFileInput):
    allow_multiple_selected = True


class MultipleFileField(forms.FileField):
    widget = MultipleFileInput

    def clean(self, data, initial=None):
        clean_one = super().clean
        if isinstance(data, (list, tuple)):
            return [clean_one(item, initial) for item in data]
        if data:
            return [clean_one(data, initial)]
        if self.required:
            return [clean_one(None, initial)]
        return []


class JobDocumentUploadForm(forms.Form):
    kind = forms.ChoiceField(choices=JobDocument.Kind.choices)
    files = MultipleFileField(
        label="Files",
        help_text="Any file type, up to 10 MB each. Text in PDFs is searchable.",
        widget=MultipleFileInput(attrs={"multiple": True}),
    )

    def clean_files(self):
        return [
            (upload, extract_document_text(upload))
            for upload in self.cleaned_data["files"]
        ]

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"


class ApplicationReportForm(forms.Form):
    start_date = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )
    end_date = forms.DateField(
        required=False, widget=forms.DateInput(attrs={"type": "date"})
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        for field in self.fields.values():
            field.widget.attrs["class"] = "input"

    def clean(self):
        cleaned_data = super().clean()
        start_date = cleaned_data.get("start_date")
        end_date = cleaned_data.get("end_date")
        if start_date and end_date and end_date < start_date:
            raise forms.ValidationError("End date must be on or after start date.")
        return cleaned_data


class DocumentSearchForm(forms.Form):
    query = forms.CharField(required=False, label="Search document text")

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["query"].widget.attrs["class"] = "input"


class JobImportForm(forms.Form):
    """Create a job from a posting the user is viewing (bookmarklet import)."""

    title = forms.CharField(label="Job title", max_length=200)
    posting_url = forms.URLField(
        label="Job posting URL", max_length=200, assume_scheme="https"
    )
    company = forms.CharField(label="Company name", max_length=200)
    company_url = forms.URLField(
        label="Company website",
        max_length=200,
        required=False,
        assume_scheme="https",
        help_text="Required when the company is new to next-role.",
    )
    notes = forms.CharField(required=False, widget=forms.Textarea(attrs={"rows": 3}))
    description_pdf = forms.FileField(
        label="Job description PDF",
        required=False,
        help_text="Optional. Print the job page to PDF and attach it here.",
        widget=forms.ClearableFileInput(attrs={"accept": ".pdf,application/pdf"}),
    )

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.existing_company = None
        self.pdf_text = ""
        for field in self.fields.values():
            field.widget.attrs.setdefault("class", "input")
        self.fields["company"].widget.attrs["list"] = "company-options"
        self.fields["company"].widget.attrs["autocomplete"] = "off"

    def clean_posting_url(self):
        return normalize_posting_url(self.cleaned_data["posting_url"])

    def clean_company(self):
        name = " ".join(self.cleaned_data["company"].split())
        self.existing_company = Company.objects.filter(name__iexact=name).first()
        return self.existing_company.name if self.existing_company else name

    def clean_description_pdf(self):
        upload = self.cleaned_data.get("description_pdf")
        if upload:
            self.pdf_text = extract_pdf_text(upload)
        return upload

    def clean(self):
        cleaned_data = super().clean()
        company = cleaned_data.get("company")
        posting_url = cleaned_data.get("posting_url")
        # An already-tracked posting creates nothing, so it needs no new company.
        tracked = bool(posting_url) and (
            Job.objects.filter(links__url=posting_url).exists()
        )
        if (
            company
            and not tracked
            and not self.existing_company
            and not cleaned_data.get("company_url")
        ):
            self.add_error(
                "company_url",
                f"Add the company's website: {company} is a new company.",
            )
        return cleaned_data
