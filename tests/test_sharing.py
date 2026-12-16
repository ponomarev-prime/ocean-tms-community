"""Portable versions retain hidden data; foreign approval never grants local review."""
import base64
import copy
import hashlib
import io
import json
import stat
import tarfile
import zipfile

import pytest
from django.core.files.base import ContentFile
from django.core.files.uploadedfile import SimpleUploadedFile
from tms.models import Attachment, Audit, CaseVersion, Component, Membership, Project, ProjectTemplate
from tms.case_templates import defaults
from tms.sharing import archive_segment, case_document, encoded


def recipient(world):
    p = Project.objects.create(key='TARGET', name='Recipient')
    for role in ('owner', 'editor', 'viewer'):
        Membership.objects.create(project=p, user=world.users[role], role=role)
    modules = defaults()
    next(m for m in modules if m['id'] == 'origin')['enabled'] = False
    ProjectTemplate.objects.create(project=p, modules=modules, updated_by=world.users['owner'])
    return p


def load(client, project, data, name='share.json', **extra):
    return client.post('/api/v1/sharing/import/', {'project': str(project.pk), 'file': SimpleUploadedFile(name, data), **extra}, format='multipart')


def apply(client, p, data, name='share.json', structure=True, selected=None):
    preview = load(client, p, data, name)
    assert preview.status_code == 200, preview.data
    return load(client, p, data, name, apply='true', digest=preview.data['digest'], structure=str(structure).lower(), selected=json.dumps(selected if selected is not None else [r['index'] for r in preview.data['rows'] if r['kind'] == 'atlas.case']))


def export(world, scenario, **extra):
    response = world.clients['viewer'].post('/api/v1/sharing/export/', {'project': str(world.project.id), 'version_ids': [scenario['id']], **extra}, format='json')
    assert response.status_code == 200, getattr(response, 'data', '')
    return response


def test_roundtrip_hidden_fields_structure_attachment_and_foreign_version(world, scenario):
    original = CaseVersion.objects.get(pk=scenario['id'])
    original.payload['origin'] = 'Requirement revision A, hidden for recipient'
    original.payload['future_field'] = {'risk': ['unknown field is preserved']}
    original.save()
    root = Component.objects.create(project=world.project, name='store_ui')
    leaf = Component.objects.create(project=world.project, name='snapshots', parent=root)
    original.components.add(leaf)
    data = b'synthetic proof'
    Attachment.objects.create(project=world.project, version=original, step_id='open-check', name='proof.txt', file=ContentFile(data, name='proof.txt'), size=len(data), sha256=hashlib.sha256(data).hexdigest(), author=world.users['owner'])
    response = export(world, scenario, structure=True)
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert archive.namelist() == [f'store_ui/snapshots/{original.case.key}-v1.json']
        doc = json.loads(archive.read(archive.namelist()[0]))
    assert doc['case']['payload'] == original.payload
    assert doc['case']['version']['state'] == 'approved'
    target = recipient(world)
    preview = load(world.clients['owner'], target, response.content, 'share.zip')
    assert preview.status_code == 200
    assert CaseVersion.objects.filter(case__project=target).count() == 0
    result = apply(world.clients['owner'], target, response.content, 'share.zip')
    assert result.status_code == 200, result.data
    imported = CaseVersion.objects.get(pk=result.data['rows'][0]['version_id'])
    assert imported.state == 'draft' and imported.number == 1 and imported.reviewer_id is None
    assert imported.payload['steps'] == original.payload['steps']
    assert imported.payload['origin'] == original.payload['origin']
    assert imported.payload['future_field'] == original.payload['future_field']
    assert imported.payload['sharing_history'][0]['case']['version']['id'] == str(original.id)
    assert not next(m for m in imported.template_snapshot['modules'] if m['id'] == 'origin')['enabled']
    assert imported.components.get().name == 'snapshots'
    assert imported.components.get().parent.name == 'store_ui'
    attachment = Attachment.objects.get(version=imported)
    assert attachment.step_id == 'open-check'
    with attachment.file.open('rb') as f:
        assert f.read() == data
    again = apply(world.clients['owner'], target, response.content, 'share.zip')
    assert again.data['rows'][0]['state'] == 'skipped'
    assert CaseVersion.objects.filter(case__project=target).count() == 1
    assert case_document(imported)['case']['payload']['future_field'] == original.payload['future_field']


