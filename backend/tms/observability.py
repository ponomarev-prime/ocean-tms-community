"""Closed-schema operational logs. Never format arbitrary messages or exceptions."""
import contextvars
import json
import logging
import os
import re
import time
import uuid
from datetime import datetime, timezone

context = contextvars.ContextVar('atlas_log_context', default={})
EVENTS = {'http.completed', 'task.started', 'task.finished', 'task.failed',
          'queue.publish_failed', 'import.completed', 'import.failed',
          'reconcile.failed', 'catalog.failed', 'export.failed', 'runtime.log'}
TASKS = {'tms.tasks.process_import', 'tms.tasks.reconcile',
         'tms.tasks.reconcile_connection', 'tms.tasks.deliver_notifications',
         'tms.source_catalog.scan_source', 'tms.exporting.generate_export'}
ID_FIELDS = {'request_id', 'task_id', 'job_id', 'project_id', 'run_id'}
ID = re.compile(r'(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})\Z')


def error_kind(exc):
    # Names/messages of custom exception classes can themselves contain data.
    for cls in (TimeoutError, ConnectionError, PermissionError, ValueError,
                TypeError, KeyError, OSError):
        if isinstance(exc, cls):
            return cls.__name__
    return 'Exception'


class SafeJSONFormatter(logging.Formatter):
    def format(self, record):
        service = os.getenv('TMS_SERVICE', 'app')
        if service not in {'app', 'web', 'worker', 'scheduler', 'migration'}:
            service = 'app'
        data = {'timestamp': datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                'level': logging.getLevelName(record.levelno) if record.levelno in (10,20,30,40,50) else 'INFO',
                'service': service,
                'event': record.__dict__.get('event') if isinstance(record.__dict__.get('event'), str) and record.__dict__.get('event') in EVENTS else 'runtime.log'}
        group = record.name.split('.')[0]
        data['logger'] = group if group in {'atlas', 'django', 'celery', 'gunicorn'} else 'library'
        fields = {**context.get(), **record.__dict__}
        for key in ID_FIELDS:
            value = fields.get(key)
            if isinstance(value, str) and ID.fullmatch(value):
                data[key] = value
        for key in ('status', 'duration_ms'):
            value = fields.get(key)
            if type(value) in (int, float) and 0 <= value <= 1_000_000_000:
                data[key] = round(value, 3)
        if isinstance(fields.get('method'), str) and fields.get('method') in {'GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS','OTHER'}:
            data['method'] = fields['method']
        if isinstance(fields.get('task_name'), str) and fields.get('task_name') in TASKS:
            data['task_name'] = fields['task_name']
        if isinstance(fields.get('state'), str) and fields.get('state') in {'SUCCESS','FAILURE','RETRY','REVOKED','IGNORED','completed','error'}:
            data['state'] = fields['state']
        if record.exc_info:
            data['error_type'] = error_kind(record.exc_info[1])
        # Do not call getMessage(), formatException(), repr() or serialize extra.
        return json.dumps(data, ensure_ascii=True, allow_nan=False, separators=(',', ':'))


def logging_config():
    return {'version': 1, 'disable_existing_loggers': False,
            'formatters': {'safe': {'()': SafeJSONFormatter}},
            'handlers': {'console': {'class': 'logging.StreamHandler', 'formatter': 'safe'}},
            'root': {'handlers': ['console'], 'level': 'INFO'},
            'loggers': {name: {'handlers': [], 'level': 'INFO', 'propagate': True}
                        for name in ('django','django.request','django.server','celery','celery.task',
                                     'celery.redirected','gunicorn.error','gunicorn.access')}}


def emit(event, *, exception=None, **fields):
    logging.getLogger('atlas').log(logging.ERROR if exception else logging.INFO, '',
        extra={'event': event, **fields},
        exc_info=(type(exception), exception, exception.__traceback__) if exception else None)


class RequestLog:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        request_id = uuid.uuid4().hex  # Never trust caller-supplied IDs.
        token = context.set({'request_id': request_id})
        started = time.monotonic()
        status = 500
        try:
            response = self.get_response(request)
            status = response.status_code
            response['X-Request-ID'] = request_id
            return response
        finally:
            method = request.method if request.method in {'GET','HEAD','POST','PUT','PATCH','DELETE','OPTIONS'} else 'OTHER'
            emit('http.completed', status=status, method=method,
                 duration_ms=(time.monotonic()-started)*1000)
            context.reset(token)


# Celery signal handlers must not import models during Django initialization.
def configure_worker_logging(**kwargs):
    from logging.config import dictConfig
    dictConfig(logging_config())
    logging.captureWarnings(True)


def publish_context(headers=None, **kwargs):
    if headers is not None:
        value = context.get().get('request_id')
        if isinstance(value, str) and ID.fullmatch(value):
            headers['atlas_request_id'] = value


def task_started(sender=None, task_id=None, args=None, **kwargs):
    request = sender.request
    headers = request.headers or {}
    value = headers.get('atlas_request_id') or context.get().get('request_id')
    fields = {'task_id': task_id, 'task_name': sender.name}
    if isinstance(value, str) and ID.fullmatch(value):
        fields['request_id'] = value
    if sender.name in {'tms.tasks.process_import','tms.source_catalog.scan_source','tms.exporting.generate_export'} and args and isinstance(args[0], str) and ID.fullmatch(args[0]):
        fields['job_id'] = args[0]
    request._atlas_log_token = context.set(fields)
    request._atlas_log_started = time.monotonic()
    emit('task.started', task_name=sender.name)


def task_finished(sender=None, state=None, **kwargs):
    request = sender.request
    try:
        emit('task.finished', task_name=sender.name, state=state,
             duration_ms=(time.monotonic()-getattr(request, '_atlas_log_started', time.monotonic()))*1000)
    finally:
        token = getattr(request, '_atlas_log_token', None)
        if token is not None:
            context.reset(token)
            del request._atlas_log_token


def task_failed(sender=None, exception=None, **kwargs):
    emit('task.failed', task_name=sender.name, exception=exception)


def install_celery_logging():
    from celery import signals
    for signal, handler in ((signals.setup_logging, configure_worker_logging),
                            (signals.before_task_publish, publish_context),
                            (signals.task_prerun, task_started),
                            (signals.task_postrun, task_finished),
                            (signals.task_failure, task_failed)):
        signal.connect(handler, weak=False)
