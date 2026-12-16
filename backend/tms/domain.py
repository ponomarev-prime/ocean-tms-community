from tms.presentation import msg
import copy
import json
import uuid
from django.db import transaction
from django.db.models import Max, OuterRef, Subquery
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError, APIException
from .models import *

class Conflict(APIException):
    status_code = 409
    default_detail = msg('server.a6930f64367a')

def access(user, project, write=False, owner=False):
    if user.is_superuser:
        return 'owner'
    role = Membership.objects.filter(project=project,user=user,user__is_active=True).values_list('role',flat=True).first()
    if not role or (write and role == 'viewer') or (owner and role != 'owner'):
        raise PermissionDenied(msg('server.72c945490472'))
    return role

def audit(user, project, action, target, detail=None):
    Audit.objects.create(actor=user,project=project,action=action,target=str(target),detail=detail or {})

def notify(project, text, key, users=None, link=''):
    if users is None:
        users = Membership.objects.filter(project=project).values_list('user_id',flat=True)
    for uid in set(users):
        Notification.objects.get_or_create(dedupe=f'{uid}:{key}',defaults={'user_id':uid,'project':project,'text':text,'link':link})

def validate_payload(payload):
    if not isinstance(payload,dict):
        raise ValidationError(msg('server.4df7cc788b55'))
    steps = payload.get('steps',[])
    if not isinstance(steps,list) or len(steps)>500:
        raise ValidationError(msg('server.1c2d0599da3a'))
    seen = set()
    kinds = {}
    for step in steps:
        if not isinstance(step,dict):
            raise ValidationError(msg('server.fff68b776cf5'))
        sid = step.get('id')
        if not isinstance(sid,str) or not sid or len(sid)>100 or sid in seen:
            raise ValidationError(msg('server.57c82818746f'))
        parent = step.get('parent_id')
        if parent and parent not in seen:
            raise ValidationError(msg('server.c82854cb0c4b'))
        kind=step.get('kind','legacy')
        if kind not in ['legacy','action','expected']:
            raise ValidationError(msg('server.4303c42807be'))
        if parent and kinds[parent]=='expected':
            raise ValidationError(msg('server.a969af2fb88d'))
        if kind=='expected' and not parent:
            raise ValidationError(msg('server.faf1180707c9'))
        if not str(step.get('action','')).strip():
            raise ValidationError(msg('server.4329a8aa2d02'))
        if kind=='legacy' and not str(step.get('expected','')).strip():
            raise ValidationError(msg('server.72ed6250e6bc'))
        kinds[sid]=kind
        seen.add(sid)
    links=payload.get('links',[])
    if not isinstance(links,list) or len(links)>200:
        raise ValidationError(msg('server.a5d25f1976cc'))
    for link in links:
        if not isinstance(link,dict) or not str(link.get('url','')).startswith(('https://','http://')):
            raise ValidationError(msg('server.342de5862992'))
    from .case_templates import validate_content
    return validate_content(payload)

@transaction.atomic
def create_case(project, user, data):
    access(user,project,write=True)
    project = Project.objects.select_for_update().get(pk=project.pk)
    title = str(data.get('title','')).strip()
    if not title:
        raise ValidationError(msg('server.47c0ad9b5a75'))
    payload = validate_payload(data.get('payload',{'steps':[]}))
    case = Case.objects.create(project=project,key=f'{project.key.upper()}-{project.next_case}')
    project.next_case += 1
    project.save(update_fields=['next_case'])
    ids = data.get('components',[])
    components = Component.objects.filter(project=project,id__in=ids,archived=False)
    if components.count()!=len(set(ids)):
        raise ValidationError(msg('server.dbcb7615bbf1'))
    case.components.set(components)
    from .case_templates import snapshot
    template = snapshot(project)
    if 'template_revision' in data and data['template_revision'] != template['revision']:
        raise Conflict(msg('server.908506ba7dd5'))
    version = CaseVersion.objects.create(case=case,number=1,author=user,title=title,payload=payload,contributors=[user.id],template_snapshot=template)
    version.components.set(components)
    audit(user,project,'case.create',case.id)
    return version

