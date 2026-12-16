from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('tms', '0008_automationtest_campaign_catalogsnapshot_and_more')]
    operations = [migrations.AddField(model_name='automationsource', name='component_map',
                                    field=models.JSONField(default=dict))]