def test_multiple_flat_versions_single_json_and_template_export(world, scenario):
    first = export(world, scenario, structure=False)
    assert first['Content-Type'] == 'application/json'
    clone = world.clients['owner'].post(f'/api/v1/versions/{scenario["id"]}/transition/', {'action': 'clone'}, format='json').data
    response = export(world, scenario, version_ids=[scenario['id'], clone['id']], structure=False)
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        assert len(archive.namelist()) == 2
        assert all('/' not in n for n in archive.namelist())
    template = export(world, scenario, template_only=True)
    doc = json.loads(template.content)
    assert doc['format'] == 'atlas.case-template' and doc['schema_version'] == 1
    target = recipient(world)
    preview = load(world.clients['owner'], target, template.content)
    assert preview.status_code == 200 and preview.data['templates'][0]['modules'] == doc['modules']
    assert ProjectTemplate.objects.get(project=target).revision == 1


def test_tar_archive_directories_selective_import_and_flat_option(world, scenario):
    doc = json.loads(export(world, scenario).content)
    other = copy.deepcopy(doc);other['case']['title'] = 'Second'
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        for name, value in [('ui/dialogs/first.json', doc), ('ui/second.json', other)]:
            data = encoded(value);info = tarfile.TarInfo(name);info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
    target = recipient(world)
    data = output.getvalue()
    preview = load(world.clients['owner'], target, data, 'cases.tar.gz')
    assert preview.data['rows'][0]['components'] == [['ui', 'dialogs']]
    result = apply(world.clients['owner'], target, data, 'cases.tar.gz', structure=False, selected=[0])
    assert result.status_code == 200
    assert CaseVersion.objects.filter(case__project=target).count() == 1
    assert not Component.objects.filter(project=target).exists()


@pytest.mark.parametrize('name', ['../outside.json', '/outside.json', 'C:/outside.json', 'a\\outside.json'])
def test_unsafe_archive_paths_rejected(world, scenario, name):
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr(name, export(world, scenario).content)
    result = load(world.clients['owner'], world.project, output.getvalue(), 'bad.zip')
    assert result.status_code == 400


def test_links_checksum_versions_and_size_are_rejected(world, scenario, monkeypatch):
    data = export(world, scenario).content
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        info = zipfile.ZipInfo('link.json');info.external_attr = (stat.S_IFLNK | 0o777) << 16
        archive.writestr(info, data)
    assert load(world.clients['owner'], world.project, output.getvalue(), 'bad.zip').status_code == 400
    doc = json.loads(data);doc['schema_version'] = 2
    assert load(world.clients['owner'], world.project, encoded(doc)).status_code == 400
    doc['schema_version'] = 1
    doc['attachments'] = [{'name': 'proof', 'size': 1, 'sha256': 'bad', 'content_base64': base64.b64encode(b'x').decode()}]
    assert load(world.clients['owner'], world.project, encoded(doc)).status_code == 400
    monkeypatch.setattr('tms.sharing.LIMIT', 100)
    assert load(world.clients['owner'], world.project, data).status_code == 400


