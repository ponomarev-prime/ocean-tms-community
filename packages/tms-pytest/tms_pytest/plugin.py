import contextlib
import contextvars
import hashlib
import json
import os
import pathlib
import time
import uuid
import zipfile
import shutil
import subprocess
import pytest
import inspect

_current=contextvars.ContextVar('tms_current',default=None)
_results=[]
_plan=[]
_directory=None
_bindings={}

def pytest_addoption(parser):
    parser.addoption('--tms-output',default=os.environ.get('TMS_OUTPUT',''))
    parser.addoption('--tms-bindings',default='')
    parser.addoption('--atlas-catalog',default='',help='Write Atlas Catalog v1 after collection')
    parser.addoption('--atlas-profile',default='default')
    parser.addoption('--atlas-repository-root',default=os.environ.get('CI_PROJECT_DIR',''))
    parser.addoption('--atlas-complete-catalog',action='store_true',default=False)

def pytest_configure(config):
    global _directory,_bindings,_results,_plan
    _results=[];_plan=[];_bindings={}
    config.addinivalue_line('markers','tms(id): stable automation identifier')
    value=config.getoption('--tms-output')
    _directory=pathlib.Path(value) if value else None
    if _directory:_directory.mkdir(parents=True,exist_ok=True)
    file=config.getoption('--tms-bindings')
    if file:_bindings={b['automation_id']:b for b in json.loads(pathlib.Path(file).read_text())['bindings']}

def auto_id(item):
    marker=item.get_closest_marker('tms')
    return str(marker.args[0]) if marker else item.nodeid


def catalog_identity(item):
    root=pathlib.Path(item.config.getoption('--atlas-repository-root') or item.config.rootpath).resolve()
    path=pathlib.Path(item.path).resolve().relative_to(root).as_posix()
    marker=item.get_closest_marker('tms')
    suffix='::'.join(item.nodeid.split('::')[1:]).split('[',1)[0]
    return (str(marker.args[0]) if marker else path+'::'+suffix),path

def pytest_collection_finish(session):
    global _plan
    _plan=[{'automation_id':auto_id(item),'nodeid':item.nodeid} for item in session.items]
    if _directory:(_directory/('collection-'+os.environ.get('PYTEST_XDIST_WORKER','main')+'.json')).write_text(json.dumps(_plan))
    output=session.config.getoption('--atlas-catalog')
    if output:
        tests={}
        for item in session.items:
            marker=item.get_closest_marker('tms')
            aid,path=catalog_identity(item)
            entry=tests.setdefault(aid,{'automation_id':aid,'nodeid':item.nodeid.split('[',1)[0],
                'path':path,'title':getattr(item,'originalname',None) or item.name,
                'description':inspect.getdoc(getattr(item,'obj',None)) or '',
                'provisional':not bool(marker),'parameters':[],'tags':[]})
            if entry['nodeid']!=item.nodeid.split('[',1)[0]:
                raise pytest.UsageError('Atlas catalog: duplicate automation_id '+aid)
            if getattr(item,'callspec',None):entry['parameters'].append({'id':item.callspec.id,'values':item.callspec.params})
        data={'schema':1,'branch':os.environ.get('CI_COMMIT_REF_NAME',''),
              'commit':os.environ.get('CI_COMMIT_SHA',''),'profile':session.config.getoption('--atlas-profile'),
              'complete':session.config.getoption('--atlas-complete-catalog') and not session.testsfailed and not session.config.option.keyword and not session.config.option.markexpr and not os.environ.get('PYTEST_XDIST_WORKER'),
              'tests':list(tests.values())}
        target=pathlib.Path(output);target.parent.mkdir(parents=True,exist_ok=True)
        target.write_text(json.dumps(data,ensure_ascii=False,default=str),encoding='utf-8')

@pytest.hookimpl(tryfirst=True)
def pytest_runtest_setup(item):
    aid=auto_id(item);binding=_bindings.get(aid,{})
    rec={'id':str(uuid.uuid4()),'automation_id':aid,'catalog_id':catalog_identity(item)[0],'nodeid':item.nodeid,'case_id':binding.get('case_id'),'version_id':binding.get('version_id'),'attempt':int(os.environ.get('TMS_ATTEMPT','1')),'steps':[],'phases':[],'parameters':getattr(getattr(item,'callspec',None),'params',{}),'attachments':[]}
    item._tms_record=rec;_current.set(rec)

