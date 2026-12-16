import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('tms', '0006_project_case_templates'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(name='AutomationSource', fields=[
        ('id', models.UUIDField(default=uuid.uuid4, editable=False, primary_key=True, serialize=False)),
        ('created_at', models.DateTimeField(auto_now_add=True)),
        ('repository_url', models.URLField(max_length=500)),
        ('branch', models.CharField(max_length=255)),
        ('directory', models.CharField(default='Atlas', max_length=255)),
        ('revision', models.PositiveIntegerField(default=1)),
        ('verification', models.JSONField(default=dict)),
        ('updated_at', models.DateTimeField(auto_now=True)),
        ('project', models.OneToOneField(on_delete=django.db.models.deletion.CASCADE, related_name='automation_source', to='tms.project')),
        ('updated_by', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, to=settings.AUTH_USER_MODEL)),
    ])]
