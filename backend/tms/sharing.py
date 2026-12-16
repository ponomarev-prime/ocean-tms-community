from tms.presentation import msg
"""Bounded, template-independent exchange. Archives are read, never extracted."""
import base64
import copy
import hashlib
import io
import json
import uuid
import stat
import tarfile
import zipfile
from pathlib import PurePosixPath

from django.core.files.base import ContentFile
from django.db import transaction
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from rest_framework.exceptions import ValidationError
from rest_framework.response import Response
from rest_framework.views import APIView

from .case_templates import snapshot, validate_modules
from .domain import access, audit, create_case, validate_payload
from .models import Attachment, Audit, CaseVersion, Component, Project

LIMIT = 20 * 1024 * 1024
MAX_CASES = 200
MAX_ENTRIES = 1000
CASE_FORMAT = 'atlas.case'
TEMPLATE_FORMAT = 'atlas.case-template'


def encoded(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False).encode('utf-8')


def export_json(value):
    """Readable UTF-8 files; canonical encoding above remains stable for import identity."""
    return (json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, indent=2) + '\n').encode('utf-8')


def archive_segment(name):
    """Preserve Unicode; escape only names Windows cannot safely extract."""
    reserved = {'CON', 'PRN', 'AUX', 'NUL', 'CONIN$', 'CONOUT$'}
    reserved.update(f'{prefix}{n}' for prefix in ('COM', 'LPT') for n in '123456789¹²³')
    device = name.split('.')[0].upper() in reserved
    trailing = len(name.rstrip(' .'))
    return ''.join(
        ''.join(f'%{byte:02X}' for byte in char.encode('utf-8'))
        if char in '<>:"/\\|?*%' or ord(char) < 32 or (i >= trailing and char in ' .') or (device and i == 0)
        else char
        for i, char in enumerate(name)
    )


def fail(message):
    raise ValidationError(message)


def safe_path(name):
    if not isinstance(name, str) or not name or len(name) > 1024 or name.startswith('/') or '\\' in name or ':' in name or any(ord(c) < 32 for c in name):
        fail(msg('server.1abae517c53e'))
    if any(p in ('', '.', '..') for p in name.rstrip('/').split('/')):
        fail(msg('server.1abae517c53e'))
    return name


def read_documents(upload):
    if not upload or upload.size > LIMIT:
        fail(msg('server.4b4200734748'))
    raw = upload.read(LIMIT + 1)
    if len(raw) > LIMIT:
        fail(msg('server.57a9549aad6f'))
    digest = hashlib.sha256(raw).hexdigest()
    files, ignored, seen = [], [], set()
    total = 0

    def entry(name, size, reader, directory=False):
        nonlocal total
        safe_path(name)
        if name in seen:
            fail(msg('server.5947b3ae6ba7') + name)
        seen.add(name)
        if len(seen) > MAX_ENTRIES:
            fail(msg('server.1fb85ddde2ae'))
        total += size
        if size < 0 or total > LIMIT:
            fail(msg('server.ec83938a1eea'))
        if directory:
            return
        if not name.lower().endswith('.json'):
            ignored.append(name)
            return
        data = reader()
        if len(data) != size:
            fail(msg('server.d44696f3096d'))
        try:
            doc = json.loads(data.decode('utf-8-sig'), parse_constant=lambda _: fail(msg('server.8be8c7f4cb36')))
        except (ValueError, UnicodeError, RecursionError):
            fail(msg('server.197bef33d22a') + name)
        if not isinstance(doc, dict) or doc.get('format') not in (CASE_FORMAT, TEMPLATE_FORMAT):
            ignored.append(name + msg('server.5abb6a6d25bd'))
            return
        validate_document(doc)
        if doc['format'] == CASE_FORMAT and not doc.get('component_paths'):
            directories = list(PurePosixPath(name).parts[:-1])
            if directories:
                doc['component_paths'] = [directories]
                validate_document(doc)
        files.append({'path': name, 'document': doc})
        if len(files) > MAX_CASES:
            fail(msg('server.e0f33f57e9cf'))

    stream = io.BytesIO(raw)
    try:
        if raw.startswith(b'7z\xbc\xaf\x27\x1c'):
            fail(msg('server.29e6d00265a7'))
        if zipfile.is_zipfile(stream):
            with zipfile.ZipFile(stream) as archive:
                for info in archive.infolist():
                    mode = info.external_attr >> 16
                    if info.flag_bits & 1 or stat.S_ISLNK(mode) or stat.S_IFMT(mode) not in (0, stat.S_IFREG, stat.S_IFDIR):
                        fail(msg('server.ce84d0188f6a'))
                    entry(info.filename, info.file_size, lambda i=info: archive.read(i), info.is_dir())
        elif raw.startswith(b'\x1f\x8b') or upload.name.lower().endswith('.tar'):
            with tarfile.open(fileobj=stream, mode='r|*') as archive:
                for info in archive:
                    if not (info.isfile() or info.isdir()):
                        fail(msg('server.a7d1adc51c46'))
                    entry(info.name, info.size, lambda i=info: archive.extractfile(i).read(LIMIT + 1), info.isdir())
        else:
            entry('case.json', len(raw), lambda: raw)
    except (zipfile.BadZipFile, tarfile.TarError, EOFError, OSError, RuntimeError, NotImplementedError):
        fail(msg('server.3bb31c8de7c7'))
    if not files:
        fail(msg('server.814ed9f36567'))
    return digest, files, ignored