@transaction.atomic
def change_version(version_id, user, data):
    project=CaseVersion.objects.select_related('case__project').get(pk=version_id).case.project
    access(user,project,write=True)
    Project.objects.select_for_update().get(pk=project.pk)
    version = CaseVersion.objects.select_for_update().select_related('case__project').get(pk=version_id)
    access(user,version.case.project,write=True)
    if version.state!='draft':
        raise Conflict(msg('server.f12d9b8e9425'))
    if data.get('revision') != version.revision:
        raise Conflict()
    version.title = str(data.get('title',version.title)).strip()
    if not version.title:
        raise ValidationError(msg('server.47c0ad9b5a75'))
    version.payload = validate_payload(data.get('payload',version.payload))
    if data.get('adopt_template') is True:
        from .case_templates import snapshot
        Project.objects.select_for_update().get(pk=version.case.project_id)
        template = snapshot(version.case.project)
        if data.get('template_revision') != template['revision']:
            raise Conflict(msg('server.908506ba7dd5'))
        version.template_snapshot = template
    version.contributors = sorted(set(version.contributors+[version.author_id,user.id]))
    if 'components' in data:
        ids=data['components']
        components=Component.objects.filter(project=version.case.project,id__in=ids,archived=False)
        if components.count()!=len(set(ids)):raise ValidationError(msg('server.dbcb7615bbf1'))
        version.components.set(components)
    version.revision += 1
    version.save()
    audit(user,version.case.project,'version.edit',version.id,{'revision':version.revision})
    return version

@transaction.atomic
def version_action(version_id, user, action, comment=''):
    project=CaseVersion.objects.select_related('case__project').get(pk=version_id).case.project
    access(user,project,write=True)
    Project.objects.select_for_update().get(pk=project.pk)
    version = CaseVersion.objects.select_for_update().select_related('case__project').get(pk=version_id)
    project = version.case.project
    access(user,project,write=True)
    if action=='clone':
        Case.objects.select_for_update().get(pk=version.case_id)
        if version.case.versions.filter(state__in=['draft','review']).exists():
            raise Conflict(msg('server.c9035faec2c7'))
        number = (version.case.versions.aggregate(n=Max('number'))['n'] or 0)+1
        from .case_templates import snapshot
        Project.objects.select_for_update().get(pk=project.pk)
        result = CaseVersion.objects.create(case=version.case,number=number,author=user,title=version.title,payload=copy.deepcopy(version.payload),contributors=[user.id],template_snapshot=snapshot(project))
        result.components.set(version.components.all())
        for attachment in Attachment.objects.filter(version=version):
            attachment.pk=None;attachment.version=result;attachment.save()
        audit(user,project,'version.clone',result.id,{'source':str(version.id)})
        return result
    if action=='submit' and version.state=='draft':
        if not version.payload.get('steps'):
            raise ValidationError(msg('server.3acb07aaf177'))
        validate_payload(version.payload)
        from .case_templates import validate_required
        validate_required(version)
        version.state='review'
        reviewers=Membership.objects.filter(project=project,role__in=['owner','editor']).exclude(user=user).values_list('user_id',flat=True)
        notify(project,msg('server.451161b05c5c', p0=version.case.key),f'review:{version.id}:{version.revision}',reviewers)
    elif action in ['approve','reject'] and version.state=='review':
        if version.author_id==user.id or user.id in version.contributors:
            raise PermissionDenied(msg('server.87d7884b9bb5'))
        if action=='reject' and not comment.strip():
            raise ValidationError(msg('server.8b723c31509b'))
        if action=='approve':
            from .case_templates import validate_required
            validate_required(version)
        version.state='approved' if action=='approve' else 'draft'
        version.reviewer=user
        version.approved_at=timezone.now() if action=='approve' else None
        notify(project,f'{version.case.key}: {version.state}. {comment}',f'decision:{version.id}:{version.revision}',[version.author_id])
    else:
        raise Conflict(msg('server.d6ff2e320c8b'))
    version.revision += 1
    version.save()
    audit(user,project,'version.'+action,version.id,{'comment':comment})
    return version

