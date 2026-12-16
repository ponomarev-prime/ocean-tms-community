"""GitLab transport is synthetic; database, storage and importer are real."""
import hashlib
import json
import shutil
import zipfile
from datetime import timedelta
from unittest.mock import patch

import pytest
from django.core.files import File
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db.models.fields.files import FieldFile
from django.utils import timezone

from tms.bundles import file_hash
from tms.gitlab import encrypt
from tms.models import Attachment, Connection, Credential, Execution, ImportJob, Notification, Run
from tms.tasks import process_import, reconcile, reconcile_connection


@pytest.fixture
def connection(world):
    credential = Credential.objects.create(owner=world.users['owner'], name='Synthetic GitLab',
        base_url='https://gitlab.example.com', ciphertext=encrypt('synthetic-test-only'))
    return Connection.objects.create(project=world.project, credential=credential, remote_project=90002,
        consent_by=world.users['owner'], webhook_hash='synthetic', job_names=['nightly:python'], branches=['main'])


def bundle(tmp_path, result_id='attempt-1', attachment=True):
    raw = json.dumps([{'id': result_id, 'automation_id': 'stable-test', 'nodeid': 'test_api.py::test_read',
        'status': 'failed', 'phases': [{'phase': 'call', 'outcome': 'failed', 'error': 'expected 200, got 503'}],
        'duration': 1.25, 'parameters': {}, 'steps': []}]).encode()
    files = {'results.json': raw}
    if attachment:
        files['evidence/response.txt'] = b'synthetic response 503'
    manifest = {'schema': 1, 'run': {'id': 'logical-ci-run', 'sha': 'a'*40,
        'planned': [{'nodeid': 'test_api.py::test_read'}]}, 'results': 'results.json',
        'files': [{'path': name, 'size': len(data), 'sha256': hashlib.sha256(data).hexdigest(),
            **({'kind': 'attachment', 'result_id': result_id} if name.startswith('evidence/') else {})}
            for name, data in files.items()]}
    path = tmp_path / (result_id+'.zip')
    with zipfile.ZipFile(path, 'w') as archive:
        archive.writestr('nightly-results/atlas-import/tms-manifest.json', json.dumps(manifest))
        for name, data in files.items():
            archive.writestr('nightly-results/atlas-import/'+name, data)
    return path


def job_for(world, connection, remote=11):
    return ImportJob.objects.create(project=world.project, author=world.users['owner'], connection=connection, remote_job=remote)


def transport(client, path, remote=11):
    client.json.return_value = {'id': remote, 'pipeline': {'id': 10}, 'status': 'failed',
        'name': 'nightly:python', 'ref': 'main', 'commit': {'id': 'a'*40},
        'started_at': '2026-10-20T10:00:00Z', 'finished_at': '2026-10-20T10:01:00Z',
        'web_url': 'https://gitlab.example/group/tests/-/jobs/'+str(remote)}
    def download(endpoint, target, limit=None):
        shutil.copyfile(path, target)
        return file_hash(target)
    client.download.side_effect = download


def test_gitlab_results_evidence_redelivery_retry_and_permissions(world, connection, tmp_path):
    job = job_for(world, connection)
    with patch('tms.tasks.GitLab') as factory:
        transport(factory.return_value, bundle(tmp_path))
        process_import(str(job.id))
        job.refresh_from_db()
        assert job.state == 'completed' and job.run.state == 'completed'
        first = job.run.executions.get()
        assert first.status == 'FAILED' and first.results == {} and first.version_id is None
        assert first.raw['phases'][0]['error'] == 'expected 200, got 503'
        assert job.metadata['started_at'] == '2026-10-20T10:00:00Z'
        assert job.checksum == file_hash(job.source.path)
        failures = Notification.objects.count()
        job.state = 'queued'; job.save()
        process_import(str(job.id))
        assert Execution.objects.count() == 1 and Attachment.objects.count() == 1
        assert Notification.objects.count() == failures
        second_job = job_for(world, connection, 12)
        transport(factory.return_value, bundle(tmp_path, 'attempt-2'), 12)
        process_import(str(second_job.id))
        assert Run.objects.count() == 1
        assert list(Execution.objects.order_by('attempt').values_list('attempt', flat=True)) == [1, 2]
    response = world.clients['owner'].get(f'/api/v1/runs/{job.run_id}/')
    result = response.json()
    assert len(result['imports']) == 2 and result['imports'][0]['has_source']
    assert b'synthetic-test-only' not in response.content
    assert world.clients['outsider'].get(f'/api/v1/imports/{job.id}/download/').status_code == 404
    downloaded = world.clients['owner'].get(f'/api/v1/imports/{job.id}/download/')
    assert hashlib.sha256(b''.join(downloaded.streaming_content)).hexdigest() == job.checksum


def test_attachment_failure_keeps_import_incomplete_and_retry_recovers(world, connection, tmp_path):
    job = job_for(world, connection)
    original = FieldFile.save
    def fail_attachment(field, *args, **kwargs):
        if isinstance(field.instance, Attachment):
            assert ImportJob.objects.get(pk=job.id).state == 'running'
            raise OSError('synthetic disk failure')
        return original(field, *args, **kwargs)
    with patch('tms.tasks.GitLab') as factory:
        transport(factory.return_value, bundle(tmp_path))
        with patch.object(FieldFile, 'save', fail_attachment):
            process_import(str(job.id))
        job.refresh_from_db()
        assert job.state == 'error' and job.run.executions.count() == 1
        assert Attachment.objects.count() == 0
        job.state = 'queued'; job.save()
        process_import(str(job.id))
    job.refresh_from_db()
    assert job.state == 'completed' and Execution.objects.count() == 1
    assert Attachment.objects.count() == 1