def validate_document(doc):
    if type(doc.get('schema_version')) is not int or doc['schema_version'] != 1:
        fail(msg('server.720750c2896c'))
    if doc['format'] == TEMPLATE_FORMAT:
        validate_modules(doc.get('modules'))
        return
    case = doc.get('case')
    if not isinstance(case, dict) or not isinstance(case.get('title'), str) or not case['title'].strip() or len(case['title']) > 300:
        fail(msg('server.fe4c6bc92704'))
    if not isinstance(case.get('version'), dict) or type(case['version'].get('number')) is not int or case['version']['number'] < 1:
        fail(msg('server.dc18198a1c52'))
    validate_payload(case.get('payload'))
    if 'sharing_history' in case['payload'] and not isinstance(case['payload']['sharing_history'], list):
        fail(msg('server.fbac37f9cbc6'))
    paths = doc.get('component_paths', [])
    if not isinstance(paths, list) or len(paths) > 50:
        fail(msg('server.f4e1ded6921f'))
    for path in paths:
        if not isinstance(path, list) or not path or len(path) > 30 or any(not isinstance(n, str) or not n.strip() or len(n) > 180 for n in path):
            fail(msg('server.085086321b0c'))
    files = doc.get('attachments', [])
    if not isinstance(files, list) or len(files) > 100:
        fail(msg('server.06fa232359f1'))
    for item in files:
        if not isinstance(item, dict) or not isinstance(item.get('name'), str) or not item['name'] or len(item['name']) > 240 or not isinstance(item.get('step_id', ''), str) or len(item.get('step_id', '')) > 100:
            fail(msg('server.04bdd8c5dd01'))
        try:
            data = base64.b64decode(item['content_base64'], validate=True)
        except (KeyError, ValueError, TypeError):
            fail(msg('server.580c33336bf8'))
        if len(data) > LIMIT or hashlib.sha256(data).hexdigest() != item.get('sha256') or len(data) != item.get('size'):
            fail(msg('server.7631301d082b'))


def component_paths(version):
    result = []
    for component in version.components.all():
        path, seen = [], set()
        while component:
            if component.id in seen or len(path) >= 30:
                fail(msg('server.7ec6a81d6a50'))
            seen.add(component.id)
            path.insert(0, component.name)
            component = component.parent
        result.append(path)
    return result


