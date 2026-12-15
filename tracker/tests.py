import json
import os
import runpy
import tempfile
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest import mock
from urllib.parse import quote, unquote

from django.contrib.auth.models import Permission, User
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import Client, SimpleTestCase, TestCase, override_settings
from django.urls import reverse
from django.utils import timezone
from rest_framework.authtoken.models import Token

from .models import (
    Company,
    CompanyLink,
    Contact,
    DeletedJobPosting,
    Interaction,
    Job,
    JobDocument,
    JobLink,
    JobStatusHistory,
)
from .posting_urls import normalize_posting_url


class JobStatusHistoryTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Example Inc.")
        self.job = Job.objects.create(
            company=self.company,
            title="Engineer",
        )

    def test_status_list_has_acknowledged_recruiter_screen_and_one_interview(self):
        self.assertEqual(
            Job.Status.values,
            [
                "found",
                "applied",
                "acknowledged",
                "recruiter_screen",
                "interview",
                "offer",
                "denied",
            ],
        )

    def test_initial_status_and_each_change_are_recorded(self):
        self.job.record_status(Job.Status.APPLIED)
        self.job.record_status(Job.Status.ACKNOWLEDGED)
        self.job.record_status(Job.Status.RECRUITER_SCREEN)
        self.job.record_status(Job.Status.INTERVIEW)

        history = list(self.job.status_history.order_by("pk"))
        self.assertEqual(
            [(entry.from_status, entry.to_status) for entry in history],
            [
                ("", Job.Status.FOUND),
                (Job.Status.FOUND, Job.Status.APPLIED),
                (Job.Status.APPLIED, Job.Status.ACKNOWLEDGED),
                (Job.Status.ACKNOWLEDGED, Job.Status.RECRUITER_SCREEN),
                (Job.Status.RECRUITER_SCREEN, Job.Status.INTERVIEW),
            ],
        )

    def test_saving_other_job_fields_does_not_change_status_history(self):
        self.job.title = "Updated engineer"
        self.job.save(update_fields=["title"])
        self.assertEqual(self.job.status_history.count(), 1)
        self.assertEqual(Job.objects.get(pk=self.job.pk).status, Job.Status.FOUND)

    def test_creating_job_records_initial_found_status(self):
        job = Job.objects.create(
            company=self.company,
            title="Another engineer",
        )

        self.assertEqual(job.status, Job.Status.FOUND)
        self.assertEqual(job.status_history.count(), 1)

    def test_interaction_can_join_agency_contact_to_another_companys_job(self):
        agency = Company.objects.create(name="Acme Talent")
        recruiter = Contact.objects.create(
            company=agency, first_name="Pat", last_name="Person"
        )
        interaction = Interaction(
            job=self.job, contact=recruiter, kind=Interaction.Kind.PHONE
        )

        interaction.full_clean()
        interaction.save()

        self.assertEqual(self.job.linked_contacts(), [recruiter])
        self.assertQuerySetEqual(recruiter.linked_jobs(), [self.job])

    def test_interaction_needs_a_contact_or_a_job(self):
        interaction = Interaction(kind=Interaction.Kind.OTHER)

        with self.assertRaisesMessage(ValidationError, "contact, a job, or both"):
            interaction.full_clean()

    def test_linked_contacts_lists_each_contact_once(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Pat", last_name="Person"
        )
        Interaction.objects.create(
            job=self.job, contact=contact, kind=Interaction.Kind.EMAIL
        )
        Interaction.objects.create(
            job=self.job, contact=contact, kind=Interaction.Kind.PHONE
        )
        Interaction.objects.create(job=self.job, kind=Interaction.Kind.OTHER)

        self.assertEqual(self.job.linked_contacts(), [contact])
        self.assertQuerySetEqual(contact.linked_jobs(), [self.job])

    def test_interaction_keeps_last_contacted_date_in_sync(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        earlier = Interaction.objects.create(
            contact=contact,
            job=self.job,
            kind=Interaction.Kind.EMAIL,
            occurred_at=timezone.now() - timedelta(days=4),
        )
        later = Interaction.objects.create(
            contact=contact,
            job=self.job,
            kind=Interaction.Kind.LINKEDIN,
            occurred_at=timezone.now() - timedelta(days=1),
        )
        self.assertEqual(
            contact.__class__.objects.get(pk=contact.pk).last_contacted_at,
            later.occurred_at,
        )

        Interaction.objects.filter(pk=later.pk).delete()
        contact.refresh_from_db()
        self.assertEqual(contact.last_contacted_at, earlier.occurred_at)


class TrackerViewTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Example Inc.")
        self.user = User.objects.create_user(
            username="tracker", password="secure-test-password"
        )
        self.job = Job.objects.create(
            company=self.company,
            title="Engineer",
        )
        JobLink.objects.create(
            job=self.job,
            label="Job posting",
            url="https://example.com/jobs/1",
        )
        self.client.force_login(self.user)

    def create_job(self, title, url):
        job = Job.objects.create(company=self.company, title=title)
        JobLink.objects.create(job=job, label="Job posting", url=url)
        return job

    def create_applied_job(self, title, url, applied_at=None, final_status=None):
        job = self.create_job(title, url)
        job.record_status(Job.Status.APPLIED)
        if applied_at:
            JobStatusHistory.objects.filter(
                job=job, to_status=Job.Status.APPLIED
            ).update(changed_at=applied_at)
        if final_status:
            job.record_status(final_status)
        return job

    def test_board_groups_jobs_and_status_change_adds_history(self):
        response = self.client.get(reverse("board"))
        self.assertContains(response, "Engineer")
        self.assertContains(response, "Job found")
        self.assertContains(response, "data-status-form hidden")
        self.assertNotContains(response, f'id="status-{self.job.pk}"')
        self.assertNotContains(response, ">Update</button>")
        self.assertNotContains(response, "Overdue tasks")
        self.assertNotContains(response, "Schedule a follow-up task")

        response = self.client.post(
            reverse("job_change_status", args=[self.job.pk]),
            {"status": Job.Status.APPLIED},
        )
        self.assertRedirects(response, reverse("board"))
        self.job.refresh_from_db()
        self.assertEqual(self.job.status, Job.Status.APPLIED)
        self.assertEqual(self.job.status_history.count(), 2)

    def test_board_card_shows_most_recent_activity_date(self):
        JobStatusHistory.objects.filter(job=self.job).update(
            changed_at=timezone.make_aware(datetime(2026, 3, 1, 12))
        )
        response = self.client.get(reverse("board"))
        self.assertContains(response, "<time datetime=")
        self.assertContains(response, "2026 Mar 01")

        Interaction.objects.create(
            job=self.job,
            kind=Interaction.Kind.EMAIL,
            occurred_at=timezone.make_aware(datetime(2026, 4, 15, 12)),
        )
        response = self.client.get(reverse("board"))
        self.assertContains(response, "2026 Apr 15")
        self.assertNotContains(response, "2026 Mar 01")

    def test_board_orders_cards_by_most_recent_activity(self):
        def at(month, day):
            return timezone.make_aware(datetime(2026, month, day, 12))

        older = self.create_job("Older status", "https://example.com/jobs/2")
        newer = self.create_job("Newer status", "https://example.com/jobs/3")
        JobStatusHistory.objects.filter(job=self.job).update(changed_at=at(1, 1))
        JobStatusHistory.objects.filter(job=older).update(changed_at=at(2, 1))
        JobStatusHistory.objects.filter(job=newer).update(changed_at=at(3, 1))
        # A recent interaction moves the oldest job to the top.
        Interaction.objects.create(
            job=self.job, kind=Interaction.Kind.EMAIL, occurred_at=at(4, 1)
        )
        # Saving the job row bumps updated_at but is not visible activity.
        older.notes = "Edited"
        older.save()

        response = self.client.get(reverse("board"))
        found_column = next(
            column
            for column in response.context["columns"]
            if column["key"] == Job.Status.FOUND
        )
        self.assertEqual(
            [job.title for job in found_column["jobs"]],
            ["Engineer", "Newer status", "Older status"],
        )

    def test_job_detail_has_log_interaction_button_for_job(self):
        response = self.client.get(reverse("job_detail", args=[self.job.pk]))

        self.assertContains(
            response,
            f'data-open-interaction data-job-id="{self.job.pk}">Log interaction<',
        )

    def test_form_pages_cancel_back_to_the_page_they_came_from(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        job_url = reverse("job_detail", args=[self.job.pk])
        company_url = reverse("company_detail", args=[self.company.pk])
        contact_url = reverse("contact_detail", args=[contact.pk])
        cases = {
            reverse("job_update", args=[self.job.pk]): job_url,
            reverse("job_link_create", args=[self.job.pk]): job_url,
            reverse("job_document_upload", args=[self.job.pk]): job_url,
            reverse("company_update", args=[self.company.pk]): company_url,
            reverse("company_link_create", args=[self.company.pk]): company_url,
            reverse("contact_update", args=[contact.pk]): contact_url,
            reverse("interaction_create", args=[contact.pk]): contact_url,
            reverse("company_create"): reverse("company_list"),
            reverse("contact_create"): reverse("contact_list"),
        }

        for form_url, cancel_url in cases.items():
            with self.subTest(form_url=form_url):
                response = self.client.get(form_url)
                self.assertContains(
                    response, f'<a class="button" href="{cancel_url}">Cancel</a>'
                )

    def test_interaction_and_status_times_use_the_browser_time_zone(self):
        self.client.cookies["tz"] = "America/New_York"
        self.job.record_status(Job.Status.APPLIED)
        JobStatusHistory.objects.filter(job=self.job).update(
            changed_at=datetime(2026, 12, 9, 14, 0, tzinfo=UTC)
        )

        response = self.client.post(
            reverse("quick_interaction"),
            {
                "job": self.job.pk,
                "kind": Interaction.Kind.EMAIL,
                "occurred_at": "2026-12-09T09:30",
                "next": reverse("job_detail", args=[self.job.pk]),
            },
        )
        self.assertRedirects(response, reverse("job_detail", args=[self.job.pk]))
        self.assertEqual(
            Interaction.objects.get().occurred_at,
            datetime(2026, 12, 9, 14, 30, tzinfo=UTC),
        )

        page = self.client.get(reverse("job_detail", args=[self.job.pk]))
        self.assertContains(page, "<time>2026-12-09 09:00</time>", html=True)
        self.assertContains(page, "<time>2026-12-09 09:30</time>", html=True)

    def test_unknown_time_zone_cookie_falls_back_to_the_setting(self):
        self.client.cookies["tz"] = "Not/AZone"
        Interaction.objects.create(
            job=self.job,
            kind=Interaction.Kind.EMAIL,
            occurred_at=datetime(2026, 12, 9, 14, 30, tzinfo=UTC),
        )

        with override_settings(TIME_ZONE="UTC"):
            page = self.client.get(reverse("job_detail", args=[self.job.pk]))

        self.assertContains(page, "<time>2026-12-09 14:30</time>", html=True)

    def test_job_detail_can_delete_job_and_attached_data(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        interaction = Interaction.objects.create(
            job=self.job,
            contact=contact,
            kind=Interaction.Kind.EMAIL,
        )

        contact.refresh_from_db()
        last_contacted_at = contact.last_contacted_at
        deleted_job_id = self.job.pk
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                upload = SimpleUploadedFile(
                    "resume.pdf",
                    _make_pdf("sample document"),
                    content_type="application/pdf",
                )
                self.client.post(
                    reverse("job_document_upload", args=[self.job.pk]),
                    {"kind": JobDocument.Kind.RESUME, "files": [upload]},
                )
                document = JobDocument.objects.get()
                file_name = document.file.name
                self.assertTrue(document.file.storage.exists(file_name))

                response = self.client.get(reverse("job_detail", args=[self.job.pk]))
                self.assertContains(response, "Delete job")

                response = self.client.get(reverse("job_delete", args=[self.job.pk]))
                self.assertEqual(response.status_code, 405)

                response = self.client.post(reverse("job_delete", args=[self.job.pk]))

                self.assertRedirects(response, reverse("board"))
                self.assertFalse(Job.objects.filter(pk=self.job.pk).exists())
                self.assertTrue(
                    DeletedJobPosting.objects.filter(
                        url="https://example.com/jobs/1",
                        original_job_id=deleted_job_id,
                    ).exists()
                )
                self.assertFalse(
                    JobStatusHistory.objects.filter(job_id=self.job.pk).exists()
                )
                interaction.refresh_from_db()
                self.assertIsNone(interaction.job)
                self.assertEqual(interaction.contact, contact)
                self.assertFalse(JobDocument.objects.filter(pk=document.pk).exists())
                self.assertFalse(document.file.storage.exists(file_name))
                contact.refresh_from_db()
                self.assertEqual(contact.last_contacted_at, last_contacted_at)

    def test_job_form_creates_job_with_posting_link(self):
        response = self.client.post(
            reverse("job_create"),
            {
                "company": self.company.pk,
                "title": "Product engineer",
                "posting_url": "https://example.com/jobs/product-engineer",
                "status": Job.Status.FOUND,
            },
        )

        created_job = Job.objects.get(title="Product engineer")
        self.assertRedirects(response, reverse("job_detail", args=[created_job.pk]))
        self.assertTrue(
            created_job.links.filter(
                label="Job posting",
                url="https://example.com/jobs/product-engineer",
            ).exists()
        )

    def test_job_form_creates_job_without_posting_url(self):
        response = self.client.post(
            reverse("job_create"),
            {
                "company": self.company.pk,
                "title": "Referred role",
                "posting_url": "",
                "status": Job.Status.FOUND,
            },
        )

        created_job = Job.objects.get(title="Referred role")
        self.assertRedirects(response, reverse("job_detail", args=[created_job.pk]))
        self.assertFalse(created_job.links.exists())
        response = self.client.get(reverse("job_detail", args=[created_job.pk]))
        self.assertNotContains(response, "Open posting")

    def test_job_form_clearing_posting_url_removes_link(self):
        response = self.client.post(
            reverse("job_update", args=[self.job.pk]),
            {
                "company": self.company.pk,
                "title": "Engineer",
                "posting_url": "",
                "status": Job.Status.FOUND,
            },
        )

        self.assertRedirects(response, reverse("job_detail", args=[self.job.pk]))
        self.assertFalse(self.job.links.filter(label="Job posting").exists())

    def test_removing_a_jobs_only_link_leaves_it_without_links(self):
        link = self.job.links.get()

        response = self.client.post(
            reverse("job_link_delete", args=[self.job.pk, link.pk])
        )

        self.assertRedirects(response, reverse("job_detail", args=[self.job.pk]))
        self.assertFalse(self.job.links.exists())
        self.assertTrue(Job.objects.filter(pk=self.job.pk).exists())

    def test_job_form_keeps_its_own_posting_url(self):
        response = self.client.post(
            reverse("job_update", args=[self.job.pk]),
            {
                "company": self.company.pk,
                "title": "Senior engineer",
                "posting_url": "https://example.com/jobs/1",
                "status": Job.Status.FOUND,
            },
        )

        self.assertRedirects(response, reverse("job_detail", args=[self.job.pk]))
        self.assertEqual(
            list(self.job.links.values_list("url", flat=True)),
            ["https://example.com/jobs/1"],
        )

    def test_job_form_rejects_another_jobs_or_deleted_posting_url(self):
        DeletedJobPosting.objects.create(
            url="https://example.com/jobs/gone", original_job_id=999
        )
        for url, message in [
            ("https://example.com/jobs/1", "Another job already has this posting URL."),
            ("https://example.com/jobs/gone", "This posting belongs to a deleted job."),
        ]:
            with self.subTest(url=url):
                response = self.client.post(
                    reverse("job_create"),
                    {
                        "company": self.company.pk,
                        "title": "Duplicate",
                        "posting_url": url,
                        "status": Job.Status.FOUND,
                    },
                )
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, message)
        self.assertFalse(Job.objects.filter(title="Duplicate").exists())

    def test_priority_toggle_flips_flag_without_touching_updated_at(self):
        updated_at = self.job.updated_at

        response = self.client.post(
            reverse("job_toggle_priority", args=[self.job.pk]),
            {"next": reverse("job_detail", args=[self.job.pk])},
        )
        self.assertRedirects(response, reverse("job_detail", args=[self.job.pk]))
        self.job.refresh_from_db()
        self.assertTrue(self.job.is_priority)
        self.assertEqual(self.job.updated_at, updated_at)

        response = self.client.post(reverse("job_toggle_priority", args=[self.job.pk]))
        self.assertRedirects(response, reverse("board"))
        self.job.refresh_from_db()
        self.assertFalse(self.job.is_priority)

        response = self.client.get(reverse("job_toggle_priority", args=[self.job.pk]))
        self.assertEqual(response.status_code, 405)

    def test_board_puts_priority_jobs_first(self):
        def at(month, day):
            return timezone.make_aware(datetime(2026, month, day, 12))

        starred = self.create_job("Starred old", "https://example.com/jobs/2")
        starred.is_priority = True
        starred.save()
        JobStatusHistory.objects.filter(job=starred).update(changed_at=at(1, 1))
        JobStatusHistory.objects.filter(job=self.job).update(changed_at=at(3, 1))

        response = self.client.get(reverse("board"))
        found_column = next(
            column
            for column in response.context["columns"]
            if column["key"] == Job.Status.FOUND
        )
        self.assertEqual(
            [job.title for job in found_column["jobs"]], ["Starred old", "Engineer"]
        )
        self.assertContains(response, 'class="job-card priority"')
        self.assertContains(response, 'aria-pressed="true"')

    def test_company_form_creates_required_company_link(self):
        response = self.client.post(
            reverse("company_create"),
            {
                "name": "New Company",
                "company_url": "https://example.com/company",
                "notes": "",
            },
        )

        company = Company.objects.get(name="New Company")
        self.assertRedirects(response, reverse("company_detail", args=[company.pk]))
        self.assertEqual(company.links.count(), 1)
        self.assertEqual(company.links.get().url, "https://example.com/company")

    def test_company_list_sorts_names_case_insensitively(self):
        for name in ["beta labs", "Alpha Co", "acme talent", "Zeta Inc."]:
            Company.objects.create(name=name)

        response = self.client.get(reverse("company_list"))

        self.assertEqual(
            [company.name for company in response.context["companies"]],
            ["acme talent", "Alpha Co", "beta labs", "Example Inc.", "Zeta Inc."],
        )

    def test_company_delete_removes_company_links_and_contacts(self):
        company = Company.objects.create(name="Gone Co")
        CompanyLink.objects.create(
            company=company, label="Website", url="https://gone.example.com"
        )
        contact = Contact.objects.create(
            company=company, first_name="Casey", last_name="Recruiter"
        )
        interaction = Interaction.objects.create(
            contact=contact, kind=Interaction.Kind.OTHER
        )

        response = self.client.get(reverse("company_detail", args=[company.pk]))
        self.assertContains(response, "Delete company")

        response = self.client.get(reverse("company_delete", args=[company.pk]))
        self.assertEqual(response.status_code, 405)

        response = self.client.post(reverse("company_delete", args=[company.pk]))

        self.assertRedirects(response, reverse("company_list"))
        self.assertFalse(Company.objects.filter(pk=company.pk).exists())
        self.assertFalse(CompanyLink.objects.filter(company_id=company.pk).exists())
        self.assertFalse(Contact.objects.filter(pk=contact.pk).exists())
        interaction.refresh_from_db()
        self.assertIsNone(interaction.contact)

    def test_company_delete_refuses_company_with_jobs(self):
        response = self.client.post(
            reverse("company_delete", args=[self.company.pk]), follow=True
        )

        self.assertRedirects(
            response, reverse("company_detail", args=[self.company.pk])
        )
        self.assertContains(response, "Delete or move this company")
        self.assertTrue(Company.objects.filter(pk=self.company.pk).exists())

    def test_company_detail_shows_notes_panel(self):
        self.company.notes = "Met the team\nat a meetup"
        self.company.save()

        response = self.client.get(reverse("company_detail", args=[self.company.pk]))

        self.assertContains(response, "<h2>Notes</h2>", html=True)
        self.assertContains(response, "Met the team<br>at a meetup")

    def test_company_must_retain_at_least_one_link(self):
        link = CompanyLink.objects.create(
            company=self.company,
            label="Website",
            url="https://example.com/company",
        )

        response = self.client.post(
            reverse("company_link_delete", args=[self.company.pk, link.pk])
        )

        self.assertRedirects(
            response, reverse("company_detail", args=[self.company.pk])
        )
        self.assertTrue(CompanyLink.objects.filter(pk=link.pk).exists())

    def test_contact_interaction_form_records_history(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )

        response = self.client.post(
            reverse("interaction_create", args=[contact.pk]),
            {
                "job": self.job.pk,
                "kind": Interaction.Kind.EMAIL,
                "occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
                "notes": "Sent a follow-up email.",
            },
        )

        self.assertRedirects(response, reverse("contact_detail", args=[contact.pk]))
        self.assertEqual(contact.interactions.count(), 1)
        self.assertContains(
            self.client.get(reverse("contact_detail", args=[contact.pk])),
            "Sent a follow-up email.",
        )
        contact.refresh_from_db()
        self.assertIsNotNone(contact.last_contacted_at)

    def test_global_interaction_records_interaction(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Taylor", last_name="Recruiter"
        )

        response = self.client.post(
            reverse("quick_interaction"),
            {
                "contact": contact.pk,
                "job": self.job.pk,
                "kind": Interaction.Kind.EMAIL,
                "occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
                "notes": "Follow-up sent.",
            },
        )

        self.assertRedirects(response, reverse("board"))
        interaction = Interaction.objects.get()
        self.assertEqual(interaction.contact, contact)
        self.assertEqual(interaction.job, self.job)

    def test_interaction_can_be_logged_without_a_contact(self):
        response = self.client.post(
            reverse("quick_interaction"),
            {
                "contact": "",
                "job": self.job.pk,
                "kind": Interaction.Kind.ACKNOWLEDGEMENT,
                "occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
                "notes": "Application receipt acknowledged.",
            },
        )

        self.assertRedirects(response, reverse("board"))
        interaction = Interaction.objects.get()
        self.assertIsNone(interaction.contact)
        self.assertEqual(interaction.job, self.job)

    def test_agency_recruiter_interaction_shows_on_job_and_contact(self):
        agency = Company.objects.create(name="Acme Talent")
        recruiter = Contact.objects.create(
            company=agency, first_name="Pat", last_name="Agent"
        )

        response = self.client.post(
            reverse("quick_interaction"),
            {
                "contact": recruiter.pk,
                "job": self.job.pk,
                "kind": Interaction.Kind.PHONE,
                "occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
                "notes": "Recruiter call about the role.",
            },
        )

        self.assertRedirects(response, reverse("board"))
        job_page = self.client.get(reverse("job_detail", args=[self.job.pk]))
        self.assertContains(job_page, "Pat Agent")
        self.assertContains(job_page, "Acme Talent")
        board = self.client.get(reverse("board"))
        self.assertContains(board, self.job.title)
        self.assertNotContains(board, reverse("contact_detail", args=[recruiter.pk]))
        contact_page = self.client.get(reverse("contact_detail", args=[recruiter.pk]))
        self.assertContains(contact_page, self.job.title)

    def test_interaction_can_be_logged_without_a_job(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Old", last_name="Contact"
        )

        response = self.client.post(
            reverse("quick_interaction"),
            {
                "contact": contact.pk,
                "job": "",
                "kind": Interaction.Kind.EMAIL,
                "occurred_at": "2024-03-01T09:30",
                "notes": "Old email about a role no longer tracked.",
            },
        )

        self.assertRedirects(response, reverse("board"))
        interaction = Interaction.objects.get()
        self.assertIsNone(interaction.job)
        self.assertContains(
            self.client.get(reverse("contact_detail", args=[contact.pk])),
            "Old email about a role no longer tracked.",
        )

    def test_interaction_without_contact_or_job_is_rejected(self):
        response = self.client.post(
            reverse("quick_interaction"),
            {
                "contact": "",
                "job": "",
                "kind": Interaction.Kind.OTHER,
                "occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
            },
        )

        self.assertRedirects(response, reverse("board"))
        self.assertFalse(Interaction.objects.exists())

    def create_interaction(self, contact=None, days_ago=1, **kwargs):
        return Interaction.objects.create(
            contact=contact,
            job=kwargs.pop("job", self.job),
            kind=kwargs.pop("kind", Interaction.Kind.EMAIL),
            occurred_at=timezone.now() - timedelta(days=days_ago),
            **kwargs,
        )

    def test_contact_and_job_pages_offer_interaction_edit_and_delete(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        interaction = self.create_interaction(contact)
        contact_url = reverse("contact_detail", args=[contact.pk])
        job_url = reverse("job_detail", args=[self.job.pk])

        for page_url in (contact_url, job_url):
            with self.subTest(page=page_url):
                response = self.client.get(page_url)
                self.assertContains(
                    response,
                    reverse("interaction_update", args=[interaction.pk])
                    + "?next="
                    + quote(page_url),
                )
                self.assertContains(
                    response, reverse("interaction_delete", args=[interaction.pk])
                )

    def test_editing_interaction_returns_to_page_and_moves_contact_date(self):
        old_contact = Contact.objects.create(
            company=self.company, first_name="Old", last_name="Contact"
        )
        new_contact = Contact.objects.create(
            company=self.company, first_name="New", last_name="Contact"
        )
        interaction = self.create_interaction(old_contact)
        job_url = reverse("job_detail", args=[self.job.pk])
        edit_url = reverse("interaction_update", args=[interaction.pk])

        form_page = self.client.get(edit_url, {"next": job_url})
        self.assertContains(form_page, f'name="next" value="{job_url}"')
        self.assertContains(form_page, f'href="{job_url}">Cancel</a>')

        response = self.client.post(
            edit_url,
            {
                "contact": new_contact.pk,
                "job": "",
                "kind": Interaction.Kind.PHONE,
                "occurred_at": "2024-03-01T09:30",
                "notes": "Corrected note.",
                "next": job_url,
            },
        )

        self.assertRedirects(response, job_url)
        interaction.refresh_from_db()
        self.assertEqual(interaction.contact, new_contact)
        self.assertIsNone(interaction.job)
        self.assertEqual(interaction.kind, Interaction.Kind.PHONE)
        self.assertEqual(interaction.notes, "Corrected note.")
        old_contact.refresh_from_db()
        new_contact.refresh_from_db()
        self.assertIsNone(old_contact.last_contacted_at)
        self.assertEqual(new_contact.last_contacted_at, interaction.occurred_at)

    def test_editing_interaction_date_updates_last_contacted(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        interaction = self.create_interaction(contact)
        contact_url = reverse("contact_detail", args=[contact.pk])

        response = self.client.post(
            reverse("interaction_update", args=[interaction.pk]),
            {
                "contact": contact.pk,
                "job": self.job.pk,
                "kind": Interaction.Kind.EMAIL,
                "occurred_at": "2024-03-01T09:30",
                "next": contact_url,
            },
        )

        self.assertRedirects(response, contact_url)
        contact.refresh_from_db()
        self.assertEqual(
            timezone.localtime(contact.last_contacted_at).strftime("%Y-%m-%dT%H:%M"),
            "2024-03-01T09:30",
        )

    def test_editing_interaction_still_needs_contact_or_job(self):
        interaction = self.create_interaction()

        response = self.client.post(
            reverse("interaction_update", args=[interaction.pk]),
            {
                "contact": "",
                "job": "",
                "kind": Interaction.Kind.OTHER,
                "occurred_at": timezone.localtime().strftime("%Y-%m-%dT%H:%M"),
            },
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "contact, a job, or both")
        interaction.refresh_from_db()
        self.assertEqual(interaction.job, self.job)

    def test_deleting_interaction_returns_to_page_and_updates_contact_date(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        earlier = self.create_interaction(contact, days_ago=5)
        later = self.create_interaction(contact, days_ago=1)

        job_url = reverse("job_detail", args=[self.job.pk])
        contact_url = reverse("contact_detail", args=[contact.pk])

        response = self.client.post(
            reverse("interaction_delete", args=[later.pk]), {"next": job_url}
        )
        self.assertRedirects(response, job_url)
        self.assertFalse(Interaction.objects.filter(pk=later.pk).exists())
        contact.refresh_from_db()
        self.assertEqual(contact.last_contacted_at, earlier.occurred_at)

        response = self.client.post(
            reverse("interaction_delete", args=[earlier.pk]), {"next": contact_url}
        )
        self.assertRedirects(response, contact_url)
        self.assertFalse(Interaction.objects.exists())
        contact.refresh_from_db()
        self.assertIsNone(contact.last_contacted_at)

    def test_deleting_interaction_requires_post(self):
        interaction = self.create_interaction()

        response = self.client.get(reverse("interaction_delete", args=[interaction.pk]))

        self.assertEqual(response.status_code, 405)
        self.assertTrue(Interaction.objects.filter(pk=interaction.pk).exists())

    def test_interaction_actions_ignore_off_site_next(self):
        contact = Contact.objects.create(
            company=self.company, first_name="Casey", last_name="Recruiter"
        )
        interaction = self.create_interaction(contact)

        response = self.client.post(
            reverse("interaction_delete", args=[interaction.pk]),
            {"next": "https://evil.example/"},
        )

        self.assertRedirects(response, reverse("contact_detail", args=[contact.pk]))

    def test_contact_directory_filters_by_role_and_inactivity(self):
        stale = Contact.objects.create(
            company=self.company,
            first_name="Stale",
            last_name="Recruiter",
            title="Recruiter",
        )
        recent = Contact.objects.create(
            company=self.company,
            first_name="Recent",
            last_name="Recruiter",
            title="Recruiter",
        )
        Contact.objects.create(
            company=self.company,
            first_name="Other",
            last_name="Role",
            title="Engineer",
        )
        Interaction.objects.create(
            contact=stale,
            job=self.job,
            kind=Interaction.Kind.EMAIL,
            occurred_at=timezone.now() - timedelta(days=45),
        )
        Interaction.objects.create(
            contact=recent,
            job=self.job,
            kind=Interaction.Kind.EMAIL,
            occurred_at=timezone.now() - timedelta(days=5),
        )

        response = self.client.get(
            reverse("contact_list"), {"role": "recruit", "inactivity": "30"}
        )

        self.assertEqual(list(response.context["contacts"]), [stale])

    def test_invalid_report_range_does_not_show_unfiltered_totals(self):
        self.create_applied_job("Applied job", "https://example.com/jobs/2")

        response = self.client.get(
            reverse("reports"),
            {"start_date": "2026-03-01", "end_date": "2026-02-01"},
        )

        self.assertEqual(response.context["total_applications"], 0)
        self.assertTrue(response.context["form"].errors)

    def test_reports_filter_by_applied_date_and_find_stale_contacts(self):
        today = timezone.localdate()
        self.create_applied_job(
            "Included",
            "https://example.com/jobs/2",
            final_status=Job.Status.DENIED,
        )
        self.create_applied_job(
            "Outside range",
            "https://example.com/jobs/3",
            applied_at=timezone.now() - timedelta(days=100),
        )
        stale = Contact.objects.create(
            company=self.company, first_name="Stale", last_name="Contact"
        )
        never = Contact.objects.create(
            company=self.company, first_name="Never", last_name="Contact"
        )
        recent = Contact.objects.create(
            company=self.company, first_name="Recent", last_name="Contact"
        )

        Interaction.objects.create(
            contact=stale,
            job=self.job,
            kind=Interaction.Kind.EMAIL,
            occurred_at=timezone.now() - timedelta(days=200),
        )
        Interaction.objects.create(
            contact=recent,
            job=self.job,
            kind=Interaction.Kind.PHONE,
            occurred_at=timezone.now() - timedelta(days=10),
        )

        response = self.client.get(
            reverse("reports"),
            {
                "start_date": today.isoformat(),
                "end_date": today.isoformat(),
            },
        )

        self.assertEqual(response.context["total_applications"], 1)
        self.assertEqual(
            {
                item["label"]: item["count"]
                for item in response.context["status_counts"]
            }["Rejected"],
            1,
        )
        stale_ids = {
            contact.pk for contact in response.context["stale_buckets"][-1]["contacts"]
        }
        self.assertEqual(stale_ids, {stale.pk, never.pk})

    def test_reports_calculate_funnel_and_weekly_interactions(self):
        today = timezone.localdate()
        applied = self.create_applied_job("Applied", "https://example.com/jobs/applied")
        interviewed = self.create_applied_job(
            "Interviewed", "https://example.com/jobs/interviewed"
        )
        interviewed.record_status(Job.Status.ACKNOWLEDGED)
        interviewed.record_status(Job.Status.RECRUITER_SCREEN)
        interviewed.record_status(Job.Status.INTERVIEW)
        offered = self.create_applied_job("Offer", "https://example.com/jobs/offer")
        offered.record_status(Job.Status.ACKNOWLEDGED)
        offered.record_status(Job.Status.RECRUITER_SCREEN)
        offered.record_status(Job.Status.INTERVIEW)
        offered.record_status(Job.Status.OFFER)
        contact = Contact.objects.create(
            company=self.company, first_name="Jordan", last_name="Recruiter"
        )
        Interaction.objects.create(
            contact=contact,
            job=applied,
            kind=Interaction.Kind.EMAIL,
        )
        Interaction.objects.create(
            contact=contact,
            job=applied,
            kind=Interaction.Kind.PHONE,
        )
        Interaction.objects.create(
            contact=contact,
            job=applied,
            kind=Interaction.Kind.EMAIL,
        )

        response = self.client.get(
            reverse("reports"),
            {
                "start_date": today.isoformat(),
                "end_date": today.isoformat(),
            },
        )

        self.assertEqual(
            [(item["count"], item["percent"]) for item in response.context["funnel"]],
            [(3, 100), (2, 67), (2, 100), (2, 100), (1, 50)],
        )
        self.assertEqual(len(response.context["weekly_interactions"]), 1)
        self.assertEqual(response.context["weekly_interactions"][0]["total"], 3)

    def test_document_upload_and_download(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                upload = SimpleUploadedFile(
                    "resume.pdf",
                    _make_pdf("sample document"),
                    content_type="application/pdf",
                )
                response = self.client.post(
                    reverse("job_document_upload", args=[self.job.pk]),
                    {"kind": JobDocument.Kind.RESUME, "files": [upload]},
                )
                document = JobDocument.objects.get()
                self.assertRedirects(
                    response, reverse("job_detail", args=[self.job.pk])
                )

                response = self.client.get(
                    reverse(
                        "job_document_download",
                        args=[self.job.pk, document.pk],
                    )
                )

                self.assertEqual(response["Content-Type"], "application/pdf")
                self.assertEqual(
                    b"".join(response.streaming_content),
                    _make_pdf("sample document"),
                )
                self.assertIn("sample document", document.extracted_text)

    def test_document_extracted_text_removes_null_bytes(self):
        document = JobDocument.objects.create(
            job=self.job,
            kind=JobDocument.Kind.RESUME,
            original_name="resume.pdf",
            extracted_text="before\x00after",
            file="resume.pdf",
        )

        document.refresh_from_db()
        self.assertEqual(document.extracted_text, "beforeafter")
        self.assertNotIn("\x00", document.extracted_text)

    def test_multiple_documents_are_searchable_and_previewable(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                response = self.client.post(
                    reverse("job_document_upload", args=[self.job.pk]),
                    {
                        "kind": JobDocument.Kind.JOB_DESCRIPTION,
                        "files": [
                            SimpleUploadedFile(
                                "description.pdf",
                                _make_pdf("Distributed systems"),
                                content_type="application/pdf",
                            ),
                            SimpleUploadedFile(
                                "requirements.pdf",
                                _make_pdf("PostgreSQL and Python"),
                                content_type="application/pdf",
                            ),
                        ],
                    },
                )
                self.assertRedirects(
                    response, reverse("job_detail", args=[self.job.pk])
                )
                self.assertEqual(JobDocument.objects.count(), 2)

                response = self.client.get(
                    reverse("document_search"), {"query": "PostgreSQL"}
                )
                self.assertContains(response, "requirements.pdf")
                document = JobDocument.objects.get(original_name="description.pdf")
                preview = self.client.get(
                    reverse(
                        "job_document_preview",
                        args=[self.job.pk, document.pk],
                    )
                )
                self.assertEqual(preview["Content-Type"], "application/pdf")
                self.assertIn("inline", preview["Content-Disposition"])

    def test_unreadable_pdf_is_kept_without_text(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                upload = SimpleUploadedFile(
                    "not-a-pdf.pdf", b"not a pdf", content_type="application/pdf"
                )
                response = self.client.post(
                    reverse("job_document_upload", args=[self.job.pk]),
                    {"kind": JobDocument.Kind.OTHER, "files": [upload]},
                )

                self.assertRedirects(
                    response, reverse("job_detail", args=[self.job.pk])
                )
                self.assertEqual(JobDocument.objects.get().extracted_text, "")

    def test_any_file_type_can_be_uploaded_and_downloaded(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                upload = SimpleUploadedFile(
                    "Offer Letter.ZIP",
                    b"PK\x03\x04 archive",
                    content_type="application/octet-stream",
                )
                response = self.client.post(
                    reverse("job_document_upload", args=[self.job.pk]),
                    {"kind": JobDocument.Kind.OTHER, "files": [upload]},
                )
                self.assertRedirects(
                    response, reverse("job_detail", args=[self.job.pk])
                )
                document = JobDocument.objects.get()
                self.assertEqual(document.original_name, "Offer Letter.ZIP")
                self.assertTrue(document.file.name.endswith(".zip"))
                self.assertEqual(document.extracted_text, "")

                response = self.client.get(
                    reverse("job_document_download", args=[self.job.pk, document.pk])
                )
                self.assertEqual(response["Content-Type"], "application/zip")
                self.assertIn("attachment", response["Content-Disposition"])
                self.assertEqual(
                    b"".join(response.streaming_content), b"PK\x03\x04 archive"
                )

    def test_preview_downloads_types_the_browser_should_not_render(self):
        with tempfile.TemporaryDirectory() as media_root:
            with override_settings(MEDIA_ROOT=media_root):
                self.client.post(
                    reverse("job_document_upload", args=[self.job.pk]),
                    {
                        "kind": JobDocument.Kind.OTHER,
                        "files": [
                            SimpleUploadedFile("page.html", b"<script>1</script>"),
                            SimpleUploadedFile("notes.txt", b"plain notes"),
                        ],
                    },
                )
                html = JobDocument.objects.get(original_name="page.html")
                text = JobDocument.objects.get(original_name="notes.txt")

                html_preview = self.client.get(
                    reverse("job_document_preview", args=[self.job.pk, html.pk])
                )
                text_preview = self.client.get(
                    reverse("job_document_preview", args=[self.job.pk, text.pk])
                )

                self.assertIn("attachment", html_preview["Content-Disposition"])
                self.assertIn("inline", text_preview["Content-Disposition"])
                self.assertTrue(text_preview["Content-Type"].startswith("text/plain"))

    def test_document_larger_than_10_mb_is_rejected(self):
        upload = SimpleUploadedFile("big.zip", b"0" * (10 * 1024 * 1024 + 1))
        response = self.client.post(
            reverse("job_document_upload", args=[self.job.pk]),
            {"kind": JobDocument.Kind.OTHER, "files": [upload]},
        )

        self.assertEqual(response.status_code, 200)
        self.assertFalse(JobDocument.objects.exists())

    def test_tracker_pages_require_login(self):
        self.client.logout()

        response = self.client.get(reverse("board"))

        self.assertRedirects(response, f"{reverse('login')}?next={reverse('board')}")


class JobImportAPITests(TestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="job-scraper")
        permission = Permission.objects.get(
            content_type__app_label="tracker",
            codename="import_job_postings",
        )
        self.user.user_permissions.add(permission)
        self.token = Token.objects.create(user=self.user)
        self.url = reverse("job_import")

    def payload(self, *, company_name="Acme", posting_url=None):
        return {
            "company": {
                "name": company_name,
                "links": [
                    {"label": "Website", "url": "https://acme.example"},
                ],
            },
            "job": {
                "title": "Backend Engineer",
                "links": [
                    {
                        "label": "Job posting",
                        "url": posting_url or "https://careers.acme.example/jobs/123",
                    },
                ],
                "notes": "",
            },
        }

    def post_import(self, payload, *, token=None):
        headers = {}
        if token is not None:
            headers["HTTP_AUTHORIZATION"] = f"Token {token.key}"
        return self.client.post(
            self.url,
            data=json.dumps(payload),
            content_type="application/json",
            **headers,
        )

    def test_job_import_requires_token_authentication(self):
        response = self.post_import(self.payload())

        self.assertEqual(response.status_code, 401)

    def test_job_import_requires_import_permission(self):
        user = User.objects.create_user(username="other-service")
        token = Token.objects.create(user=user)

        response = self.post_import(self.payload(), token=token)

        self.assertEqual(response.status_code, 403)

    def test_import_creates_company_job_link_and_found_status(self):
        response = self.post_import(self.payload(), token=self.token)

        self.assertEqual(response.status_code, 201)
        data = response.json()
        job = Job.objects.get(pk=data["id"])
        self.assertTrue(data["created"])
        self.assertEqual(job.company.name, "Acme")
        self.assertEqual(job.links.get().url, "https://careers.acme.example/jobs/123")
        self.assertEqual(job.status, Job.Status.FOUND)
        self.assertEqual(
            job.status_history.get().to_status,
            Job.Status.FOUND,
        )
        self.assertEqual(job.company.links.get().url, "https://acme.example")

    def test_import_reuses_company_with_matching_name(self):
        company = Company.objects.create(name="Acme")
        CompanyLink.objects.create(
            company=company,
            label="Website",
            url="https://acme.example",
        )

        response = self.post_import(self.payload(), token=self.token)

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Company.objects.filter(name="Acme").count(), 1)
        self.assertEqual(Job.objects.get().company_id, company.pk)

    def test_exact_posting_url_returns_existing_job_before_company_creation(self):
        company = Company.objects.create(name="Existing Co.")
        job = Job.objects.create(company=company, title="Existing role")
        JobLink.objects.create(
            job=job,
            label="Job posting",
            url="https://careers.acme.example/jobs/123",
        )

        response = self.post_import(
            self.payload(company_name="Unrelated Co."),
            token=self.token,
        )

        self.assertEqual(response.status_code, 200)
        self.assertEqual(
            response.json(),
            {
                "id": job.pk,
                "company": "Existing Co.",
                "title": "Existing role",
                "status": Job.Status.FOUND,
                "created": False,
            },
        )
        self.assertEqual(Company.objects.count(), 1)
        self.assertEqual(Job.objects.count(), 1)

    def test_deleted_posting_url_is_suppressed_on_reimport(self):
        company = Company.objects.create(name="Acme")
        job = Job.objects.create(company=company, title="Backend Engineer")
        posting_url = "https://careers.acme.example/jobs/123"
        JobLink.objects.create(job=job, label="Job posting", url=posting_url)
        deleted_job_id = job.pk
        self.client.force_login(self.user)

        delete_response = self.client.post(reverse("job_delete", args=[job.pk]))
        import_response = self.post_import(self.payload(), token=self.token)

        self.assertEqual(delete_response.status_code, 302)
        self.assertFalse(Job.objects.filter(pk=deleted_job_id).exists())
        self.assertEqual(import_response.status_code, 200)
        self.assertEqual(
            import_response.json(),
            {
                "id": deleted_job_id,
                "company": "Acme",
                "title": "Backend Engineer",
                "status": "deleted",
                "created": False,
            },
        )
        self.assertEqual(Job.objects.count(), 0)
        self.assertEqual(Company.objects.count(), 1)

    def test_bulk_job_delete_records_posting_url(self):
        company = Company.objects.create(name="Acme")
        job = Job.objects.create(company=company, title="Backend Engineer")
        posting_url = "https://careers.acme.example/jobs/123"
        JobLink.objects.create(job=job, label="Job posting", url=posting_url)

        Job.objects.filter(pk=job.pk).delete()

        self.assertTrue(
            DeletedJobPosting.objects.filter(
                url=posting_url,
                original_job_id=job.pk,
            ).exists()
        )

    def test_different_posting_url_is_imported_without_fuzzy_matching(self):
        company = Company.objects.create(name="Acme")
        existing_job = Job.objects.create(
            company=company,
            title="Backend Engineer",
        )
        JobLink.objects.create(
            job=existing_job,
            label="Job posting",
            url="https://careers.acme.example/jobs/old",
        )

        response = self.post_import(
            self.payload(posting_url="https://careers.acme.example/jobs/new"),
            token=self.token,
        )

        self.assertEqual(response.status_code, 201)
        self.assertEqual(Job.objects.count(), 2)

    def test_import_requires_exactly_one_job_posting_link(self):
        payload = self.payload()
        payload["job"]["links"] = [
            {"label": "Careers", "url": "https://careers.acme.example"}
        ]

        response = self.post_import(payload, token=self.token)

        self.assertEqual(response.status_code, 400)
        self.assertEqual(Company.objects.count(), 0)
        self.assertEqual(Job.objects.count(), 0)


def _make_pdf(text):
    content = f"BT /F1 12 Tf 30 100 Td ({text}) Tj ET".encode()
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        (
            b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 144] "
            b"/Resources << /Font << /F1 4 0 R >> >> /Contents 5 0 R >>"
        ),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Length "
        + str(len(content)).encode()
        + b" >>\nstream\n"
        + content
        + b"\nendstream",
    ]
    pdf = bytearray(b"%PDF-1.4\n")
    offsets = [0]
    for index, obj in enumerate(objects, start=1):
        offsets.append(len(pdf))
        pdf.extend(f"{index} 0 obj\n".encode() + obj + b"\nendobj\n")
    xref_offset = len(pdf)
    pdf.extend(f"xref\n0 {len(offsets)}\n".encode())
    pdf.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        (
            f"trailer\n<< /Size {len(offsets)} /Root 1 0 R >>\n"
            f"startxref\n{xref_offset}\n%%EOF\n"
        ).encode()
    )
    return bytes(pdf)


class PostingUrlNormalizerTests(SimpleTestCase):
    def test_removes_tracking_parameters_and_plain_fragments(self):
        cases = {
            "https://jobs.example/123?utm_source=x&id=7&UTM_Medium=y#apply": (
                "https://jobs.example/123?id=7"
            ),
            "https://boards.example/acme/jobs/1?gh_src=abc": (
                "https://boards.example/acme/jobs/1"
            ),
            "https://linkedin.example/jobs/42/?trk=p&refId=a%3D&trackingId=b": (
                "https://linkedin.example/jobs/42/"
            ),
            "  https://jobs.example/1?a=1&gclid=z&b=two%20words  ": (
                "https://jobs.example/1?a=1&b=two%20words"
            ),
        }
        for url, expected in cases.items():
            with self.subTest(url=url):
                self.assertEqual(normalize_posting_url(url), expected)

    def test_keeps_hash_routes_and_other_parameters_unchanged(self):
        for url in (
            "https://jobs.example/#/jobs/42",
            "https://jobs.example/#!/jobs/42",
            "https://jobs.example/search?q=gis+analyst&page=2",
            "https://jobs.example/job?source=careers-page",
        ):
            with self.subTest(url=url):
                self.assertEqual(normalize_posting_url(url), url)

    def test_leaves_non_http_values_alone(self):
        self.assertEqual(
            normalize_posting_url("mailto:jobs@example.com"), "mailto:jobs@example.com"
        )


class JobImportPageTests(TestCase):
    def setUp(self):
        media_root = tempfile.TemporaryDirectory()
        self.addCleanup(media_root.cleanup)
        media_settings = override_settings(MEDIA_ROOT=media_root.name)
        media_settings.enable()
        self.addCleanup(media_settings.disable)
        self.user = User.objects.create_user(username="tracker")
        self.client.force_login(self.user)
        self.url = reverse("job_import_page")
        self.acme = Company.objects.create(name="Acme")
        CompanyLink.objects.create(
            company=self.acme, label="Website", url="https://acme.example"
        )
        self.existing = Job.objects.create(company=self.acme, title="GIS Analyst")
        JobLink.objects.create(
            job=self.existing, label="Job posting", url="https://jobs.example/1"
        )

    def post_import(self, **overrides):
        data = {
            "title": "Geospatial Engineer",
            "posting_url": "https://jobs.example/2?utm_source=x&id=9#apply",
            "company": "Contoso",
            "company_url": "https://contoso.example",
            "notes": "Found via bookmarklet",
        }
        data.update(overrides)
        return self.client.post(
            self.url, {k: v for k, v in data.items() if v is not None}
        )

    def test_requires_login_and_returns_to_prefilled_page(self):
        self.client.logout()
        target = f"{self.url}?title=GIS&url=https%3A%2F%2Fjobs.example%2F3"

        response = self.client.get(target)

        self.assertRedirects(
            response,
            f"{reverse('login')}?next={reverse('job_import_page')}"
            "%3Ftitle%3DGIS%26url%3Dhttps%253A%252F%252Fjobs.example%252F3",
            fetch_redirect_response=False,
        )

    def test_prefills_fields_from_query_string(self):
        response = self.client.get(
            self.url,
            {
                "title": " GIS Developer ",
                "url": "https://jobs.example/5?gh_src=abc",
                "company": "Contoso",
                "company_url": "https://contoso.example/",
                "notes": "ignored",
            },
        )

        form = response.context["form"]
        self.assertEqual(
            form.initial,
            {
                "title": "GIS Developer",
                "posting_url": "https://jobs.example/5",
                "company": "Contoso",
                "company_url": "https://contoso.example/",
            },
        )
        self.assertIsNone(response.context["known"])
        self.assertContains(response, '<option value="Acme">', html=False)
        self.assertNotContains(response, "Main navigation")

    def test_get_flags_already_tracked_posting(self):
        response = self.client.get(self.url, {"url": "https://jobs.example/1#top"})

        self.assertContains(response, 'data-import-known="existing"')
        self.assertContains(response, reverse("job_detail", args=[self.existing.pk]))

    def test_creates_job_company_and_links(self):
        response = self.post_import()

        job = Job.objects.get(title="Geospatial Engineer")
        self.assertRedirects(
            response,
            reverse("job_import_done", args=[job.pk]) + "?result=created",
        )
        self.assertEqual(job.company.name, "Contoso")
        self.assertEqual(job.status, Job.Status.FOUND)
        self.assertEqual(job.notes, "Found via bookmarklet")
        self.assertEqual(
            list(job.links.values_list("label", "url")),
            [("Job posting", "https://jobs.example/2?id=9")],
        )
        self.assertEqual(
            list(job.company.links.values_list("label", "url")),
            [("Website", "https://contoso.example")],
        )
        done = self.client.get(response.url)
        self.assertContains(done, "Job imported")

    def test_existing_company_matches_case_insensitively_without_website(self):
        self.post_import(company="  acme ", company_url="")

        job = Job.objects.get(title="Geospatial Engineer")
        self.assertEqual(job.company, self.acme)
        self.assertEqual(Company.objects.count(), 1)
        self.assertEqual(self.acme.links.count(), 1)

    def test_new_company_requires_website(self):
        response = self.post_import(company_url="")

        self.assertEqual(response.status_code, 200)
        self.assertIn("company_url", response.context["form"].errors)
        self.assertFalse(Job.objects.filter(title="Geospatial Engineer").exists())
        self.assertFalse(Company.objects.filter(name="Contoso").exists())

    def test_attaches_pdf_as_job_description(self):
        pdf = SimpleUploadedFile(
            "posting.pdf", _make_pdf("Spatial analysis"), content_type="application/pdf"
        )

        response = self.post_import(description_pdf=pdf)

        job = Job.objects.get(title="Geospatial Engineer")
        self.assertRedirects(
            response,
            reverse("job_import_done", args=[job.pk]) + "?result=created&pdf=1",
        )
        document = job.documents.get()
        self.assertEqual(document.kind, JobDocument.Kind.JOB_DESCRIPTION)
        self.assertEqual(document.original_name, "posting.pdf")
        self.assertIn("Spatial analysis", document.extracted_text)

    def test_invalid_pdf_keeps_other_values_and_creates_nothing(self):
        bad = SimpleUploadedFile(
            "posting.pdf", b"not a pdf", content_type="application/pdf"
        )

        response = self.post_import(description_pdf=bad)

        self.assertEqual(response.status_code, 200)
        self.assertIn("description_pdf", response.context["form"].errors)
        self.assertContains(response, 'value="Geospatial Engineer"')
        self.assertFalse(Job.objects.filter(title="Geospatial Engineer").exists())
        self.assertFalse(JobDocument.objects.exists())

    def test_already_tracked_posting_attaches_pdf_to_existing_job(self):
        pdf = SimpleUploadedFile(
            "posting.pdf", _make_pdf("Existing role"), content_type="application/pdf"
        )

        response = self.post_import(
            posting_url="https://jobs.example/1?utm_campaign=z", description_pdf=pdf
        )

        self.assertRedirects(
            response,
            reverse("job_import_done", args=[self.existing.pk])
            + "?result=existing&pdf=1",
        )
        self.assertEqual(Job.objects.count(), 1)
        self.assertFalse(Company.objects.filter(name="Contoso").exists())
        self.assertEqual(self.existing.documents.count(), 1)
        done = self.client.get(response.url)
        self.assertContains(done, "Already tracked")

    def test_already_tracked_posting_skips_new_company_website(self):
        response = self.post_import(
            posting_url="https://jobs.example/1", company="Unknown Co", company_url=""
        )

        self.assertRedirects(
            response,
            reverse("job_import_done", args=[self.existing.pk]) + "?result=existing",
        )
        self.assertFalse(Company.objects.filter(name="Unknown Co").exists())

    def test_deleted_posting_is_not_recreated(self):
        DeletedJobPosting.objects.create(
            url="https://jobs.example/gone", original_job_id=99
        )
        pdf = SimpleUploadedFile(
            "posting.pdf", _make_pdf("Gone"), content_type="application/pdf"
        )

        response = self.post_import(
            posting_url="https://jobs.example/gone", description_pdf=pdf
        )

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'data-import-known="deleted"')
        self.assertIn("posting_url", response.context["form"].errors)
        self.assertFalse(Job.objects.filter(title="Geospatial Engineer").exists())
        self.assertFalse(Company.objects.filter(name="Contoso").exists())
        self.assertFalse(JobDocument.objects.exists())

    def test_post_requires_csrf_token(self):
        client = Client(enforce_csrf_checks=True)
        client.force_login(self.user)

        response = client.post(
            self.url,
            {
                "title": "Geospatial Engineer",
                "posting_url": "https://jobs.example/2",
                "company": "Acme",
            },
        )

        self.assertEqual(response.status_code, 403)
        self.assertEqual(Job.objects.count(), 1)


class BookmarkletPageTests(TestCase):
    def test_serves_bookmarklet_for_this_origin(self):
        self.client.force_login(User.objects.create_user(username="tracker"))

        response = self.client.get(reverse("bookmarklet"), HTTP_HOST="localhost:8000")

        url = response.context["bookmarklet_url"]
        self.assertTrue(url.startswith("javascript:(function(){"))
        self.assertIn('"http://localhost:8000"', unquote(url))
        self.assertContains(response, 'class="button primary bookmarklet-link"')
        board = self.client.get(reverse("board"))
        self.assertContains(board, reverse("bookmarklet"))

    def test_requires_login(self):
        response = self.client.get(reverse("bookmarklet"))

        self.assertEqual(response.status_code, 302)


class HttpsSettingTests(SimpleTestCase):
    settings_path = Path(__file__).resolve().parent.parent / "config" / "settings.py"

    def load_settings(self, **env):
        base = {"DJANGO_DEBUG": "false", "DJANGO_SECRET_KEY": "test-secret"}
        with mock.patch.dict(os.environ, base | env):
            if "DJANGO_HTTPS" not in env:
                os.environ.pop("DJANGO_HTTPS", None)
            return runpy.run_path(str(self.settings_path))

    def test_https_protections_are_on_by_default(self):
        settings = self.load_settings()

        self.assertTrue(settings["SECURE_SSL_REDIRECT"])
        self.assertTrue(settings["SESSION_COOKIE_SECURE"])
        self.assertTrue(settings["CSRF_COOKIE_SECURE"])
        self.assertEqual(settings["SECURE_HSTS_SECONDS"], 3600)

    def test_https_false_allows_plain_http(self):
        settings = self.load_settings(DJANGO_HTTPS="false")

        for name in (
            "SECURE_SSL_REDIRECT",
            "SESSION_COOKIE_SECURE",
            "CSRF_COOKIE_SECURE",
            "SECURE_HSTS_SECONDS",
            "SECURE_PROXY_SSL_HEADER",
        ):
            self.assertNotIn(name, settings)
