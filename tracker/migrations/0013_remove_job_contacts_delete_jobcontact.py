from django.db import migrations


class Migration(migrations.Migration):
    dependencies = [
        ("tracker", "0012_interaction_job_optional"),
    ]

    operations = [
        migrations.RemoveField(
            model_name="job",
            name="contacts",
        ),
        migrations.DeleteModel(
            name="JobContact",
        ),
    ]
