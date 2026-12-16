from tms.presentation import msg
"""Server-owned module registry. Project settings contain IDs and flags, never code.

Published case versions pin a complete schema snapshot. Registry schema 1 remains
available for legacy versions; future incompatible changes need a new schema.
"""
import copy
from rest_framework.exceptions import ValidationError


def field(key, label, hint):
    return {'key': key, 'label': label, 'hint': hint}


MODULES = [
    {'id': 'description', 'title': msg('server.af9cd8db48f0'), 'kind': 'text', 'fields': [
        field('description', msg('server.b3680f2cba5f'), msg('server.f7d875cd7657')),
        field('goal', msg('server.da5bf80ed239'), msg('server.ce8573d17821')),
        field('scope', msg('server.a55c05730acc'), msg('server.0e720540b307'))],
     'help': msg('server.e9566de1edf2')},
    {'id': 'origin', 'title': msg('server.b3684f6e2e33'), 'kind': 'text', 'fields': [
        field('origin', msg('server.b3684f6e2e33'), msg('server.fd014d7aa707'))],
     'help': msg('server.d6ccd01118fc')},
    {'id': 'sources', 'title': msg('server.662fb36fbad5'), 'kind': 'links', 'fields': [],
     'help': msg('server.55190c5b4e96')},
    {'id': 'preconditions', 'title': msg('server.0e5fab0ddbc5'), 'kind': 'text', 'fields': [
        field('preconditions', msg('server.0e5fab0ddbc5'), msg('server.ba0a55d7b429'))],
     'help': msg('server.4eb7738aa073')},
    {'id': 'data', 'title': msg('server.63c106ebeeee'), 'kind': 'text', 'fields': [
        field('data', msg('server.63c106ebeeee'), msg('server.696b1a7f73fa'))],
     'help': msg('server.98e673d7dced')},
    {'id': 'setup', 'title': msg('server.fda8766c2bf8'), 'kind': 'text', 'fields': [
        field('setup', msg('server.5ea5c68f20d4'), msg('server.a6f36b20ca3f')),
        field('instructions', msg('server.08a1a2c2952e'), msg('server.7f1cff517399'))],
     'help': msg('server.ce5282266d76')},
    {'id': 'steps', 'title': msg('server.a5e51710d3c8'), 'kind': 'steps', 'fields': [], 'locked': True,
     'help': msg('server.a9f9c7531feb')},
    {'id': 'cleanup', 'title': msg('server.998faac1a841'), 'kind': 'text', 'fields': [
        field('cleanup', msg('server.998faac1a841'), msg('server.82f15c571e09'))],
     'help': msg('server.6670861ad2b4')},
    {'id': 'notes', 'title': msg('server.12d873efee4b'), 'kind': 'text', 'fields': [
        field('notes', msg('server.12d873efee4b'), msg('server.e95162cd3663'))],
     'help': msg('server.9fe806f5d3b8')},
    {'id': 'comments', 'title': msg('server.f53b9cabf8ef'), 'kind': 'comments', 'fields': [],
     'help': msg('server.d4c295331a8c')},
]
REGISTRY = {m['id']: m for m in MODULES}
LEGACY_IDS = ('description','origin','sources','preconditions','data','setup','steps','cleanup','notes','comments')


def defaults():
    return [{'id': m['id'], 'enabled': True, 'required': bool(m.get('locked'))} for m in MODULES]


def validate_modules(value):
    if not isinstance(value, list) or len(value) != len(MODULES):
        raise ValidationError(msg('server.bf4fe1df39ce'))
    seen = set()
    for item in value:
        if not isinstance(item, dict) or set(item) != {'id', 'enabled', 'required'}:
            raise ValidationError(msg('server.5aee3e7d92af'))
        key = item['id']
        if not isinstance(key, str) or key not in REGISTRY or key in seen:
            raise ValidationError(msg('server.57029928a97b'))
        seen.add(key)
        if type(item['enabled']) is not bool or type(item['required']) is not bool:
            raise ValidationError(msg('server.c6af55b52dd3'))
        if REGISTRY[key].get('locked') and not (item['enabled'] and item['required']):
            raise ValidationError(msg('server.78bd8be7b73b'))
        if item['required'] and (not item['enabled'] or key == 'comments'):
            raise ValidationError(msg('server.db96b39105fa'))
    return copy.deepcopy(value)


def snapshot(project):
    from .models import ProjectTemplate
    template = ProjectTemplate.objects.filter(project=project, kind='case').first()
    modules = copy.deepcopy(template.modules) if template else defaults()
    # New registered modules appear in existing project settings disabled. They
    # never silently enter previously pinned case-version snapshots.
    if template:
        known = {m['id'] for m in modules}
        modules += [{'id':m['id'], 'enabled':False, 'required':False} for m in MODULES if m['id'] not in known]
    return expand(modules, template.revision if template else 0)


def expand(modules=None, revision=0):
    return {'kind': 'case', 'schema': 1, 'revision': revision,
            'modules': [{**copy.deepcopy(REGISTRY[c['id']]), **c} for c in (modules or defaults())]}


def legacy_snapshot():
    return expand([{'id':key,'enabled':True,'required':key=='steps'} for key in LEGACY_IDS])


def effective_template(version):
    return version.template_snapshot or legacy_snapshot()


def validate_content(payload):
    # Validate disabled fields too: a hidden block still keeps its saved data.
    for module in MODULES:
        for f in module['fields']:
            value = payload.get(f['key'], '')
            if not isinstance(value, str) or len(value) > 100000:
                raise ValidationError(msg('server.9a2054ffbe55', p0=f['label']))
    return payload


def validate_required(version):
    template = effective_template(version)
    missing = []
    for m in template['modules']:
        if not m['enabled'] or not m['required']:
            continue
        if m['kind'] == 'text':
            present = any(str(version.payload.get(f['key'], '')).strip() for f in m['fields'])
        elif m['kind'] == 'links':
            present = bool(version.payload.get('links'))
        elif m['kind'] == 'steps':
            present = bool(version.payload.get('steps'))
        else:
            present = True
        if not present:
            missing.append(m['title'])
    if missing:
        raise ValidationError(msg('server.87057439346e') + ', '.join(missing))
