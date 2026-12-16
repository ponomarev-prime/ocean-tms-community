from tms.presentation import msg
from .observability import emit
"""Versioned source inventory. Repository Python is parsed, never imported."""
import ast
import base64
import copy
import hashlib
import json
import pathlib
import re
from urllib.parse import quote, urlsplit
from celery import shared_task
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError
from .models import (AutomationSource, CatalogSnapshot, AutomationTest, Component,
                     Case, CaseVersion, Project, Suite, Membership)
from .domain import Conflict, audit
from .gitlab import GitLab


def fingerprint(item):
    return hashlib.sha256(json.dumps(item, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def valid_path(value):
    return (isinstance(value, str) and 0 < len(value) <= 512 and '\\' not in value
            and ':' not in value and not value.startswith('/')
            and all(p not in ('', '.', '..') for p in value.split('/')))


def discover_python(path, text):
    tree = ast.parse(text, filename=path)
    found = []
    def visit(nodes, prefix=''):
        for node in nodes:
            if isinstance(node, ast.ClassDef) and node.name.startswith('Test'):
                visit(node.body, prefix + node.name + '::')
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test_'):
                nodeid = path + '::' + prefix + node.name
                aid = nodeid
                for decorator in node.decorator_list:
                    if (isinstance(decorator, ast.Call) and isinstance(decorator.func, ast.Attribute)
                            and isinstance(decorator.func.value, ast.Attribute)
                            and isinstance(decorator.func.value.value, ast.Name)
                            and decorator.func.value.value.id == 'pytest'
                            and decorator.func.value.attr == 'mark' and decorator.func.attr == 'tms'
                            and decorator.args and isinstance(decorator.args[0], ast.Constant)
                            and isinstance(decorator.args[0].value, str)):
                        aid = decorator.args[0].value
                found.append({'automation_id': aid, 'nodeid': nodeid, 'path': path,
                              'title': prefix.replace('::', ' / ') + node.name,
                              'description': ast.get_docstring(node) or '', 'provisional': aid == nodeid,
                              'code_hash': hashlib.sha256(ast.dump(node, include_attributes=False).encode()).hexdigest(),
                              'parameters': [], 'tags': []})
    visit(tree.body)
    return found


def validate_catalog(source, payload):
    if not isinstance(payload, dict) or payload.get('schema') != 1:
        raise ValidationError(msg('server.7ab7347d7099'))
    if not re.fullmatch('[a-fA-F0-9]{40}|[a-fA-F0-9]{64}', str(payload.get('commit', ''))):
        raise ValidationError(msg('server.7b1b74537235'))
    if payload.get('branch') != source.branch:
        raise ValidationError(msg('server.9dfb07f7f46d'))
    profile = payload.get('profile', 'static')
    if not isinstance(profile, str) or not profile.strip() or len(profile) > 180:
        raise ValidationError(msg('server.ac9ad2e0d2de'))
    items = payload.get('tests')
    if not isinstance(items, list) or len(items) > 20000:
        raise ValidationError(msg('server.40c075678702'))
    seen = set(); normalized = []
    for item in items:
        if not isinstance(item, dict): raise ValidationError(msg('server.bb5762ca842a'))
        aid = item.get('automation_id'); path = item.get('path')
        if (not isinstance(aid, str) or not aid.strip() or len(aid) > 512 or aid in seen
                or not valid_path(path) or not path.startswith(source.directory + '/')):
            raise ValidationError(msg('server.bb8108427fcb'))
        seen.add(aid)
        title = item.get('title', aid); description = item.get('description', '')
        if not isinstance(title, str) or not title or len(title) > 300 or not isinstance(description, str) or len(description) > 100000:
            raise ValidationError(msg('server.c2098b66a2ff'))
        parameters = item.get('parameters', []); tags = item.get('tags', [])
        if not isinstance(parameters, list) or not isinstance(tags, list) or any(not isinstance(t, str) for t in tags):
            raise ValidationError(msg('server.396d19dc9c6d'))
        normalized.append({'automation_id': aid, 'path': path, 'title': title,
            'description': description if source.import_docstrings else '',
            'nodeid': str(item.get('nodeid', aid))[:1024], 'provisional': bool(item.get('provisional', False)),
            'code_hash': str(item.get('code_hash', ''))[:64], 'parameters': parameters, 'tags': tags})
        for key in ('previous_ids','legacy_nodeids'):
            aliases=item.get(key,[])
            if not isinstance(aliases,list) or len(aliases)>2000 or any(not isinstance(a,str) or not a or len(a)>1024 for a in aliases):
                raise ValidationError(msg('server.1f5793269b91'))
            if aliases:normalized[-1][key]=sorted(set(aliases))
    owners={}
    for item in normalized:
        for alias in [item['automation_id'],*item.get('previous_ids',[]),*item.get('legacy_nodeids',[])]:
            if alias in owners and owners[alias]!=item['automation_id']:
                raise ValidationError(msg('server.906ca6b9dc86'))
            owners[alias]=item['automation_id']
    return normalized


def normalize_commit_metadata(value, sha):
    # Whitelist public Git fields; never retain arbitrary provider payloads.
    from django.utils.dateparse import parse_datetime
    if value is None or value == {}:
        return {}
    if not isinstance(value, dict) or value.get('id') != sha:
        raise ValidationError(msg('server.20a9f13cd461'))
    result = {'id': sha}
    for key, limit in [('title', 1000), ('author_name', 255), ('committer_name', 255)]:
        item = value.get(key, '')
        if not isinstance(item, str) or len(item) > limit:
            raise ValidationError(msg('server.a281ea0ed375'))
        result[key] = item
    for key in ('authored_date', 'committed_date'):
        item = value.get(key)
        if item is not None:
            try:
                date = parse_datetime(item) if isinstance(item, str) else None
            except (ValueError, TypeError):
                date = None
            if date is None or date.utcoffset() is None:
                raise ValidationError(msg('server.2abb008bc9c4'))
            result[key] = date.isoformat()
    return result


def prepare(snapshot, payload):
    source = snapshot.source
    snapshot.items = validate_catalog(source, payload)
    snapshot.commit_metadata = normalize_commit_metadata(payload.get('commit_metadata'), payload['commit'])
    snapshot.commit = payload['commit']; snapshot.profile = payload.get('profile', 'static')
    snapshot.complete = payload.get('complete') is True and snapshot.profile != 'static'
    current = {x.automation_id: x for x in AutomationTest.objects.filter(source=source)}
    if snapshot.profile=='static':
        aliases={}
        for test in current.values():
            for alias in test.data.get('previous_ids',[]):aliases.setdefault(alias,[]).append(test)
        for item in snapshot.items:
            matches=aliases.get(item['automation_id'],[])
            if len(matches)==1:
                known=matches[0]
                item.update(automation_id=known.automation_id,provisional=False,
                            previous_ids=known.data.get('previous_ids',[]),legacy_nodeids=known.data.get('legacy_nodeids',[]))
    changes = []
    migrated=set()
    for item in snapshot.items:
        old = current.get(item['automation_id'])
        previous=[current[a] for a in item.get('previous_ids',[]) if a in current and a!=item['automation_id']]
        if previous and (old or len(previous)!=1 or not previous[0].data.get('provisional')):
            raise ValidationError(msg('server.d6fa5f61583b'))
        rekey=previous[0] if previous else None
        if rekey:
            old=rekey;migrated.add(old.automation_id)
        kind = 'new' if old is None else 'changed' if old.missing or old.data != item else 'unchanged'
        changes.append({'automation_id': item['automation_id'], 'kind': kind,
                        'title': item['title'], 'path': item['path'],
                        'before': fingerprint(old.data) if old else None,
                        'before_missing': old.missing if old else False,
                        **({'previous_id':rekey.automation_id} if rekey else {})})
    ids = {i['automation_id'] for i in snapshot.items}
    if snapshot.complete:
        for aid, old in current.items():
            if aid not in ids and aid not in migrated and old.profile == snapshot.profile and not old.missing:
                changes.append({'automation_id': aid, 'kind': 'missing', 'title': old.data.get('title', aid),
                                'path': old.data['path'], 'before': fingerprint(old.data), 'before_missing': False})
    from .catalog_structure import prepare_structure
    prepare_structure(snapshot,payload)
    snapshot.changes = changes; snapshot.state = 'preview'; snapshot.save()
    return snapshot


@shared_task
def scan_source(snapshot_id):
    with transaction.atomic():
        snapshot = CatalogSnapshot.objects.select_for_update().get(pk=snapshot_id)
        if snapshot.state != 'queued': return
        snapshot.state = 'running'; snapshot.save()
    try:
        source = snapshot.source
        cred = source.credential
        if (not cred or not source.consent_by_id or cred.owner_id != source.consent_by_id
                or not cred.owner.is_active or cred.state in ('invalid', 'revoked')
                or not Membership.objects.filter(project=source.project, user=cred.owner, role__in=['owner','editor']).exists()):
            raise ValueError(msg('diagnostic.d01960be2282'))
        origin = urlsplit(source.repository_url)
        if cred.base_url.rstrip('/') != origin.scheme + '://' + origin.netloc: raise ValueError(msg('diagnostic.fbf5feffd5f6'))
        client = GitLab(cred)
        remote = client.json('/projects/' + quote(origin.path.strip('/'), safe=''))
        pid = int(remote['id'])
        branch = client.json(f'/projects/{pid}/repository/branches/' + quote(snapshot.branch, safe=''))
        sha = branch['commit']['id']
        if branch['name'] != snapshot.branch or not re.fullmatch('[a-fA-F0-9]{40}|[a-fA-F0-9]{64}', sha): raise ValueError(msg('diagnostic.e5e45b1c7765'))
        items = []; diagnostics = []; total = 0; manifest=None
        manifest_path=source.directory+'/'+source.component_manifest
        for page in range(1, 102):
            if page == 101: raise ValueError(msg('diagnostic.2a2863b97486'))
            rows = client.json(f'/projects/{pid}/repository/tree?recursive=true&per_page=100&page={page}&ref={sha}&path=' + quote(source.directory, safe=''))
            for entry in rows:
                path = entry['path']; name = pathlib.PurePosixPath(path).name
                if entry['type']=='blob' and path==manifest_path:
                    raw=client.json(f'/projects/{pid}/repository/files/'+quote(path,safe='')+'?ref='+sha)
                    if raw.get('file_path')!=path:raise ValueError(msg('diagnostic.ba30856709cd'))
                    data=base64.b64decode(raw['content'],validate=True)
                    if len(data)>1024*1024:raise ValueError(msg('diagnostic.577a376bc3a4'))
                    manifest=json.loads(data.decode('utf-8-sig'))
                    if not isinstance(manifest,dict):raise ValueError(msg('diagnostic.1c8044a056ec'))
                    manifest={**manifest,'commit':sha,'evidence':source.repository_url.rstrip('/')+'/-/blob/'+sha+'/'+quote(path,safe='/')}
                if entry['type'] != 'blob' or not (name.startswith('test_') or name.endswith('_test.py')) or not path.endswith('.py'): continue
                if not valid_path(path) or not path.startswith(source.directory + '/'): raise ValueError(msg('diagnostic.8d30e55b199c'))
                raw = client.json(f'/projects/{pid}/repository/files/' + quote(path, safe='') + '?ref=' + sha)
                if raw.get('file_path') != path: raise ValueError(msg('diagnostic.a99fb707363f'))
                code = base64.b64decode(raw['content'], validate=False)
                total += len(code)
                if len(code) > 1024 * 1024 or total > 32 * 1024 * 1024: raise ValueError(msg('diagnostic.67318e35b73e'))
                try: items.extend(discover_python(path, code.decode('utf-8-sig')))
                except (SyntaxError, UnicodeError): diagnostics.append({'path': path, 'message': msg('server.901a9a5bc223')})
            if len(rows) < 100: break
        with transaction.atomic():
            source = AutomationSource.objects.select_for_update().get(pk=source.id)
            if source.revision != snapshot.source_revision: raise Conflict()
            snapshot.diagnostics = diagnostics
            prepare(snapshot, {'schema': 1, 'commit': sha, 'commit_metadata': branch['commit'], 'branch': snapshot.branch, 'profile': 'static', 'complete': False, 'tests': items,
                               **({'component_map':manifest} if manifest is not None else {})})
    except Exception as exc:
        emit('catalog.failed', exception=exc, job_id=str(snapshot.id), project_id=str(snapshot.source.project_id))
        snapshot.state = 'error'
        snapshot.diagnostics = [{'message': msg('server.04617c7f2632'), 'type': type(exc).__name__}]
        snapshot.save()


def ensure_folder(source, path):
    from .component_mapping import ensure_mapped_folder
    return ensure_mapped_folder(source, path)


@transaction.atomic
def apply_snapshot(snapshot_id, user, selected=None, mode='tests'):
    snapshot = CatalogSnapshot.objects.select_for_update().select_related('source__project').get(pk=snapshot_id)
    source = AutomationSource.objects.select_for_update().get(pk=snapshot.source_id)
    if mode not in ('tests','structure'):raise ValidationError(msg('server.93fea7344b6a'))
    if snapshot.state == 'applied' and (snapshot.applied_mode!='structure' or mode=='structure'): return snapshot
    structure_done=snapshot.state=='applied' and snapshot.applied_mode=='structure'
    if (snapshot.state != 'preview' and not structure_done) or source.revision != snapshot.source_revision:
        raise Conflict(msg('server.cf21d1961d3f'))
    ids = {c['automation_id'] for c in snapshot.changes}
    if selected is not None and (not isinstance(selected, list) or any(not isinstance(x, str) for x in selected) or not set(selected) <= ids):
        raise ValidationError(msg('server.a1cb813984b0'))
    chosen = ids if selected is None else set(selected)
    items = {i['automation_id']: i for i in snapshot.items}
    project = Project.objects.select_for_update().get(pk=source.project_id)
    from .catalog_structure import apply_structure
    if not structure_done:apply_structure(snapshot,source)
    if mode=='structure':
        if not snapshot.structure_map.get('nodes'):raise ValidationError(msg('server.f0bd8b2935a4'))
        snapshot.state='applied';snapshot.applied_mode='structure';snapshot.applied_ids=[];snapshot.save()
        audit(user,project,'catalog.apply-structure',snapshot.id,{'commit':snapshot.commit,'branch':snapshot.branch,'nodes':len(snapshot.structure_diff)})
        return snapshot
    for change in snapshot.changes:
        aid = change['automation_id']
        if aid not in chosen: continue
        old = AutomationTest.objects.filter(source=source, automation_id=change.get('previous_id',aid)).first()
        if ((fingerprint(old.data) if old else None) != change['before']
                or (old.missing if old else False) != change['before_missing']):
            raise Conflict(msg('server.c5eabc218ae9'))
        if change['kind'] == 'missing':
            old.missing = True; old.save(update_fields=['missing']); continue
        item = items[aid]; folder = ensure_folder(source, item['path'])
        if old is None:
            case = Case.objects.create(project=project, key=f'{project.key}-{project.next_case}')
            project.next_case += 1
            old = AutomationTest(source=source, automation_id=aid, case=case)
        else: case = old.case
        old.automation_id=aid
        previous = case.versions.order_by('-number').first()
        previous_folders=list(previous.components.all()) if previous else []
        manual_folders=[f for f in previous_folders if f.source_id!=source.id]
        old_source_folders=[f for f in previous_folders if f.source_id==source.id]
        overrides=[f for f in old_source_folders if f.local_override]
        targets=[*manual_folders,*(overrides or [folder])]
        classification_changed=previous and previous.state=='catalog' and {f.id for f in previous_folders}!={f.id for f in targets}
        if change['kind'] in ('new', 'changed') or classification_changed:
            version = CaseVersion.objects.create(case=case, number=(previous.number + 1 if previous else 1),
                author=user, title=item['title'], state='catalog', payload={
                    'description': item['description'], 'steps': [], 'tags': item['tags'], 'links': [],
                    'automation': {'source': str(source.id), 'automation_id': aid, 'commit': snapshot.commit,
                                   'path': item['path'], 'provisional': item['provisional'],
                                   'branch': snapshot.branch, 'profile': snapshot.profile,
                                   'complete': snapshot.complete, 'nodeid': item['nodeid'],
                                   'repository_url': source.repository_url}})
            version.components.set(targets); case.components.set(targets)
        old.data = item; old.commit = snapshot.commit; old.profile = snapshot.profile; old.missing = False; old.save()
        change['version_id']=str(case.versions.order_by('-number').values_list('id',flat=True).first())
    project.save(update_fields=['next_case'])
    suite, _ = Suite.objects.get_or_create(source=source, defaults={'project': project, 'name': msg('server.4e471d1d6726') + source.name})
    suite.name = (msg('server.4e471d1d6726') + source.name)[:180]
    suite.selection = {'case_ids': list(dict.fromkeys(str(t.linked_version.case_id if t.linked_version else t.case_id)
        for t in AutomationTest.objects.filter(source=source, missing=False).select_related('linked_version')))}
    suite.revision += 1; suite.save()
    snapshot.state = 'applied'; snapshot.applied_mode='tests'; snapshot.applied_ids = sorted(chosen); snapshot.save()
    audit(user, project, 'catalog.apply', snapshot.id, {'commit': snapshot.commit, 'count': len(chosen)})
    return snapshot
