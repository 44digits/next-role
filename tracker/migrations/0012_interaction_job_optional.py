import django.db.models.deletion
from django.db import migrations, models

NOTE = "Linked to this job before interactions became the job–contact link."


def keep_job_contact_links(apps, schema_editor):
    """Turn each job–contact link with no interaction into an interaction."""
    Interaction = apps.get_model("tracker", "Interaction")
    JobContact = apps.get_model("tracker", "JobContact")
    for link in JobContact.objects.all():
        if Interaction.objects.filter(
            job_id=link.job_id, contact_id=link.contact_id
        ).exists():
            continue
        Interaction.objects.create(
            job_id=link.job_id,
            contact_id=link.contact_id,
            kind="other",
            occurred_at=link.added_at,
            notes=NOTE,
        )


class Migration(migrations.Migration):
    dependencies = [
        ("tracker", "0011_rename_company_description_notes"),
    ]

    operations = [
        migrations.AlterField(
            model_name="interaction",
            name="job",
            field=models.ForeignKey(
                blank=True,
                null=True,
                on_delete=django.db.models.deletion.SET_NULL,
                related_name="interactions",
                to="tracker.job",
            ),
        ),
        migrations.RunPython(keep_job_contact_links, migrations.RunPython.noop),
    ]
