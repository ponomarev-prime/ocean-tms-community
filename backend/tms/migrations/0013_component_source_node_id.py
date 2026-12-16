from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tms', '0012_catalog_commit_metadata')]
    operations = [
        migrations.AddField(model_name='component', name='source_node_id',
            field=models.CharField(max_length=128, blank=True, editable=False)),
        migrations.AddConstraint(model_name='component', constraint=models.UniqueConstraint(
            fields=('source', 'source_node_id'), condition=~models.Q(source_node_id=''),
            name='unique_source_node_id')),
    ]
