from tms.presentation import msg
"""Project source configuration. No cloning, execution or credentials in exports."""
import re
from urllib.error import HTTPError
from urllib.parse import urlsplit, quote

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import AutomationSource, Project
from .domain import Conflict, audit
from .gitlab import GitLab, validate_url


def validate_source(data):
    values = {}
    for key in ('repository_url', 'branch', 'directory'):
        value = data.get(key, 'Atlas' if key == 'directory' else '')
        if not isinstance(value, str):
            raise ValidationError(msg('server.5d2903150210'))
        values[key] = value.strip()
    url, branch, directory = (values[k] for k in ('repository_url', 'branch', 'directory'))
    try:
        parts = urlsplit(url)
        port = parts.port
    except ValueError:
        raise ValidationError(msg('server.7062dd1d042f'))
    if (len(url) > 500 or parts.scheme != 'https' or not parts.hostname or
            parts.username is not None or parts.password is not None or parts.query or parts.fragment or
            port not in (None, 443) or '%' in url or '\\' in url or
            any(ord(c) < 33 for c in url)):
        raise ValidationError(msg('server.4c774ea3c4ba'))
    path = parts.path.strip('/').removesuffix('.git')
    if len(path.split('/')) < 2 or any(not re.fullmatch(r'[A-Za-z0-9_.-]+', x) or x in ('.', '..', '-') for x in path.split('/')):
        raise ValidationError(msg('server.78aa387889c8'))
    if (not branch or len(branch) > 255 or branch == '@' or branch.startswith(('-', '/')) or
            branch.endswith(('/', '.')) or '..' in branch or '@{' in branch or
            any(c.isspace() or ord(c) < 32 or ord(c) == 127 or c in '~^:?*[\\' for c in branch) or
            any(not s or s.startswith('.') or s.endswith('.lock') for s in branch.split('/'))):
        raise ValidationError(msg('server.1b301bbd20e0'))
    if (not directory or len(directory) > 255 or
            any(not re.fullmatch(r'[A-Za-z0-9_-][A-Za-z0-9_.-]*', s) or s in ('.', '..') for s in directory.split('/'))):
        raise ValidationError(msg('server.7056699d4c2a'))
    values['repository_url'] = f'https://{parts.netloc.lower()}/{path}'
    return values


def snapshot(project):
    obj = AutomationSource.objects.filter(project=project).first()
    if not obj:
        return {'repository_url': '', 'branch': '', 'directory': 'Atlas', 'revision': 0, 'verification': {}, 'tree_url': ''}
    return {'id':str(obj.id), 'name':obj.name, **{key: getattr(obj, key) for key in ('repository_url', 'branch', 'directory', 'revision', 'verification')},
            'tree_url': obj.repository_url + '/-/tree/' + quote(obj.branch, safe='') + '/' + quote(obj.directory, safe='/')}


@transaction.atomic
def save_source(project, user, data):
    Project.objects.select_for_update().get(pk=project.pk)
    current = AutomationSource.objects.filter(project=project).first()
    if type(data.get('revision')) is not int or data['revision'] != (current.revision if current else 0):
        raise Conflict()
    values = validate_source(data)
    if current:
        from .models import AutomationTest
        if AutomationTest.objects.filter(source=current).exists() and any(values[k]!=getattr(current,k) for k in ('repository_url','directory')):
            from rest_framework.exceptions import ValidationError
            raise ValidationError(msg('server.b2df4bea7dc3'))
    changed = not current or any(getattr(current, k) != v for k, v in values.items())
    obj = current or AutomationSource(project=project, updated_by=user)
    for key,value in values.items():setattr(obj,key,value)
    obj.revision=data['revision']+1;obj.updated_by=user
    obj.verification={} if changed else current.verification
    obj.save()
    audit(user, project, 'automation.source.update', obj.id, {**values, 'revision': obj.revision})
    return snapshot(project)


def verify_source(project, user, credential, revision):
    source = AutomationSource.objects.filter(project=project).first()
    if not source:
        raise ValidationError(msg('server.d2d651a770aa'))
    if type(revision) is not int or revision != source.revision:
        raise Conflict()
    parts = urlsplit(source.repository_url)
    base = validate_url(f'{parts.scheme}://{parts.netloc}')
    if credential.base_url.rstrip('/') != base:
        raise ValidationError(msg('server.081bf9a10c80'))
    if credential.state in ('invalid', 'revoked') or not credential.owner.is_active:
        raise ValidationError(msg('server.953b6503ebb3'))
    result = {'state': 'error', 'checked_at': timezone.now().isoformat()}
    try:
        client = GitLab(credential, timeout=15)
        remote = client.json('/projects/' + quote(parts.path.strip('/'), safe=''))
        if urlsplit(remote['web_url']).path.strip('/') != parts.path.strip('/'):
            raise ValueError(msg('diagnostic.ea76a5c24eba'))
        ref = client.json(f'/projects/{int(remote["id"])}/repository/branches/' + quote(source.branch, safe=''))
        if ref['name'] != source.branch or not re.fullmatch(r'[a-fA-F0-9]{40,64}', ref['commit']['id']):
            raise ValueError(msg('diagnostic.04684c06d679'))
        sha = ref['commit']['id']
        # Inspect an existing entry point at an immutable commit; never execute it.
        entry = client.json(f'/projects/{int(remote["id"])}/repository/files/' + quote(source.directory + '/__main__.py', safe='') + '?ref=' + sha)
        if entry.get('file_path') != source.directory + '/__main__.py':
            raise ValueError(msg('diagnostic.c92c0af4d4ee'))
        result.update(state='verified', commit=sha, remote_project=remote['id'], message=msg('server.4744c2d2d808'))
    except HTTPError as exc:
        result['message'] = {401: msg('server.5f280f9cde36'), 403: msg('server.d9e088edc024'),
            404: msg('server.5968efeaf73c')}.get(exc.code, msg('server.163590ad50b3'))
    except Exception:
        result['message'] = msg('server.a3d46248fe5e')
    # A slow request must not mark a newly selected branch as verified.
    with transaction.atomic():
        Project.objects.select_for_update().get(pk=project.pk)
        current = AutomationSource.objects.get(pk=source.pk)
        if current.revision != source.revision:
            raise Conflict()
        current.verification = result
        current.save(update_fields=['verification'])
        audit(user, project, 'automation.source.check', current.id, {'state': result['state'], 'revision': current.revision})
    return snapshot(project)
