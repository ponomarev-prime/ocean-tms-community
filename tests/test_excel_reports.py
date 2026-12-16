"""Real database + OOXML contract tests for historical Excel run reports."""
import json
from io import BytesIO
from zipfile import ZipFile
from xml.etree import ElementTree as ET
import pytest
from django.core.files.base import ContentFile
from django.utils import timezone
from tms.models import Run, Execution, ExportJob, Project, Component, Attachment
from tms.run_reports import write_report, report_options
from tms.xlsx import Workbook

NS={'s':'http://schemas.openxmlformats.org/spreadsheetml/2006/main'}


def workbook_rows(path):
    with ZipFile(path) as z:
        for name in z.namelist():
            if name.endswith('.xml') or name.endswith('.rels'):ET.fromstring(z.read(name))
        sheets=ET.fromstring(z.read('xl/workbook.xml')).find('s:sheets',NS)
        result={}
        for i,sheet in enumerate(sheets,1):
            root=ET.fromstring(z.read(f'xl/worksheets/sheet{i}.xml'))
            assert root.find('s:sheetViews/s:sheetView/s:pane',NS).get('state')=='frozen'
            assert root.find('s:autoFilter',NS) is not None
            assert not root.findall('.//s:f',NS)
            rows=[]
            for row in root.findall('s:sheetData/s:row',NS):
                rows.append([''.join(c.itertext()) for c in row])
            result[sheet.get('name')]=rows
        return result


def generate(world,tmp_path,options=None):
    job=ExportJob.objects.create(project=world.project,author=world.users['viewer'],format='xlsx',options=report_options(world.project,options or {'scope':'all'}))
    path=tmp_path/'report.xlsx'
    write_report(job,path)
    return job,path,workbook_rows(path)


def test_excel_preserves_each_observed_environment(world,execution,tmp_path):
    ex=Execution.objects.get(pk=execution['id'])
    ex.run.metadata={'campaign':{'baseline':{'ui':{'ref':'RC08'}}}};ex.run.save()
    ex.results={'open':{'status':'PASSED','environment_revision':1,'environment':{'components':{'ui':{'ref':'RC08'}}}},
                'open-check':{'status':'FAILED','actual':'Observed failure','environment_revision':2,'environment':{'components':{'ui':{'ref':'RC09'}}}}};ex.save()
    _,_,rows=generate(world,tmp_path)
    assert len(rows['Версии'])==3
    assert rows['Версии'][1][4]=='1' and rows['Версии'][1][8]=='Совпадает'
    assert rows['Версии'][2][4]=='2' and rows['Версии'][2][8]=='Расхождение'
    assert 'RC08' in rows['Версии'][1][7] and 'RC09' in rows['Версии'][2][7]
    assert ['Попытки','1'] in rows['Сводка']


def test_all_runs_exports_more_than_dashboard_window_and_keeps_retries(world,tmp_path):
    for i in range(23):
        run=Run.objects.create(project=world.project,author=world.users['owner'],name=f'run-{i}')
        for attempt,status in [(1,'FAILED'),(2,'PASSED')]:
            Execution.objects.create(run=run,attempt=attempt,status=status,snapshot={'key':'SAME','title':'Historical','steps':[]})
    _,_,rows=generate(world,tmp_path)
    assert len(rows['Прогоны'])==24
    assert len(rows['Тесты'])==47
    assert {r[4] for r in rows['Тесты'][1:]}=={'1','2'}
    assert all(r[5:9]==['2','1','1','0'] for r in rows['Прогоны'][1:])


def test_version_sheet_uses_snapshot_order_names_and_preserves_ids(world,execution,tmp_path):
    ex=Execution.objects.get(pk=execution['id'])
    ex.run.metadata={'campaign':{'baseline':{'ui':{'ref':'RC08'}},'component_names':{'ui':'Store UI at code freeze'}}}
    ex.run.save()
    ex.snapshot['steps']=[{'id':'z-first','action':'Open topology'}, {'id':'a-second','action':'Check device'}]
    ex.results={sid:{'status':'PASSED','environment_revision':revision,'environment':{'components':{'ui':{'ref':'RC08'}}}}
                for sid,revision in [('a-second',2),('z-first',1)]}
    ex.save()
    _,_,rows=generate(world,tmp_path)
    versions=rows['Версии'][1:]
    assert [r[3] for r in versions]==['1. Open topology','2. Check device']
    assert [r[4] for r in versions]==['1','2']
    assert all(r[5]=='Store UI at code freeze' and r[11]=='ui' for r in versions)
    assert [r[10] for r in versions]==['z-first','a-second']