def case_document(version, include_template=True):
    p = version.case.project
    doc = {'format': CASE_FORMAT, 'schema_version': 1,
           'source': {'project_id': str(p.id), 'project_key': p.key, 'project_name': p.name},
           'case': {'id': str(version.case_id), 'key': version.case.key, 'title': version.title,
                    'archived': version.case.archived,
                    'version': {'id': str(version.id), 'number': version.number, 'revision': version.revision,
                                'state': version.state, 'created_at': version.created_at.isoformat(),
                                'author': version.author.username,
                                'reviewer': version.reviewer.username if version.reviewer else None,
                                'approved_at': version.approved_at.isoformat() if version.approved_at else None},
                    'payload': copy.deepcopy(version.payload)},
           'component_paths': component_paths(version),
           'comments': [{'text': c.text, 'author': c.author.username, 'created_at': c.created_at.isoformat()}
                        for c in version.comments.select_related('author').all()], 'attachments': []}
    if include_template:
        doc['template'] = copy.deepcopy(version.template_snapshot)
    total = 0
    for attachment in Attachment.objects.filter(version=version):
        total += attachment.size
        if total > LIMIT:
            fail(msg('server.05d6202e92ea'))
        with attachment.file.open('rb') as f:
            data = f.read(LIMIT + 1)
        if len(data) != attachment.size or hashlib.sha256(data).hexdigest() != attachment.sha256:
            fail(msg('server.36cb8e3f270f') + attachment.name)
        doc['attachments'].append({'name': attachment.name, 'step_id': attachment.step_id,
                                  'size': len(data), 'sha256': attachment.sha256,
                                  'content_base64': base64.b64encode(data).decode('ascii')})
    return doc


class ShareExport(APIView):
    def post(self, request):
        p = get_object_or_404(Project, pk=request.data.get('project'))
        access(request.user, p)
        structure = request.data.get('structure') is True
        docs = []
        if request.data.get('template_only') is True:
            template = snapshot(p)
            docs = [('template.json', {'format': TEMPLATE_FORMAT, 'schema_version': 1, 'revision': template['revision'],
                    'modules': [{k: m[k] for k in ('id', 'enabled', 'required')} for m in template['modules']]})]
        else:
            ids = request.data.get('version_ids')
            case_ids = request.data.get('case_ids')
            chosen = ids if ids is not None else case_ids
            if not isinstance(chosen, list) or not chosen or len(chosen) > MAX_CASES or any(not isinstance(x, str) for x in chosen):
                fail(msg('server.2d9c7c8495bd'))
            try:
                for value in chosen:
                    uuid.UUID(value)
            except ValueError:
                fail(msg('server.b679ac255cca'))
            versions = CaseVersion.objects.filter(case__project=p).select_related('case__project', 'author', 'reviewer')
            if ids is not None:
                versions = list(versions.filter(pk__in=ids).order_by('case__key', 'number'))
            else:
                latest = {}
                for v in versions.filter(case_id__in=case_ids).order_by('case__key', '-number'):
                    latest.setdefault(str(v.case_id), v)
                versions = list(latest.values())
            if len(versions) != len(set(chosen)):
                fail(msg('server.3e75734f9f1f'))
            total = 0
            for v in versions:
                doc = case_document(v, request.data.get('include_template', True) is not False)
                total += len(export_json(doc))
                if total > LIMIT:
                    fail(msg('server.f5fa6a01e39a'))
                # One file per version; all memberships are preserved inside the JSON.
                directory = '/'.join(archive_segment(n) for n in doc['component_paths'][0]) + '/' if structure and doc['component_paths'] else ''
                name = directory + f'{v.case.key}-v{v.number}.json'
                safe_path(name)
                docs.append((name, doc))
        zipped = structure or len(docs) > 1
        if zipped:
            output = io.BytesIO()
            with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
                for name, doc in docs:
                    archive.writestr(name, export_json(doc))
            data, content_type, filename = output.getvalue(), 'application/zip', 'atlas-cases.zip'
        else:
            data, content_type, filename = export_json(docs[0][1]), 'application/json', docs[0][0]
        audit(request.user, p, 'sharing.export', p.id, {'documents': len(docs), 'structure': structure})
        response = HttpResponse(data, content_type=content_type)
        response['Content-Disposition'] = 'attachment; filename="' + filename + '"'
        return response


