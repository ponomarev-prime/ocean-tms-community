import json
from django.core.management.base import BaseCommand,CommandError
from django.contrib.auth import get_user_model
from tms.models import Attachment
from tms.domain import audit

class Command(BaseCommand):
    help='Preview explicitly selected attachments. --apply removes exactly those files and records.'
    def add_arguments(self,p):p.add_argument('ids',nargs='+');p.add_argument('--actor',required=True);p.add_argument('--apply',action='store_true')
    def handle(self,*args,**o):
        actor=get_user_model().objects.get(username=o['actor'],is_superuser=True,is_active=True)
        records=list(Attachment.objects.filter(id__in=o['ids']))
        if len(records)!=len(set(o['ids'])):raise CommandError('Some attachment IDs do not exist; nothing removed')
        preview=[{'id':str(r.id),'name':r.name,'bytes':r.size,'sha256':r.sha256,'project':str(r.project_id)} for r in records]
        self.stdout.write(json.dumps({'apply':o['apply'],'attachments':preview},ensure_ascii=False))
        if o['apply']:
            for record in records:
                audit(actor,record.project,'evidence.purge',record.id,{'sha256':record.sha256,'name':record.name})
                name=record.file.name;storage=record.file.storage;record.delete()
                if not Attachment.objects.filter(file=name).exists():storage.delete(name)
