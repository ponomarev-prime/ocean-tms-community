from tms.presentation import msg
"""Read models for the project explorer and the run dashboard."""
from collections import defaultdict
from django.db.models import Count, OuterRef, Subquery, Window, F
from django.db.models.functions import Lower, RowNumber
from django.shortcuts import get_object_or_404
from rest_framework.response import Response
from rest_framework.views import APIView
from .models import Project, Case, CaseVersion, Component, AutomationBinding, Execution, Run, ImportJob, AutomationTest
from .domain import access


def current_versions():
    latest=CaseVersion.objects.filter(case_id=OuterRef('case_id')).order_by('-number').values('pk')[:1]
    return CaseVersion.objects.filter(pk=Subquery(latest),case__archived=False)


def descendants(project, component):
    from .component_consolidation import expand_component_ids
    return expand_component_ids(project,component)


def enrich_versions(versions, serialized):
    ids=[v.case_id for v in versions]
    imported=defaultdict(list)
    from django.db.models import Q
    for test in AutomationTest.objects.filter(Q(case_id__in=ids)|Q(linked_version__case_id__in=ids)).select_related('linked_version'):
        imported[test.linked_version.case_id if test.linked_version_id else test.case_id].append(test)
    bindings=defaultdict(list)
    for binding in AutomationBinding.objects.filter(version__case_id__in=ids).select_related('version'):
        bindings[binding.version.case_id].append(binding)
    latest={}
    for ex in Execution.objects.filter(case_id__in=ids).order_by('case_id','-created_at','-id').distinct('case_id').values('case_id','status','run_id','version_id','run__kind'):
        latest[ex['case_id']]=ex
    for version,item in zip(versions,serialized):
        all_bindings=bindings[version.case_id];current=[b for b in all_bindings if b.version_id==version.id]
        required={s['id'] for s in version.payload.get('steps',[]) if s.get('required',True)}
        covered=set().union(*(set(b.step_ids) for b in current)) if current else set()
        item['automation_state']='automated' if current and required and required<=covered else 'partial' if current else 'stale' if all_bindings else 'manual'
        item['automation_count']=len(all_bindings)
        if version.state=='catalog':item['automation_state']='automated'
        elif imported[version.case_id]:
            item['automation_state']='partial' if any(t.linked_version_id==version.id for t in imported[version.case_id]) else 'stale'
        item['automation_count']+=len(imported[version.case_id])
        item['source_missing']=bool(imported[version.case_id]) and all(t.missing for t in imported[version.case_id])
        item['latest_result']=latest.get(version.case_id)
    return serialized


class Catalog(APIView):
    def get(self,request):
        project=get_object_or_404(Project,pk=request.query_params.get('project'));access(request.user,project)
        q=current_versions().filter(case__project=project)
        if request.query_params.get('hide_auto')=='1':q=q.exclude(state='catalog')
        from .component_consolidation import canonical_component_map
        aliases=canonical_component_map(project)
        components=list(Component.objects.filter(project=project,archived=False).order_by(Lower('name'),'id').values('id','parent_id','name','source_id','source_path','source_node_id','local_override'))
        memberships=defaultdict(set)
        for version,component in q.values_list('id','components__id'):
            if component:memberships[aliases.get(str(component),str(component))].add(version)
        children=defaultdict(list)
        for component in components:children[str(component['parent_id'])].append(str(component['id']))
        def count(key):
            result=set(memberships[key]);pending=list(children[key])
            while pending:
                child=pending.pop();result|=memberships[child];pending.extend(children[child])
            return len(result)
        for component in components:
            key=str(component['id']);component['count']=count(key);component['direct_count']=len(memberships[key]);component['parent']=component.pop('parent_id')
        tasks={};unlinked=0
        for version,links in q.values_list('id','payload__links'):
            seen=set()
            for link in links or []:
                url=link.get('url','')
                if not url or url in seen:continue
                seen.add(url)
                task=tasks.setdefault(url,{'url':url,'title':link.get('title') or link.get('external_id') or url,'external_id':link.get('external_id',''),'provider':link.get('provider','external'),'count':0})
                task['count']+=1
            if not seen:unlinked+=1
        return Response({'components':components,'tasks':sorted(tasks.values(),key=lambda x:x['title'].casefold()),'total':q.count(),'unassigned':q.filter(components__isnull=True).count(),'unlinked':unlinked})


