"""Repeatable API benchmark in a disposable database, with explicit measurement limits."""
import concurrent.futures,json,os,time
from django.conf import settings
from django.core.management.base import BaseCommand,CommandError
from django.contrib.auth import get_user_model
from django.db import close_old_connections
from rest_framework.test import APIClient
from tms.models import Project,Membership,Case,CaseVersion,Run,Execution

class Command(BaseCommand):
    def add_arguments(self,p):
        p.add_argument('--cases',type=int,default=20000);p.add_argument('--results',type=int,default=1000000);p.add_argument('--clients',type=int,default=10)
    def handle(self,*args,**o):
        if not settings.DATABASES['default']['NAME'].endswith('_benchmark'):raise CommandError('Use an isolated database ending in _benchmark')
        if Project.objects.exists():raise CommandError('Benchmark database must be empty')
        owner=get_user_model().objects.create_user('benchmark',is_superuser=True)
        p=Project.objects.create(name='Synthetic benchmark',key='BENCH');Membership.objects.create(project=p,user=owner,role='owner')
        cases=Case.objects.bulk_create([Case(project=p,key=f'BENCH-{i}') for i in range(o['cases'])],batch_size=2000)
        payload={'steps':[{'id':'read','action':'Read known OID','expected':'Known value','required':True}]}
        versions=CaseVersion.objects.bulk_create([CaseVersion(case=c,number=1,author=owner,title=f'SNMP case {i}' if i%10==0 else f'UI case {i}',state='approved',payload=payload) for i,c in enumerate(cases)],batch_size=2000)
        run=Run.objects.create(project=p,author=owner,name='Historical synthetic results',kind='auto',state='completed')
        start=time.monotonic()
        for offset in range(0,o['results'],5000):
            Execution.objects.bulk_create([Execution(run=run,case=cases[i%len(cases)],version=versions[i%len(versions)],snapshot=payload,status='PASSED' if i%20 else 'FAILED',automation_id=f'auto-{i%len(cases)}',external_key=str(i),raw={'synthetic':True}) for i in range(offset,min(offset+5000,o['results']))],batch_size=1000)
            if offset%100000==0:self.stdout.write(f'Seeded {min(offset+5000,o["results"])} results')
        manual=Run.objects.create(project=p,author=owner,name='Concurrent editing benchmark')
        ids=[str(Execution.objects.create(run=manual,case=cases[i],version=versions[i],snapshot=payload,assignee=owner).id) for i in range(o['clients'])]
        def client(index):
            close_old_connections();api=APIClient(HTTP_HOST='localhost');api.force_authenticate(owner);listing=[];saving=[];errors=[];revision=1
            for n in range(20):
                t=time.perf_counter();response=api.get(f'/api/v1/versions/?project={p.id}&limit=50&search=SNMP');listing.append((time.perf_counter()-t)*1000)
                if response.status_code!=200:errors.append(response.status_code)
                t=time.perf_counter();response=api.patch(f'/api/v1/executions/{ids[index]}/step/',{'revision':revision,'step_id':'read','status':'PASSED','actual':f'value-{n}'},format='json');saving.append((time.perf_counter()-t)*1000)
                if response.status_code==200:revision=response.data['revision']
                else:errors.append(response.status_code)
            close_old_connections();return listing,saving,errors
        with concurrent.futures.ThreadPoolExecutor(max_workers=o['clients']) as pool:measurements=list(pool.map(client,range(o['clients'])))
        ls=sorted(x for a,_,_ in measurements for x in a);ss=sorted(x for _,b,_ in measurements for x in b);errors=[e for _,_,es in measurements for e in es]
        report={'cases':o['cases'],'historical_results':o['results'],'clients':o['clients'],'requests':len(ls)+len(ss),'list_p95_ms':round(ls[int(len(ls)*.95)-1],2),'save_p95_ms':round(ss[int(len(ss)*.95)-1],2),'errors':errors,'elapsed_seconds':round(time.monotonic()-start,1),'scope':'Django API + PostgreSQL on Docker Desktop. In-process clients omit network, TLS and session authentication; not certification of a 4 vCPU / 8 GB Linux server.'}
        self.stdout.write(json.dumps(report,ensure_ascii=False,indent=2))
        if errors:raise CommandError('Benchmark requests failed')