@pytest.hookimpl(hookwrapper=True,tryfirst=True)
def pytest_runtest_makereport(item,call):
    outcome=yield
    report=outcome.get_result()
    if not _directory:return
    rec=getattr(item,'_tms_record',None)
    if rec is None:
        pytest_runtest_setup(item);rec=item._tms_record
    strict_xpass=report.when=='call' and report.failed and str(report.longrepr).startswith('[XPASS(strict)]')
    rec['phases'].append({'phase':report.when,'outcome':report.outcome,'duration':report.duration,'wasxfail':getattr(report,'wasxfail',None),'strict_xpass':strict_xpass,'error':str(report.longrepr) if report.failed else ''})
    # Per-test journal survives cancellation before sessionfinish.
    (_directory/(rec['id']+'.json')).write_text(json.dumps(rec,default=str))
    if report.when=='teardown':
        for path in (_directory/'events').glob(rec['id']+'-*.json') if (_directory/'events').exists() else []:
            event=json.loads(path.read_text())
            if event['result_id']!=rec['id'] or event['automation_id']!=rec['automation_id'] or event['attempt']!=rec['attempt']:raise ValueError('Subprocess event identity mismatch')
            rec['steps'].append(event['step'])
        failed=[p for p in rec['phases'] if p['outcome']=='failed']
        rec['status']='error' if any(p['phase']!='call' for p in failed) else 'failed' if failed else 'xfailed' if any(p['wasxfail'] and p['outcome']=='skipped' for p in rec['phases']) else 'xpassed' if any(p['wasxfail'] for p in rec['phases']) else 'skipped' if any(p['outcome']=='skipped' for p in rec['phases']) else 'passed'
        if rec['status']=='failed' and any(p['strict_xpass'] for p in rec['phases']):rec['status']='xpassed'
        rec['duration']=sum(p['duration'] for p in rec['phases'])
        (_directory/(rec['id']+'.json')).write_text(json.dumps(rec,default=str))
        _results.append(rec);_current.set(None)

@contextlib.contextmanager
def step(step_id,title='',expected=''):
    rec=_current.get()
    child=rec is None and os.environ.get('TMS_RESULT_ID')
    if rec is None and not child:raise RuntimeError('tms.step requires an active pytest item or explicit subprocess context')
    event={'step_id':step_id,'title':title,'expected':expected,'start':time.time(),'actual':''}
    if rec is not None:rec['steps'].append(event)
    try:
        yield event
        event['status']='passed'
    except BaseException as exc:
        event['status']='failed' if isinstance(exc,AssertionError) else 'error';event['error']=repr(exc);raise
    finally:
        event['stop']=time.time()
        if child:
            directory=pathlib.Path(os.environ['TMS_EVENT_DIR']);directory.mkdir(parents=True,exist_ok=True)
            data={'result_id':os.environ['TMS_RESULT_ID'],'automation_id':os.environ['TMS_AUTOMATION_ID'],'attempt':int(os.environ['TMS_ATTEMPT']),'step':event}
            target=directory/(data['result_id']+'-'+str(uuid.uuid4())+'.json')
            temp=target.with_suffix('.tmp');temp.write_text(json.dumps(data));temp.replace(target)

def subprocess_env():
    rec=_current.get()
    if rec is None or _directory is None:raise RuntimeError('Subprocess context requires an active TMS recording')
    return {**os.environ,'TMS_RESULT_ID':rec['id'],'TMS_AUTOMATION_ID':rec['automation_id'],'TMS_ATTEMPT':str(rec['attempt']),'TMS_EVENT_DIR':str((_directory/'events').resolve())}

def attach(path,step_id=''):
    rec=_current.get()
    if rec is None or _directory is None:raise RuntimeError('Attachment requires an active TMS recording')
    source=pathlib.Path(path)
    if not source.is_file() or source.is_symlink():raise ValueError('Attachment must be a regular file')
    relative='attachments/'+rec['id']+'/'+str(uuid.uuid4())+source.suffix
    target=_directory/relative;target.parent.mkdir(parents=True,exist_ok=True);shutil.copyfile(source,target)
    rec['attachments'].append({'path':relative,'kind':'attachment','name':source.name,'step_id':step_id,'result_id':rec['id']})

def write_bundle(directory,records,info,filename):
    raw=json.dumps(records,ensure_ascii=False,default=str).encode()
    files=[{'path':'results.json','size':len(raw),'sha256':hashlib.sha256(raw).hexdigest()}]
    for rec in records:
        for item in rec.get('attachments',[]):
            path=directory/item['path']
            with path.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
            files.append({**item,'size':path.stat().st_size,'sha256':digest})
    manifest={'schema':1,'run':info,'results':'results.json','files':files}
    with zipfile.ZipFile(directory/filename,'w',zipfile.ZIP_DEFLATED) as archive:
        archive.writestr('tms-manifest.json',json.dumps(manifest));archive.writestr('results.json',raw)
        for item in files[1:]:archive.write(directory/item['path'],item['path'])

def pytest_sessionfinish(session,exitstatus):
    if not _directory:return
    # Each worker writes a separate bundle; controller merges by run_id and shard.
    worker=os.environ.get('PYTEST_XDIST_WORKER','main')
    info={'id':os.environ.get('TMS_RUN_ID',f'pipeline-{os.environ.get("CI_PIPELINE_ID",uuid.uuid4())}'),'name':os.environ.get('TMS_RUN_NAME','pytest'),'planned':_plan,'exit_code':int(exitstatus),'sha':os.environ.get('CI_COMMIT_SHA',''),'pipeline_id':os.environ.get('CI_PIPELINE_ID',''),'job_id':os.environ.get('CI_JOB_ID',''),'shard':worker}
    write_bundle(_directory,_results,info,f'tms-{worker}.zip')
