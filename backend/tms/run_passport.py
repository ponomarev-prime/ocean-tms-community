from tms.presentation import msg
"""Project rules are snapshotted; actual observations are never copied from a baseline."""
import copy
import re
from collections import Counter
from rest_framework.exceptions import ValidationError
from .models import DeliveryComponent, Run

FIELDS = {'ref':msg('server.a56007591c14'), 'sha':msg('server.0b028f2a1d2e'), 'digest':'Image digest',
          'evidence':msg('server.35ea59f487f2'), 'observed_at':msg('server.b7e50daf5ad8')}

def validate_policy(value, project):
    if not isinstance(value,dict) or set(value)-{'components','required_fields','defaults'}:
        raise ValidationError(msg('server.daf998ea0398'))
    ids=value.get('components',[]); fields=value.get('required_fields',[])
    if not isinstance(ids,list) or len(ids)>200 or any(not isinstance(x,str) for x in ids) or len(set(ids))!=len(ids):
        raise ValidationError(msg('server.e0666ff5c1f9'))
    known={str(c.id) for c in DeliveryComponent.objects.filter(project=project)}
    if set(ids)-known:raise ValidationError(msg('server.db078b0bcacc'))
    if not isinstance(fields,list) or any(not isinstance(x,str) or x not in FIELDS for x in fields) or len(set(fields))!=len(fields):
        raise ValidationError(msg('server.e01db234f0ac'))
    if ids and not fields:raise ValidationError(msg('server.c295472104c2'))
    rule = {'components': ids, 'required_fields': fields}
    defaults = value.get('defaults', {})
    if not isinstance(defaults, dict) or set(defaults) - set(ids):
        raise ValidationError(msg('server.16ac545428a4'))
    from .campaigns import validate_environment
    validate_environment({'components': defaults}, {})
    if any(set(values) - {'ref', 'sha', 'digest'} for values in defaults.values()):
        raise ValidationError(msg('server.ec73e93ad247'))
    cleaned = {cid: {key: val.strip() for key, val in values.items() if val.strip()} for cid, values in defaults.items()}
    if any(cleaned.values()):
        rule['defaults'] = {cid: values for cid, values in cleaned.items() if values}
    return rule

def policy_snapshot(project):
    rule=project.run_policy
    ids=rule.get('components',[])
    names={str(c.id):c.name for c in DeliveryComponent.objects.filter(project=project)}
    if set(ids)-names.keys():raise ValidationError(msg('server.c07991bdb15b'))
    return {'revision':project.revision, 'baseline':{k:{} for k in ids},
            'required_fields':copy.deepcopy(rule.get('required_fields',[])),
            'component_names':{k:names[k] for k in ids}}

def version_suggestions(project, policy):
    """Return editable suggestions separately from required and observed data."""
    names = policy['component_names']
    if not names:
        return {}
    suggestions = {cid: {'values': values, 'source': 'project'} for cid, values in
                   project.run_policy.get('defaults', {}).items() if cid in names and values}
    if len(suggestions) == len(names):
        return suggestions
    # Use one identifiable CI manifest. Do not assemble a fictitious build
    # from multiple runs or infer shell revisions from a shared repository.
    latest = (Run.objects.filter(project=project, kind='auto', metadata__has_key='components')
              .exclude(metadata__components={}).order_by('-created_at', '-pk')
              .values('id', 'created_at', 'metadata__components').first())
    if not latest or not isinstance(latest['metadata__components'], dict):
        return suggestions
    def key(name):
        return re.sub(r'[-_\s]+', '-', name.casefold())
    all_names = DeliveryComponent.objects.filter(project=project).values_list('name', flat=True)
    names_count = Counter(key(name) for name in all_names)
    manifest = latest['metadata__components']
    keys_count = Counter(key(name) for name in manifest)
    versions = {key(name): sha for name, sha in manifest.items()}
    for cid, name in names.items():
        slug = key(name)
        sha = versions.get(slug)
        if (cid not in suggestions and names_count[slug] == keys_count[slug] == 1
                and isinstance(sha, str) and re.fullmatch(r'(?:[0-9a-fA-F]{40}|[0-9a-fA-F]{64})', sha)):
            suggestions[cid] = {'values': {'ref': sha, 'sha': sha}, 'source': 'ci',
                                'run': str(latest['id']), 'recorded_at': latest['created_at']}
    return suggestions


def validate_run_environment(run, environment):
    from .campaigns import validate_environment
    validate_environment(environment,run.metadata.get('passport_policy',{}))
    validate_environment(environment,run.metadata.get('campaign',{}))
