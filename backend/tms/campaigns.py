from tms.presentation import msg
"""Expected baselines and immutable per-result observations are separate."""
import copy
import re
from django.db import transaction
from django.shortcuts import get_object_or_404
from django.utils import timezone
from rest_framework.decorators import action
from rest_framework.exceptions import ValidationError, PermissionDenied
from rest_framework.response import Response
from .api import SimpleProjectView
from .domain import access, audit, Conflict
from .models import Campaign, DeliveryComponent, Run, Execution, Project
from .serializers import serializer


def validate_environment(environment, policy):
    if not isinstance(environment,dict):raise ValidationError(msg('server.eda2852cd754'))
    components=environment.get('components',{})
    if not isinstance(components,dict):raise ValidationError(msg('server.b5ab2e565c9c'))
    if len(components)>200:raise ValidationError(msg('server.734e11d6cc15'))
    allowed={'ref','sha','digest','evidence','observed_at'}
    for value in components.values():
        if not isinstance(value,dict) or set(value)-allowed or any(not isinstance(v,str) or len(v)>4096 for v in value.values()):
            raise ValidationError(msg('server.8d168377a5d9'))
        if value.get('sha') and not re.fullmatch(r'[a-fA-F0-9]{40}|[a-fA-F0-9]{64}',value['sha']):
            raise ValidationError(msg('server.9f7ea8dfac1f'))
        if value.get('digest') and not re.fullmatch(r'sha256:[a-fA-F0-9]{64}',value['digest']):
            raise ValidationError(msg('server.877f713e9c9f'))
    for component in policy.get('baseline',{}):
        actual=components.get(component,{})
        if not isinstance(actual,dict):raise ValidationError(msg('server.e822c1621c83'))
        for field in policy.get('required_fields',[]):
            if not isinstance(actual.get(field),str) or not actual[field].strip():
                name = policy.get('component_names', {}).get(component, component)
                label = {'ref': msg('server.4e2eaa1801ac'), 'sha': msg('server.8005e3a8eb02'), 'digest': 'image digest',
                         'evidence': msg('server.ab2f8bfe1435'), 'observed_at': msg('server.6f03224ba2a2')}.get(field, field)
                raise ValidationError(msg('server.63d1389769b6', p0=label, p1=name))


def attach_campaign(run,campaign_id):
    campaign=get_object_or_404(Campaign,pk=campaign_id,project=run.project)
    policy={'id':str(campaign.id),'revision':campaign.revision,'name':campaign.name,
            'baseline':copy.deepcopy(campaign.baseline),'required_fields':copy.deepcopy(campaign.required_fields),
            'component_names':{str(c.id):c.name for c in DeliveryComponent.objects.filter(project=run.project)}}
    validate_environment(run.environment,policy)
    run.campaign=campaign;run.metadata['campaign']=policy


def drift(run):
    baseline=run.metadata.get('campaign',{}).get('baseline',{})
    actual=run.environment.get('components',{})
    return [{'component':k,'expected':v,'actual':actual.get(k,{}),'different':any(actual.get(k,{}).get(f)!=x for f,x in v.items() if x)}
            for k,v in baseline.items()]


