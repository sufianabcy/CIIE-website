"""Whether someone is faculty is their kind alone, and only admins are staff: organisers get into the Django admin through
their jobs at events."""

from django.db import migrations, models


def settle(apps, schema_editor):
    Person = apps.get_model("people", "Person")
    Person.objects.filter(groups__name="Faculty").exclude(kind="faculty").update(kind="faculty")
    Person.objects.filter(is_staff=True, is_superuser=False).exclude(groups__name="Admin").update(is_staff=False)


class Migration(migrations.Migration):

    dependencies = [
        ("auth", "0012_alter_user_first_name_max_length"),
        ("people", "0005_designation_and_constants"),
    ]

    operations = [
        migrations.AlterField(
            model_name=model,
            name="kind",
            field=models.CharField(
                choices=[("student", "Student"), ("faculty", "Faculty")], default="student",
                help_text="Students and faculty have different details. It never decides what someone may do.",
                max_length=20, verbose_name="type",
            ),
        )
        for model in ("person", "personevent")
    ] + [migrations.RunPython(settle, migrations.RunPython.noop)]
