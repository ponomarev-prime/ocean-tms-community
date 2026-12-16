from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('tms', '0010_shared_structure')]
    operations = [
        migrations.AddField('project', 'description', models.TextField(blank=True)),
        migrations.AddField('project', 'resources', models.JSONField(default=list)),
        migrations.AddField('project', 'revision', models.PositiveIntegerField(default=1)),
        migrations.AddField('deliverycomponent', 'description', models.TextField(blank=True)),
        migrations.AddField('deliverycomponent', 'parent', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='modules', to='tms.deliverycomponent')),
        migrations.AddField('deliverycomponent', 'folders', models.ManyToManyField(blank=True, related_name='product_components', to='tms.component')),
        migrations.AddField('deliverycomponent', 'evidence_url', models.URLField(blank=True, max_length=1000)),
        migrations.AddField('deliverycomponent', 'revision', models.PositiveIntegerField(default=1)),
    ]