class Dashboard(APIView):
    def get(self,request):
        projects=Project.objects.all() if request.user.is_superuser else Project.objects.filter(members__user=request.user)
        if request.query_params.get('project'):
            project=get_object_or_404(projects,pk=request.query_params['project']);projects=projects.filter(pk=project.pk)
        cards=list(projects.order_by('name').values('id','name','key'))
        by_id={card['id']:card for card in cards}
        for card in cards:
            card.update(cases=0,ready=0,drafts=0,review=0,runs=0,active_runs=0,completed_runs=0,
                        manual_runs=0,auto_runs=0,delivery_errors=0,results={},result_count=0,
                        first_attempts=0,retries=0,sampled_runs=0,last_run_at=None)
        for row in Case.objects.filter(project__in=projects,archived=False).values('project_id').annotate(n=Count('id')):
            by_id[row['project_id']]['cases']=row['n']
        # A new draft does not remove the previous approved version from launchable cases.
        for row in CaseVersion.objects.filter(case__project__in=projects,case__archived=False,state='approved').values('case__project_id').annotate(n=Count('case_id',distinct=True)):
            by_id[row['case__project_id']]['ready']=row['n']
        for row in current_versions().filter(case__project__in=projects).values('case__project_id','state').annotate(n=Count('id')):
            if row['state'] in ('draft','review'):
                by_id[row['case__project_id']]['drafts' if row['state']=='draft' else 'review']=row['n']
        for row in Run.objects.filter(project__in=projects).values('project_id','state','kind').annotate(n=Count('id')):
            card=by_id[row['project_id']];card['runs']+=row['n']
            if row['state'] in ('running','paused'):card['active_runs']+=row['n']
            if row['state']=='completed':card['completed_runs']+=row['n']
            if row['kind'] in ('manual','auto'):card[row['kind']+'_runs']+=row['n']
        for row in ImportJob.objects.filter(project__in=projects,state='error').values('project_id').annotate(n=Count('id')):
            by_id[row['project_id']]['delivery_errors']=row['n']
        # Independently cap each project, so a busy neighbour cannot hide its results.
        runs=list(Run.objects.filter(project__in=projects).annotate(
            project_rank=Window(expression=RowNumber(),partition_by=[F('project_id')],order_by=[F('created_at').desc(),F('id').desc()])
        ).filter(project_rank__lte=20).order_by('-created_at','-id'))
        counters=defaultdict(dict);attempts=defaultdict(lambda:{'first_attempts':0,'retries':0})
        for row in Execution.objects.filter(run_id__in=[r.id for r in runs]).values('run_id','status','attempt').annotate(n=Count('id')):
            counts=counters[row['run_id']];counts[row['status']]=counts.get(row['status'],0)+row['n']
            attempts[row['run_id']]['retries' if row['attempt']>1 else 'first_attempts']+=row['n']
        total=defaultdict(int);items=[]
        for run in runs:
            statuses=counters[run.id];card=by_id[run.project_id]
            card['sampled_runs']+=1
            if card['last_run_at'] is None:card['last_run_at']=run.created_at
            for status,n in statuses.items():
                total[status]+=n;card['results'][status]=card['results'].get(status,0)+n
            card['result_count']+=sum(statuses.values())
            for key,n in attempts[run.id].items():card[key]+=n
            items.append({'id':run.id,'project':run.project_id,'name':run.name,'kind':run.kind,'state':run.state,
                          'created_at':run.created_at,'results':statuses,'total':sum(statuses.values()),**attempts[run.id]})
        fields=['cases','ready','drafts','review','runs','active_runs','completed_runs','manual_runs','auto_runs',
                'delivery_errors','first_attempts','retries','sampled_runs']
        summary={key:sum(card[key] for card in cards) for key in fields}
        return Response({'projects':cards,'runs':items[:20],'results':total,'result_count':sum(total.values()),
                         'summary':summary,'delivery_errors':summary['delivery_errors'],
                         'scope':msg('server.236bd402697b'),
                         'definitions':{'cases':msg('server.fe329dd0d968'),
                                        'ready':msg('server.da01e1817252'),
                                        'review':msg('server.799f04234e43'),
                                        'results':msg('server.c8b5aa700934'),
                                        'runs':msg('server.fe69b0e42f8d'),
                                        'delivery_errors':msg('server.bc2b5fd3566e')}})
