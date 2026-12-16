from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('tms', '0011_project_card')]
    operations = [migrations.AddField(model_name='catalogsnapshot', name='commit_metadata', field=models.JSONField(default=dict))]
