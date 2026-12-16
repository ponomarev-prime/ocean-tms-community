import io
import json
import logging
import uuid
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from django.http import HttpResponse
from django.test import RequestFactory, override_settings
from tms.observability import (SafeJSONFormatter, RequestLog, context, emit,
    publish_context, task_started, task_finished, task_failed)

CANARY = 'synthetic-sensitive-canary-DoNotLog'

@pytest.fixture
def logs():
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(SafeJSONFormatter())
    root = logging.getLogger()
    root.addHandler(handler)
    try:
        yield stream
    finally:
        root.removeHandler(handler)

def records(logs):
    value = logs.getvalue()
    assert CANARY not in value
    return [json.loads(line) for line in value.splitlines()]

def test_closed_schema_does_not_format_message_arguments_or_exception(logs):
    class Explosive:
        def __str__(self):
            raise AssertionError('Log formatter must not stringify arbitrary objects')
    try:
        raise ValueError(CANARY)
    except ValueError:
        logger = logging.getLogger('observability-isolated')
        logger.propagate = False
        handler = logging.StreamHandler(logs)
        handler.setFormatter(SafeJSONFormatter())
        logger.addHandler(handler)
        logger.exception('%s %s', CANARY, Explosive(),
            extra={'password': CANARY, 'authorization': CANARY, 'request': {'body': CANARY},
                   'task_name': CANARY, 'request_id': CANARY, 'duration_ms': float('nan')})
        logger.removeHandler(handler)
    row = records(logs)[-1]
    assert row['error_type'] == 'ValueError'
    assert set(row) == {'timestamp','level','service','event','logger','error_type'}

@pytest.mark.parametrize('method,status', [('GET',200),('POST',400),('DELETE',403),('PATCH',500)])
def test_request_correlation_and_no_user_data(logs, method, status):
    request = RequestFactory().generic(method, '/private/'+CANARY+'?token='+CANARY,
        data=CANARY, HTTP_AUTHORIZATION='Bearer '+CANARY, HTTP_COOKIE=CANARY,
        HTTP_X_REQUEST_ID=CANARY)
    response = RequestLog(lambda req: HttpResponse(status=status))(request)
    rid = response['X-Request-ID']
    assert uuid.UUID(rid).hex == rid
    row = records(logs)[-1]
    assert row['request_id'] == rid and row['status'] == status and row['method'] == method
    assert context.get() == {}
    response2 = RequestLog(lambda req: HttpResponse())(request)
    assert response2['X-Request-ID'] != rid

def test_exception_path_restores_context(logs):
    def fail(request): raise RuntimeError(CANARY)
    with pytest.raises(RuntimeError):
        RequestLog(fail)(RequestFactory().get('/'))
    assert context.get() == {}
    assert records(logs)[-1]['status'] == 500

def test_task_headers_nested_context_and_failure(logs):
    rid = uuid.uuid4().hex
    token = context.set({'request_id': rid})
    try:
        headers = {}
        publish_context(headers=headers, body={'password': CANARY})
        assert headers == {'atlas_request_id': rid}
        outer = SimpleNamespace(name='tms.tasks.reconcile',request=SimpleNamespace(headers=headers))
        inner = SimpleNamespace(name='tms.tasks.process_import',request=SimpleNamespace(headers={}))
        first, second = str(uuid.uuid4()), str(uuid.uuid4())
        task_started(sender=outer,task_id=first,args=[CANARY])
        task_started(sender=inner,task_id=second)
        task_failed(sender=inner,exception=ValueError(CANARY))
        task_finished(sender=inner,state='FAILURE',retval=CANARY)
        assert context.get()['task_id'] == first
        task_finished(sender=outer,state='SUCCESS')
        assert context.get() == {'request_id': rid}
        rows = records(logs)
        assert all(x['request_id'] == rid for x in rows)
        assert next(x for x in rows if x['event']=='task.failed')['task_id'] == second
    finally:
        context.reset(token)

def test_invalid_job_header_is_not_logged(logs):
    task = SimpleNamespace(name=CANARY,request=SimpleNamespace(headers={'atlas_request_id':CANARY}))
    task_started(sender=task,task_id=CANARY)
    task_finished(sender=task,state=CANARY)
    assert all('task_id' not in x and 'task_name' not in x for x in records(logs))

def test_broker_failure_is_diagnostic_without_args(logs):
    from tms.tasks import enqueue
    task = Mock(name='task')
    task.name = 'tms.tasks.process_import'
    task.delay.side_effect = ConnectionError(CANARY)
    assert enqueue(task, CANARY) is False
    row = records(logs)[-1]
    assert row['event']=='queue.publish_failed' and row['error_type']=='ConnectionError'

def test_reconciliation_disabled_for_pilot_without_database_access():
    from tms.tasks import reconcile
    with override_settings(TMS_RECONCILE_ENABLED=False):
        reconcile.run()

def test_actual_celery_eager_signal_lifecycle(logs):
    from tms.tasks import reconcile
    with override_settings(TMS_RECONCILE_ENABLED=False):
        result = reconcile.apply()
    assert result.successful() and context.get()=={}
    rows=records(logs)
    assert any(x['event']=='task.started' and x['task_id']==result.id for x in rows)
    assert any(x['event']=='task.finished' and x['state']=='SUCCESS' for x in rows)

def test_django_access_denied_request_is_safe(client, logs):
    response=client.get('/api/v1/projects/?token='+CANARY,HTTP_AUTHORIZATION='Bearer '+CANARY)
    assert response.status_code == 403
    assert any(x['event']=='http.completed' and x['request_id']==response['X-Request-ID'] for x in records(logs))

def test_wrong_extra_types_do_not_break_logging(logs):
    emit(['untrusted'], method={}, task_name=[], state={}, request_id={}, duration_ms=float('inf'))
    row=records(logs)[-1]
    assert row['event']=='runtime.log'
    assert not set(row)&{'method','task_name','state','request_id','duration_ms'}

def test_job_id_is_separate_from_task_id(logs):
    task=SimpleNamespace(name='tms.tasks.process_import',request=SimpleNamespace(headers={}))
    job_id, task_id=str(uuid.uuid4()), str(uuid.uuid4())
    task_started(sender=task,task_id=task_id,args=[job_id,CANARY])
    task_finished(sender=task,state='SUCCESS')
    assert all(x['job_id']==job_id and x['task_id']==task_id for x in records(logs))
