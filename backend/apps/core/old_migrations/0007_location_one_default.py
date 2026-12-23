from django.db import migrations, models
from django.db.models import Q


class Migration(migrations.Migration):
    dependencies = [('core', '0006_stocktransfer')]
    operations = [migrations.AddConstraint(model_name='location', constraint=models.UniqueConstraint(fields=('is_default',), condition=Q(('is_default', True)), name='one_default_location'))]
