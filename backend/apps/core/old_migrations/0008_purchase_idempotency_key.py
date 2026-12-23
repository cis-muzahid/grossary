from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('core', '0007_location_one_default')]

    operations = [
        migrations.AddField(
            model_name='purchase',
            name='idempotency_key',
            field=models.CharField(blank=True, max_length=100, null=True, unique=True),
        ),
    ]