def selected_versions(project, selection, include_catalog=False, include_pending=False):
    states=['draft','review','approved','catalog'] if include_pending else ['approved','catalog'] if include_catalog else ['approved']
    latest=CaseVersion.objects.filter(case_id=OuterRef('case_id'),state__in=states).order_by('-number').values('pk')[:1]
    qs=CaseVersion.objects.filter(case__project=project,case__archived=False,pk=Subquery(latest)).select_related('case').order_by('case_id')
    if 'version_ids' in selection:
        qs=CaseVersion.objects.filter(case__project=project,pk__in=selection['version_ids'],state__in=states).select_related('case').order_by('case_id')
    ids=selection.get('case_ids')
    if ids is not None:
        qs=qs.filter(case_id__in=ids)
    component=selection.get('component')
    if component:
        from .component_consolidation import expand_component_ids
        descendants=expand_component_ids(project,component)
        qs=qs.filter(components__id__in=descendants)
    if selection.get('search'): qs=qs.filter(title__icontains=selection['search'])
    result=[]; seen=set()
    for v in qs:
        if v.case_id in seen: continue
        seen.add(v.case_id)
        if selection.get('type') and v.payload.get('type')!=selection['type']:continue
        if selection.get('priority') and v.payload.get('priority')!=selection['priority']:continue
        if selection.get('tag') and selection['tag'] not in v.payload.get('tags',[]):continue
        if selection.get('external_id') and not any(x.get('external_id')==selection['external_id'] for x in v.payload.get('links',[])):continue
        result.append(v)
    return result

@transaction.atomic
def create_run(project,user,data):
    access(user,project,write=True)
    from .run_passport import policy_snapshot
    from .campaigns import validate_environment
    project=Project.objects.select_for_update().get(pk=project.pk)
    policy=policy_snapshot(project)
    if data.get('passport_revision') is not None and data['passport_revision']!=policy['revision']:
        raise Conflict(msg('server.e99194db449d'))
    validate_environment(data.get('environment',{}),policy)
    suite=Suite.objects.filter(project=project,id=data['suite']).first() if data.get('suite') else None
    if data.get('suite') and not suite: raise ValidationError(msg('server.0d388ef5d415'))
    selection=suite.selection if suite else data.get('selection',{})
    if data.get('suite_revision'):
        frozen=SuiteRevision.objects.filter(pk=data['suite_revision'],suite__project=project).first()
        if not frozen or (suite and frozen.suite_id!=suite.id):raise ValidationError(msg('server.8f56fd31c239'))
        suite=frozen.suite;selection={'version_ids':frozen.versions}
    versions=selected_versions(project,selection)
    requested=selection.get('case_ids')
    if requested is not None and set(map(str,requested))!={str(v.case_id) for v in versions}:
        raise ValidationError(msg('server.ecd8479ba1b5'))
    requested_versions=selection.get('version_ids')
    if requested_versions is not None and set(map(str,requested_versions))!={str(v.id) for v in versions}:
        raise ValidationError(msg('server.b09845d91573'))
    all_versions=selected_versions(project,selection,include_catalog=True)
    if (suite or selection.get('case_ids') is not None or selection.get('version_ids') is not None) and len(all_versions)!=len(versions):raise ValidationError(msg('server.d2c0ac572f25'))
    if not versions: raise ValidationError(msg('server.f2ea70d66e04'))
    assignee_id=data.get('assignee') or user.id
    if not Membership.objects.filter(project=project,user_id=assignee_id,role__in=['owner','editor']).exists():
        if assignee_id!=user.id or not user.is_superuser: raise ValidationError(msg('server.400b8c914e1f'))
    release=Release.objects.filter(project=project,id=data['release']).first() if data.get('release') else None
    if data.get('release') and not release:raise ValidationError(msg('server.a2e27afac4d4'))
    run=Run.objects.create(project=project,author=user,name=data.get('name') or msg('server.858050a02c2e'),suite=suite,release=release,environment=data.get('environment',{}))
    run.metadata={'selection':copy.deepcopy(selection),'suite_revision':str(data.get('suite_revision') or ''),'passport_policy':policy}
    if data.get('campaign'):
        from .campaigns import attach_campaign
        attach_campaign(run,data['campaign'])
    run.save()
    from .case_templates import effective_template
    params=data.get('parameters',[{}])
    if not isinstance(params,list) or not params or len(params)>100:raise ValidationError(msg('server.e99889f0e0f3'))
    for v in versions:
        for variant in params:
            snapshot={**copy.deepcopy(v.payload),'template_snapshot':copy.deepcopy(effective_template(v)),'title':v.title,'key':v.case.key,'version':v.number,'parameters':variant,'components':[str(x) for x in v.components.values_list('id',flat=True)]}
            Execution.objects.create(run=run,case=v.case,version=v,snapshot=snapshot,assignee_id=assignee_id)
    notify(project,msg('server.b9df1c8a7dd6', p0=run.name),f'run:{run.id}',[assignee_id])
    audit(user,project,'run.create',run.id)
    return run

