from tms.presentation import msg
"""Import scenarios as drafts, with provenance and a row-by-row report."""
import uuid
from django.db import transaction
from rest_framework.exceptions import ValidationError
from .domain import access,create_case,validate_payload,audit
from .models import CaseVersion,Component

def import_cases(project,user,items,dry_run=True):
    access(user,project,write=True)
    if not isinstance(items,list) or len(items)>1000:raise ValidationError(msg('server.17636178fb72'))
    report=[]
    for index,item in enumerate(items):
        try:
            if not isinstance(item,dict) or not item.get('title'):raise ValidationError(msg('server.9fc4527e0359'))
            payload=item.get('payload',{})
            validate_payload(payload)
            source=payload.get('source',{})
            identity=source.get('identity')
            if not identity or not source.get('url'):raise ValidationError(msg('server.14e5fabb8edf'))
            if not payload.get('steps'):raise ValidationError(msg('server.9a9a7163ee63'))
            resolved=[]
            if 'component_source_paths' in item:
                paths=item['component_source_paths']
                if not isinstance(paths,list) or not paths or any(not isinstance(p,str) for p in paths) or not item.get('source_id'):
                    raise ValidationError(msg('server.4061c2749966'))
                source_id=uuid.UUID(str(item['source_id']))
                for path in dict.fromkeys(paths):
                    folder=Component.objects.filter(project=project,source_id=source_id,source_path=path,archived=False).first()
                    if not folder:raise ValidationError(msg('server.65f33c3a0ed9')+path)
                    resolved.append(str(folder.id))
            if CaseVersion.objects.filter(case__project=project,payload__source__identity=identity).exists():
                report.append({'row':index+1,'status':'skipped','reason':msg('server.84b26a1d6f11'),'source':identity});continue
            if dry_run:report.append({'row':index+1,'status':'ready','source':identity});continue
            with transaction.atomic():
                components=list(resolved)
                for path in ([] if resolved else item.get('component_paths',[])):
                    parent=None
                    for name in path.split('/'):
                        matches=Component.objects.filter(project=project,parent=parent,name=name.strip(),archived=False)
                        if matches.count()>1:raise ValidationError(msg('server.05b7fae8fa9c'))
                        parent=matches.first() or Component.objects.create(project=project,parent=parent,name=name.strip())
                    if parent:components.append(str(parent.id))
                version=create_case(project,user,{'title':item['title'],'payload':payload,'components':components})
                report.append({'row':index+1,'status':'draft','key':version.case.key,'version_id':str(version.id),'source':identity})
        except (ValidationError,ValueError,TypeError) as exc:
            report.append({'row':index+1,'status':'error','reason':str(exc)})
    if not dry_run:audit(user,project,'migration.import',project.id,{'rows':len(items),'drafts':sum(r['status']=='draft' for r in report),'errors':sum(r['status']=='error' for r in report)})
    return {'dry_run':dry_run,'rows':report}
