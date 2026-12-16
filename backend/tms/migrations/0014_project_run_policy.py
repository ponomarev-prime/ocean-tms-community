from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('tms', '0013_component_source_node_id')]
    operations = [migrations.AddField(model_name='project', name='run_policy', field=models.JSONField(default=dict))]