def aggregate_steps(steps,results):
    statuses=[results.get(s['id'],{}).get('status','NOT_RUN') for s in steps if s.get('required',True)]
    if 'ERROR' in statuses:return 'ERROR'
    if 'FAILED' in statuses:return 'FAILED'
    if 'BLOCKED' in statuses:return 'BLOCKED'
    if 'NOT_RUN' in statuses:return 'NOT_RUN'
    if 'SKIPPED' in statuses:return 'SKIPPED'
    return 'PASSED' if statuses else 'NOT_RUN'

def completion_summary(run):
    """Count missing required units in the latest attempt of every case/parameter variant."""
    latest={}
    for ex in run.executions.order_by('attempt','created_at','id'):
        key=(ex.case_id,json.dumps(ex.snapshot.get('parameters',{}),sort_keys=True))
        latest[key]=ex
    missing=0;incomplete_cases=0;empty_cases=0
    for ex in latest.values():
        steps=ex.snapshot.get('steps',[])
        count=sum(ex.results.get(s['id'],{}).get('status','NOT_RUN')=='NOT_RUN' for s in steps if s.get('required',True))
        missing+=count
        if count or not steps:incomplete_cases+=1
        if not steps:empty_cases+=1
    return {'cases':len(latest),'missing_required_steps':missing,'incomplete_cases':incomplete_cases,
            'empty_cases':empty_cases,'incomplete':bool(incomplete_cases)}

@transaction.atomic
def save_step(execution_id,user,data):
    # All environment changes acquire the run before its executions.
    run_id=Execution.objects.values_list('run_id',flat=True).get(pk=execution_id)
    Run.objects.select_for_update().get(pk=run_id)
    ex=Execution.objects.select_for_update().select_related('run__project').get(pk=execution_id)
    role=access(user,ex.run.project,write=True)
    if ex.run.kind!='manual' or ex.run.state!='running':raise Conflict(msg('server.e60634ee2ded'))
    if ex.assignee_id!=user.id and role!='owner':raise PermissionDenied(msg('server.f23ee11bc578'))
    if data.get('revision')!=ex.revision:raise Conflict()
    sid=data.get('step_id');status=data.get('status')
    if sid not in {s['id'] for s in ex.snapshot.get('steps',[])}:raise ValidationError(msg('server.5a12b09d5c33'))
    if status not in ['NOT_RUN','PASSED','FAILED','BLOCKED','SKIPPED']:raise ValidationError(msg('server.520286c8d7cb'))
    actual=str(data.get('actual','')).strip()
    if status in ['FAILED','BLOCKED','SKIPPED'] and not actual:raise ValidationError(msg('server.5e53f20de161'))
    before=ex.results.get(sid,{})
    validate_payload({'links':data.get('links',[])})
    value={'status':status,'actual':actual,'links':data.get('links',[]),'actor':user.id,'at':timezone.now().isoformat(),
           'environment_revision':ex.run.environment_revision,'environment':copy.deepcopy(ex.run.environment)}
    ex.results[sid]=value
    ex.status=aggregate_steps(ex.snapshot.get('steps',[]),ex.results)
    ex.revision+=1;ex.save()
    audit(user,ex.run.project,'step.result',ex.id,{'step_id':sid,'before':before,'after':value})
    if status=='FAILED':
        generation=ex.run.metadata.get('reset_generation',0)
        suffix=f':reset:{generation}' if generation else ''
        notify(ex.run.project,msg('server.6735eed94b09', p0=ex.snapshot.get('key', ''), p1=sid),f'failure:{ex.id}:{sid}{suffix}')
    return ex