@transaction.atomic
def change_environment(run_id,user,data):
    run=Run.objects.select_for_update().get(pk=run_id)
    role=access(user,run.project,write=True)
    if role!='owner' and run.author_id!=user.id:raise PermissionDenied(msg('server.28c6d25e16b8'))
    if run.kind!='manual' or run.state not in ('running','paused'):raise Conflict(msg('server.72946826e71d'))
    if data.get('revision')!=run.environment_revision:raise Conflict(msg('server.420f972642b0'))
    if data.get('mode') not in ('continue','retry'):raise ValidationError(msg('server.8208aacd4b13'))
    reason=data.get('reason','')
    if not isinstance(reason,str) or not reason.strip():raise ValidationError(msg('server.033dcc97df5a'))
    environment=data.get('environment')
    from .run_passport import validate_run_environment
    validate_run_environment(run,environment)
    old=copy.deepcopy(run.environment);old_revision=run.environment_revision
    run.environment=environment;run.environment_revision+=1
    run.metadata.setdefault('environment_history',[]).append({'revision':old_revision,'environment':old,
        'changed_at':timezone.now().isoformat(),'actor':user.id,'reason':reason,'mode':data['mode']})
    run.save()
    executions=list(run.executions.select_for_update().order_by('attempt','created_at','id'))
    run.new_attempts=[]
    if data['mode']=='continue':
        for ex in executions:
            # Legacy observations remain explicitly unknown, never backfilled from today's environment.
            ex.revision+=1;ex.save(update_fields=['revision'])
    else:
        import json
        latest={}
        for ex in executions:latest[(ex.case_id,json.dumps(ex.snapshot.get('parameters',{}),sort_keys=True))]=ex
        for ex in latest.values():
            new=Execution.objects.create(run=run,case=ex.case,version=ex.version,snapshot=copy.deepcopy(ex.snapshot),
                                         assignee=ex.assignee,attempt=ex.attempt+1)
            run.new_attempts.append({'case':str(ex.case_id),'id':str(new.id)})
    audit(user,run.project,'run.environment',run.id,{'before':old,'after':environment,'mode':data['mode'],'reason':reason})
    return run


class DeliveryComponents(SimpleProjectView):
    from .project_card import ProductComponentSerializer
    queryset=DeliveryComponent.objects.all();serializer_class=ProductComponentSerializer
    allowed=['name','repository_url','services','code_paths','description','parent','folders','evidence_url']

    @transaction.atomic
    def create(self,request):
        project=self.project()
        Project.objects.select_for_update().get(pk=project.pk)
        return super().create(request)

    @transaction.atomic
    def partial_update(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,write=True)
        Project.objects.select_for_update().get(pk=obj.project_id)
        obj.refresh_from_db()
        if type(request.data.get('revision')) is not int or request.data['revision']!=obj.revision:raise Conflict()
        ser=self.serializer_class(obj,data={k:request.data[k] for k in self.allowed if k in request.data},partial=True)
        ser.is_valid(raise_exception=True);ser.save(revision=obj.revision+1)
        audit(request.user,obj.project,'product.component.update',obj.id,{'revision':obj.revision})
        return Response(ser.data)

class Campaigns(SimpleProjectView):
    queryset=Campaign.objects.all();serializer_class=serializer(Campaign)
    allowed=['name','baseline','required_fields','metadata']

    def validate(self,project,data):
        baseline=data.get('baseline',{})
        if not isinstance(baseline,dict):raise ValidationError(msg('server.ae9a3067af12'))
        known={str(x) for x in DeliveryComponent.objects.filter(project=project).values_list('id',flat=True)}
        if set(baseline)-known or any(not isinstance(v,dict) for v in baseline.values()):raise ValidationError(msg('server.815e288d640c'))
        allowed={'ref','sha','digest','evidence','observed_at'}
        for value in baseline.values():
            if set(value)-allowed or any(not isinstance(v,str) for v in value.values()):raise ValidationError(msg('server.507816c7b019'))
        fields=data.get('required_fields',[])
        if not isinstance(fields,list) or any(f not in allowed for f in fields):raise ValidationError(msg('server.a1c6caf12921'))

    def create(self,request):
        self.validate(self.project(),request.data)
        return super().create(request)

    @transaction.atomic
    def partial_update(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,write=True)
        obj=Campaign.objects.select_for_update().get(pk=obj.pk)
        if request.data.get('revision')!=obj.revision:raise Conflict()
        data={**{k:getattr(obj,k) for k in self.allowed},**request.data};self.validate(obj.project,data)
        for k in self.allowed:setattr(obj,k,data[k])
        obj.revision+=1;obj.save();audit(request.user,obj.project,'campaign.update',obj.id)
        return Response(self.serializer_class(obj).data)

    @action(detail=True,methods=['get'])
    def results(self,request,pk=None):
        obj=self.get_object()
        runs=Run.objects.filter(campaign=obj).order_by('-created_at')
        return Response([{'id':str(r.id),'name':r.name,'state':r.state,'drift':drift(r),
            'versions':r.environment,'revision':r.environment_revision} for r in runs[:100]])