def test_snapshot_steps_actors_metadata_and_formula_safety(world,run,execution,tmp_path):
    ex=Execution.objects.get(id=execution['id'])
    component=Component.objects.create(project=world.project,name='SNMP')
    ex.snapshot.update(title='=HYPERLINK("https://invalid.test")',components=[str(component.id)],goal='Historical goal',version=7)
    ex.results={'open':{'status':'PASSED','actor':world.users['editor'].id,'at':'2026-10-25T12:00:00+00:00'},'open-check':{'status':'FAILED','actual':'Wrong target\x0b','actor':world.users['owner'].id},'auto-extra':{'status':'ERROR','error':'Trace'}}
    ex.status='FAILED';ex.raw={'setup':'passed','teardown':'error','pytest_outcome':'xpassed','token':'NEVER-EXPORT-THIS'};ex.save()
    r=ex.run;r.metadata={'versions':{'backend':'1.2.3'},'password':'HIDDEN-PASSWORD'};r.environment={'name':'stand'};r.save()
    ex.version.title='Changed library title';ex.version.save()
    _,path,rows=generate(world,tmp_path)
    assert len(rows['Шаги'])==6
    assert rows['Тесты'][1][1].startswith('=HYPERLINK')
    assert rows['Тесты'][1][2]=='SNMP'
    assert rows['Тесты'][1][5]=='7'
    assert rows['Шаги'][1][7]=='pytest-editor'
    assert rows['Шаги'][2][6]=='Wrong target'
    assert rows['Шаги'][3][5]=='Не выполнен'
    assert rows['Шаги'][-1][2]=='Технический'
    with ZipFile(path) as z:
        content=b''.join(z.read(n) for n in z.namelist()).decode()
    assert 'NEVER-EXPORT-THIS' not in content and 'HIDDEN-PASSWORD' not in content
    assert '1.2.3' in content and 'xpassed' in content and 'Changed library title' not in content


def test_preview_latest_is_pinned_and_all_has_cutoff(world,run):
    client=world.clients['viewer']
    preview=client.get('/api/v1/exports/preview/',{'project':str(world.project.id),'scope':'latest'})
    assert preview.status_code==200,preview.data
    assert preview.data['runs']==1 and preview.data['steps']==4 and preview.data['latest_id']==run['id']
    response=client.post('/api/v1/exports/',{'project':str(world.project.id),'format':'xlsx','options':{'run':preview.data['latest_id']}},format='json')
    assert response.status_code==202,response.data
    assert response.data['options']['run']==run['id']
    newer=Run.objects.create(project=world.project,author=world.users['owner'],name='Newer')
    from tms.run_reports import report_runs
    assert list(report_runs(world.project,response.data['options']).values_list('id',flat=True))==[Run.objects.get(id=run['id']).id]
    assert newer.created_at>timezone.datetime.fromisoformat(response.data['options']['cutoff'])


def test_permissions_and_download_rechecked(world,run,tmp_path):
    foreign=Project.objects.create(key='FORBIDDEN',name='Private')
    r=Run.objects.create(project=foreign,author=world.users['outsider'],name='Secret run')
    viewer=world.clients['viewer']
    assert viewer.get('/api/v1/exports/preview/',{'project':str(foreign.id),'scope':'all'}).status_code==403
    assert viewer.post('/api/v1/exports/',{'project':str(world.project.id),'format':'xlsx','options':{'run':str(r.id)}},format='json').status_code==400
    job,path,_=generate(world,tmp_path)
    job.file.save('synthetic.xlsx',ContentFile(path.read_bytes()));job.state='completed';job.save()
    url=f'/api/v1/exports/{job.id}/download/'
    assert world.clients['outsider'].get(url).status_code==404
    response=viewer.get(url);assert response.status_code==200
    assert response['Content-Type']=='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet'
    assert b''.join(response.streaming_content).startswith(b'PK')
    world.project.members.filter(user=world.users['viewer']).delete()
    assert viewer.get(url).status_code==404