def test_api_accepts_upload_during_broker_outage_and_manual_retry_resets_budget(world, tmp_path, django_capture_on_commit_callbacks):
    path = bundle(tmp_path)
    with patch('tms.tasks.process_import.delay', side_effect=ConnectionError('broker down')):
        with django_capture_on_commit_callbacks(execute=True):
            response = world.clients['owner'].post('/api/v1/imports/', {
                'project': str(world.project.id), 'file': SimpleUploadedFile('ci.zip', path.read_bytes())})
        assert response.status_code == 202
        job = ImportJob.objects.get(pk=response.data['id'])
        assert job.state == 'queued' and job.source
        job.state = 'error'; job.attempts = 5; job.save()
        with django_capture_on_commit_callbacks(execute=True):
            response = world.clients['owner'].post(f'/api/v1/imports/{job.id}/retry/')
        assert response.status_code == 200
    job.refresh_from_db()
    assert job.state == 'queued' and job.attempts == 0
    with patch('tms.tasks.process_import.delay') as dispatch, patch('tms.tasks.reconcile_connection.delay'):
        reconcile()
        dispatch.assert_called_once_with(str(job.id))


def test_old_failed_delivery_is_retried_outside_gitlab_cursor_window(world, connection):
    old = job_for(world, connection)
    fresh = job_for(world, connection, 12)
    exhausted = job_for(world, connection, 13)
    ImportJob.objects.filter(pk=old.id).update(state='error', attempts=2, updated_at=timezone.now()-timedelta(days=4))
    ImportJob.objects.filter(pk=fresh.id).update(state='error', attempts=2)
    ImportJob.objects.filter(pk=exhausted.id).update(state='error', attempts=5, updated_at=timezone.now()-timedelta(days=4))
    with patch('tms.tasks.process_import.delay') as dispatch, patch('tms.tasks.reconcile_connection.delay'):
        reconcile()
        dispatch.assert_called_once_with(str(old.id))


def test_revoked_connection_does_not_consume_pending_delivery(world, connection):
    job = job_for(world, connection)
    connection.enabled = False; connection.save()
    with patch('tms.tasks.GitLab') as factory:
        process_import(str(job.id))
        factory.assert_not_called()
    job.refresh_from_db()
    assert job.state == 'queued' and job.attempts == 0


def test_finished_job_in_waiting_pipeline_and_missed_webhook(world, connection):
    def remote(path):
        if '/pipelines?' in path:
            return [{'id': 10, 'ref': 'main', 'status': 'manual'}]
        return [{'id': 11, 'name': 'nightly:python', 'status': 'failed'},
                {'id': 12, 'name': 'nightly:python', 'status': 'running'}]
    with patch('tms.tasks.GitLab') as factory, patch('tms.tasks.process_import.delay', side_effect=ConnectionError('offline')):
        factory.return_value.json.side_effect = remote
        reconcile_connection(str(connection.id))
        reconcile_connection(str(connection.id))
    assert ImportJob.objects.count() == 1
    job = ImportJob.objects.get()
    assert job.remote_job == 11 and job.state == 'queued'
    with patch('tms.tasks.process_import.delay') as dispatch, patch('tms.tasks.reconcile_connection.delay'):
        reconcile()
        dispatch.assert_called_once_with(str(job.id))


def test_polling_respects_error_backoff(world, connection):
    job = job_for(world, connection)
    job.state = 'error'; job.attempts = 1; job.save()
    def remote(path):
        if '/pipelines?' in path:
            return [{'id': 10, 'ref': 'main', 'status': 'failed'}]
        return [{'id': job.remote_job, 'name': 'nightly:python', 'status': 'failed'}]
    with patch('tms.tasks.GitLab') as factory, patch('tms.tasks.process_import.delay') as dispatch:
        factory.return_value.json.side_effect = remote
        reconcile_connection(str(connection.id))
        dispatch.assert_not_called()
        ImportJob.objects.filter(pk=job.pk).update(updated_at=timezone.now()-timedelta(minutes=11))
        reconcile_connection(str(connection.id))
        dispatch.assert_called_once_with(str(job.id))


def test_legacy_titles_and_source_statuses_are_not_invented(world, connection, tmp_path):
    path = tmp_path/'legacy.zip'
    data = {'pipeline_id': '10', 'job_id': '11', 'test_revision': 'b'*40, 'suites': [
        {'name': 'core', 'cases': [{'nodeid': 'old.py::test_read', 'title': 'Read the topology',
          'status': 'FAIL', 'seconds': 2, 'reason': 'Expected 200, got 503'}]}]}
    with zipfile.ZipFile(path, 'w') as z:
        z.writestr('nightly-results/run.json', json.dumps(data))
    job = job_for(world, connection)
    with patch('tms.tasks.GitLab') as factory:
        transport(factory.return_value, path)
        process_import(str(job.id))
    job.refresh_from_db()
    ex = job.run.executions.get()
    assert ex.snapshot['title'] == 'Read the topology' and ex.snapshot['unmatched']
    assert ex.raw['raw']['reason'] == 'Expected 200, got 503'
    assert ex.status == 'FAILED' and ex.results == {} and not ex.version_id
    assert job.run.metadata['tests_sha'] == 'b'*40
    assert job.metadata['sha'] == 'a'*40  # controller and test revision can differ
    assert job.metadata['evidence_complete'] == 'legacy_artifact_only'