class ShareImport(APIView):
    def post(self, request):
        p = get_object_or_404(Project, pk=request.data.get('project'))
        access(request.user, p, write=True)
        digest, files, ignored = read_documents(request.FILES.get('file'))
        rows = [{'index': i, 'path': f['path'], 'kind': f['document']['format'],
                 'title': f['document'].get('case', {}).get('title', msg('server.382d6bcf0d57')),
                 'version': f['document'].get('case', {}).get('version', {}).get('number', f['document'].get('revision', 0)),
                 'components': f['document'].get('component_paths', []),
                 'attachments': len(f['document'].get('attachments', []))}
                for i, f in enumerate(files)]
        if request.data.get('apply') != 'true':
            return Response({'digest': digest, 'rows': rows, 'ignored': ignored,
                             'templates': [{'index': i, 'modules': f['document']['modules']} for i, f in enumerate(files) if f['document']['format'] == TEMPLATE_FORMAT]})
        if request.data.get('digest') != digest:
            fail(msg('server.de966d8034d3'))
        try:
            selected = json.loads(request.data.get('selected', '[]'))
        except ValueError:
            fail(msg('server.480359579398'))
        if not isinstance(selected, list) or not selected or any(type(i) is not int or i < 0 or i >= len(files) for i in selected):
            fail(msg('server.ed440fa531ad'))
        structure = request.data.get('structure') == 'true'
        created_files = []
        result = []
        try:
            with transaction.atomic():
                Project.objects.select_for_update().get(pk=p.pk)
                for i in dict.fromkeys(selected):
                    doc = files[i]['document']
                    if doc['format'] != CASE_FORMAT:
                        fail(msg('server.18423f3dd379'))
                    identity = hashlib.sha256(encoded(doc)).hexdigest()
                    previous = Audit.objects.filter(project=p, action='sharing.import', detail__digest=identity).first()
                    if previous:
                        result.append({'index': i, 'state': 'skipped', 'version_id': previous.target})
                        continue
                    components = []
                    paths = doc.get('component_paths', [])
                    if not paths and structure:
                        names = list(PurePosixPath(files[i]['path']).parts[:-1])
                        paths = [names] if names else []
                    for path in paths if structure else []:
                        parent = None
                        for name in path:
                            matches = Component.objects.filter(project=p, parent=parent, name=name, archived=False)
                            if matches.count() > 1:
                                fail(msg('server.76d73242d196') + name)
                            parent = matches.first() or Component.objects.create(project=p, parent=parent, name=name)
                        if parent:
                            components.append(str(parent.id))
                    payload = copy.deepcopy(doc['case']['payload'])
                    # Provenance does not grant approval or replace the recipient template.
                    provenance = copy.deepcopy(doc)
                    provenance['case'].pop('payload', None)
                    for a in provenance.get('attachments', []):
                        a.pop('content_base64', None)
                    payload.setdefault('sharing_history', []).append(provenance)
                    version = create_case(p, request.user, {'title': doc['case']['title'], 'payload': payload, 'components': list(dict.fromkeys(components))})
                    for a in doc.get('attachments', []):
                        attachment = Attachment(project=p, version=version, name=a['name'], step_id=a.get('step_id', ''),
                                                size=a['size'], sha256=a['sha256'], author=request.user)
                        attachment.file.save('shared-' + identity[:16], ContentFile(base64.b64decode(a['content_base64'])), save=False)
                        created_files.append((attachment.file.storage, attachment.file.name))
                        attachment.save()
                    audit(request.user, p, 'sharing.import', version.id, {'digest': identity, 'source_key': doc['case'].get('key'), 'source_version': doc['case']['version'], 'structure': structure})
                    result.append({'index': i, 'state': 'draft', 'version_id': str(version.id), 'key': version.case.key})
        except Exception:
            for storage, name in created_files:
                storage.delete(name)
            raise
        return Response({'rows': result, 'ignored': ignored})
