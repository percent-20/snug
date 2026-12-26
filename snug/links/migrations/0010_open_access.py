from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [
        ("links", "0009_link_entries_and_people"),
    ]

    operations = [
        migrations.AddField(
            model_name="link",
            name="open_access",
            field=models.BooleanField(default=False),
        ),
    ]