@pytest.mark.parametrize('options',[[],{'scope':'unknown'},{'run':'bad-uuid'},{'scope':'all','run':'bad-uuid'},{'cutoff':'1900-01-01'}])
def test_invalid_export_options(world,options):
    r=world.clients['owner'].post('/api/v1/exports/',{'project':str(world.project.id),'format':'xlsx','options':options},format='json')
    assert r.status_code==400,r.data


def test_empty_and_large_project_warning(world):
    c=world.clients['viewer'];q={'project':str(world.project.id),'scope':'all'}
    assert c.get('/api/v1/exports/preview/',q).data['runs']==0
    latest=c.get('/api/v1/exports/preview/',{**q,'scope':'latest'})
    assert latest.status_code==200 and latest.data['runs']==0
    assert c.post('/api/v1/exports/',{'project':str(world.project.id),'format':'xlsx','options':{'scope':'latest'}},format='json').status_code==400
    Run.objects.bulk_create([Run(project=world.project,author=world.users['owner'],name=f'Synthetic {i}') for i in range(100)])
    estimate=c.get('/api/v1/exports/preview/',q)
    assert estimate.data['large'] is True and estimate.data['runs']==100


def test_large_cells_and_row_overflow_preserve_content(world,run,execution,tmp_path):
    ex=Execution.objects.get(id=execution['id']);ex.snapshot['goal']='Long detail '*4000;ex.save()
    _,_,rows=generate(world,tmp_path)
    assert 'Длинные тексты' in rows
    assert ''.join(row[2] for row in rows['Длинные тексты'][1:])==ex.snapshot['goal']
    path=tmp_path/'split.xlsx'
    with Workbook(path,row_limit=3) as book:book.sheet('Rows',['Name'],([f'row-{i}'] for i in range(5)))
    split=workbook_rows(path)
    assert list(split)==['Rows','Rows 2','Rows 3']
    assert [r[0] for sheet in split.values() for r in sheet[1:]]==[f'row-{i}' for i in range(5)]


def test_auto_parameters_and_unmapped_steps_do_not_pass_manual_steps(world,run,execution,tmp_path):
    ex=Execution.objects.get(id=execution['id'])
    ex.snapshot.pop('parameters',None)
    ex.raw={'parameters':{'count':0,'enabled':False},'steps':[{'step_id':'unmapped','name':'HTTP request','status':'passed','actual':'200'}]}
    ex.save()
    _,_,rows=generate(world,tmp_path)
    assert json.loads(rows['Тесты'][1][11])=={'count':0,'enabled':False}
    assert all(r[5]=='Не выполнен' for r in rows['Шаги'][1:5])
    assert rows['Шаги'][5][2:4]==['Технический','HTTP request']
    assert rows['Шаги'][5][5:7]==['Успешен','200']
    assert any(r[2].endswith('/ count') and r[3]=='0' for r in rows['Метаданные'])


def test_run_and_evidence_links_use_authenticated_tms_routes(world,run,execution,tmp_path):
    a=Attachment.objects.create(project=world.project,execution_id=execution['id'],step_id='open',name='Synthetic proof.txt',sha256='a'*64,size=4,author=world.users['editor'])
    a.file.save('proof.txt',ContentFile(b'test'))
    _,path,rows=generate(world,tmp_path)
    assert rows['Вложения'][1][1:4]==['open','Synthetic proof.txt','4']
    with ZipFile(path) as z:
        run_rels=ET.fromstring(z.read('xl/worksheets/_rels/sheet1.xml.rels'))
        evidence_rels=ET.fromstring(z.read('xl/worksheets/_rels/sheet5.xml.rels'))
    assert 'run='+run['id'] in run_rels[0].get('Target')
    assert evidence_rels[0].get('Target').endswith(f'/api/v1/attachments/{a.id}/download/')
    assert world.clients['outsider'].get(f'/api/v1/attachments/{a.id}/download/').status_code==404
