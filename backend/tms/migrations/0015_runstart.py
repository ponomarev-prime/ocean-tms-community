import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    dependencies = [('tms','0014_project_run_policy'), migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations = [migrations.CreateModel(name='RunStart', fields=[
        ('id',models.UUIDField(default=uuid.uuid4,editable=False,primary_key=True,serialize=False)),
        ('created_at',models.DateTimeField(auto_now_add=True)),
        ('key',models.CharField(max_length=128)),
        ('fingerprint',models.CharField(max_length=64)),
        ('author',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,to=settings.AUTH_USER_MODEL)),
        ('project',models.ForeignKey(on_delete=django.db.models.deletion.CASCADE,to='tms.project')),
        ('run',models.OneToOneField(on_delete=django.db.models.deletion.CASCADE,to='tms.run')),
    ], options={'constraints':[models.UniqueConstraint(fields=('project','author','key'),name='unique_manual_start')]})]
