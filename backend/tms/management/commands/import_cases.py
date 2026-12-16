import json
from pathlib import Path
from django.core.management.base import BaseCommand
from django.contrib.auth import get_user_model
from tms.models import Project
from tms.migration import import_cases

class Command(BaseCommand):
    help='Preview or apply a JSON scenario migration. All imported cases remain drafts.'
    def add_arguments(self,p):
        p.add_argument('file');p.add_argument('--project',required=True);p.add_argument('--user',required=True);p.add_argument('--apply',action='store_true')
    def handle(self,*args,**o):
        data=json.loads(Path(o['file']).read_text(encoding='utf-8-sig'))
        result=import_cases(Project.objects.get(key=o['project']),get_user_model().objects.get(username=o['user']),data['items'],not o['apply'])
        self.stdout.write(json.dumps(result,ensure_ascii=False,indent=2))
