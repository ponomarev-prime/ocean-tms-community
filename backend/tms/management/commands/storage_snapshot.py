import hashlib,json
from pathlib import Path
from django.conf import settings
from django.core.management.base import BaseCommand
from django.apps import apps

class Command(BaseCommand):
    help='Non-secret database row counts and evidence SHA-256 inventory for restore verification.'
    def handle(self,*args,**o):
        models=list(apps.get_app_config('tms').get_models())+[apps.get_model('auth','User')]
        counts={m._meta.label:m.objects.count() for m in models}
        rows={}
        for model in models:
            digest=hashlib.sha256()
            for row in model.objects.order_by('pk').values().iterator():digest.update(json.dumps(row,sort_keys=True,default=str).encode())
            rows[model._meta.label]=digest.hexdigest()
        files={}
        root=Path(settings.MEDIA_ROOT)
        for path in sorted(root.rglob('*')):
            if path.is_file():
                with path.open('rb') as stream:files[str(path.relative_to(root))]=hashlib.file_digest(stream,'sha256').hexdigest()
        self.stdout.write(json.dumps({'counts':counts,'rows_sha256':rows,'files':files},sort_keys=True,indent=2))