def test_acl_file_change_and_no_overwrite(world, scenario):
    data = export(world, scenario).content
    assert load(world.clients['viewer'], world.project, data).status_code == 403
    assert load(world.clients['outsider'], world.project, data).status_code == 403
    assert world.clients['outsider'].post('/api/v1/sharing/export/', {'project':str(world.project.pk), 'version_ids':[scenario['id']]}, format='json').status_code == 403
    result = load(world.clients['owner'], world.project, data, apply='true', digest='wrong', selected='[0]')
    assert result.status_code == 400
    target = recipient(world)
    # Malformed payload aborts the whole preview, never imports earlier rows.
    bad = json.loads(data);bad['case']['payload']['steps'][0]['id'] = None
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('good.json', data);archive.writestr('bad.json', encoded(bad))
    assert load(world.clients['owner'], target, output.getvalue(), 'bad.zip').status_code == 400
    assert not CaseVersion.objects.filter(case__project=target).exists()
    assert CaseVersion.objects.get(pk=scenario['id']).state == 'approved'


def test_ambiguous_tree_rolls_back_import(world, scenario):
    doc = json.loads(export(world, scenario).content);doc['component_paths'] = [['ambiguous']]
    target = recipient(world)
    Component.objects.create(project=target,name='ambiguous');Component.objects.create(project=target,name='ambiguous')
    result = apply(world.clients['owner'], target, encoded(doc))
    assert result.status_code == 400
    assert not CaseVersion.objects.filter(case__project=target).exists()


def test_unsupported_7z_invalid_uuid_and_duplicate_archive_entries(world, scenario):
    client = world.clients['owner']
    assert load(client, world.project, b'7z\xbc\xaf\x27\x1c' + b'fake', 'cases.7z').status_code == 400
    assert client.post('/api/v1/sharing/export/', {'project':str(world.project.pk), 'version_ids':['-'*36]}, format='json').status_code == 400
    output = io.BytesIO()
    with zipfile.ZipFile(output, 'w') as archive:
        archive.writestr('case.json', export(world, scenario).content)
        with pytest.warns(UserWarning):
            archive.writestr('case.json', b'{}')
    assert load(client, world.project, output.getvalue(), 'bad.zip').status_code == 400


@pytest.mark.parametrize(('name', 'expected'), [
    ('Состав и связи', 'Состав и связи'),
    ('store_backend', 'store_backend'),
    ('a/b\\c:d?e*f|g<h>i"', 'a%2Fb%5Cc%3Ad%3Fe%2Af%7Cg%3Ch%3Ei%22'),
    ('a%2Fb', 'a%252Fb'),
    ('..', '%2E%2E'),
    ('name. ', 'name%2E%20'),
    ('CON', '%43ON'),
    ('nul.txt', '%6Eul.txt'),
    ('LPT1', '%4CPT1'),
])
def test_export_directory_is_readable_and_windows_safe(name, expected):
    assert archive_segment(name) == expected


def test_unicode_archive_readable_json_and_original_component_roundtrip(world, scenario, tmp_path):
    original = CaseVersion.objects.get(pk=scenario['id'])
    root = Component.objects.create(project=world.project, name='store_backend')
    leaf = Component.objects.create(project=world.project, name='Состав и связи', parent=root)
    original.components.add(leaf)
    response = export(world, scenario, structure=True)
    with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
        name = f'store_backend/Состав и связи/{original.case.key}-v1.json'
        assert archive.namelist() == [name]
        assert archive.getinfo(name).flag_bits & 0x800  # ZIP UTF-8 filename flag
        assert archive.testzip() is None
        archive.extractall(tmp_path)
    data = (tmp_path / name).read_bytes()
    assert data.startswith(b'{\n  "') and data.endswith(b'\n')
    assert 'Состав и связи' in data.decode('utf-8')
    assert json.loads(data)['case']['payload'] == original.payload
    flat = export(world, scenario).content
    assert flat == data
    # Formatting does not change canonical identity: old one-line exports stay idempotent.
    target = recipient(world)
    first = apply(world.clients['owner'], target, encoded(json.loads(data)))
    assert first.status_code == 200
    again = apply(world.clients['owner'], target, response.content, 'cases.zip')
    assert again.data['rows'][0]['state'] == 'skipped'
    imported = CaseVersion.objects.get(pk=first.data['rows'][0]['version_id'])
    assert imported.components.get().name == 'Состав и связи'
