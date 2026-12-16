from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('tms', '0009_automationsource_component_map')]
    operations = [
        migrations.AddField(model_name='automationsource', name='component_manifest', field=models.CharField(default='components.json', max_length=255)),
        migrations.AddField(model_name='component', name='redirect_to', field=models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='redirected_components', to='tms.component')),
        migrations.AddField(model_name='catalogsnapshot', name='structure_map', field=models.JSONField(default=dict)),
        migrations.AddField(model_name='catalogsnapshot', name='structure_diff', field=models.JSONField(default=list)),
        migrations.AddField(model_name='catalogsnapshot', name='structure_before', field=models.CharField(blank=True, max_length=64)),
        migrations.AddField(model_name='catalogsnapshot', name='applied_mode', field=models.CharField(blank=True, max_length=16)),
    ]
