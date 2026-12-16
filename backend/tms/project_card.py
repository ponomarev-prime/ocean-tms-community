from tms.presentation import msg
"""Project passport and product map. No repository code is fetched or executed."""
from urllib.parse import urlsplit

from django.core.validators import URLValidator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import transaction
from rest_framework import serializers
from rest_framework.exceptions import ValidationError

from .models import Project, DeliveryComponent, Component, CatalogSnapshot
from .domain import access, audit, Conflict
from .catalog import current_versions


def public_url(value):
    if not value:
        return value
    try:
        URLValidator(schemes=['http', 'https'])(value)
        parsed = urlsplit(value)
        if parsed.username or parsed.password:
            raise ValueError()
    except (DjangoValidationError, ValueError):
        raise ValidationError(msg('server.2dfdf49f1486'))
    return value


class ResourceSerializer(serializers.Serializer):
    title = serializers.CharField(max_length=180)
    kind = serializers.ChoiceField(choices=['documentation', 'requirements', 'tracker', 'repository', 'environment', 'other'])
    url = serializers.CharField(max_length=1000, validators=[public_url])


class CardSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=180)
    description = serializers.CharField(max_length=20000, allow_blank=True)
    resources = ResourceSerializer(many=True)
    run_policy = serializers.JSONField(required=False)

    def validate_resources(self, value):
        if len(value) > 100:
            raise ValidationError(msg('server.85ee8ea1bbac'))
        return value


@transaction.atomic
def save_card(project, user, data):
    access(user, project, owner=True)
    project = Project.objects.select_for_update().get(pk=project.pk)
    if type(data.get('revision')) is not int or data['revision'] != project.revision:
        raise Conflict()
    ser = CardSerializer(data=data)
    ser.is_valid(raise_exception=True)
    if 'run_policy' in ser.validated_data:
        from .run_passport import validate_policy
        ser.validated_data['run_policy']=validate_policy(ser.validated_data['run_policy'],project)
    for key, value in ser.validated_data.items():
        setattr(project, key, value)
    project.revision += 1
    project.save(update_fields=['name', 'description', 'resources', 'run_policy', 'revision'])
    audit(user, project, 'project.card.update', project.id, {'revision': project.revision})
    return project


class ProductComponentSerializer(serializers.ModelSerializer):
    class Meta:
        model = DeliveryComponent
        fields = '__all__'
        read_only_fields = ['revision', 'created_at']

    def validate(self, attrs):
        project = self.instance.project if self.instance else attrs['project']
        parent = attrs.get('parent', self.instance.parent if self.instance else None)
        visited = {self.instance.pk} if self.instance else set()
        cursor = parent
        while cursor:
            if cursor.project_id != project.pk:
                raise ValidationError(msg('server.f96d9e385e8b'))
            if cursor.pk in visited:
                raise ValidationError(msg('server.b7e8bb4c9923'))
            visited.add(cursor.pk)
            cursor = cursor.parent
        folders = attrs.get('folders', [])
        if len(folders) > 500 or any(f.project_id != project.pk or f.archived or f.redirect_to_id for f in folders):
            raise ValidationError(msg('server.29781e89720c'))
        for field in ('services', 'code_paths'):
            value = attrs.get(field, [])
            if not isinstance(value, list) or len(value) > 100 or any(not isinstance(s, str) or not s.strip() or len(s) > 512 for s in value):
                raise ValidationError({field: msg('server.ca279345b64b')})
        if len(attrs.get('description', '')) > 20000:
            raise ValidationError(msg('server.b6e4f8901421'))
        for field in ('repository_url', 'evidence_url'):
            if field in attrs:
                public_url(attrs[field])
        return attrs


def project_card(project, user):
    role = access(user, project)
    from .component_consolidation import canonical_component_map
    aliases = canonical_component_map(project)
    def canonical(key):
        return aliases.get(str(key), str(key))
    folders = list(Component.objects.filter(project=project, archived=False, redirect_to__isnull=True).order_by('name'))
    children = {}
    for folder in folders:
        children.setdefault(str(folder.parent_id), []).append(str(folder.pk))

    def descend(ids):
        result, pending = set(), list(ids)
        while pending:
            key = pending.pop()
            if key not in result:
                result.add(key)
                pending.extend(children.get(key, []))
        return result

    components = list(DeliveryComponent.objects.filter(project=project).prefetch_related('folders').order_by('name', 'id'))
    coverage = {str(c.pk): descend(canonical(f.pk) for f in c.folders.all()) for c in components}
    # Product parent totals include child modules without counting a case twice.
    for component in components:
        cursor, seen = component.parent_id, set()
        while cursor and str(cursor) not in seen:
            seen.add(str(cursor))
            if str(cursor) not in coverage:
                break
            coverage[str(cursor)].update(coverage[str(component.pk)])
            cursor = next((c.parent_id for c in components if c.pk == cursor), None)
    versions = list(current_versions().filter(case__project=project).only('id', 'state', 'case_id').prefetch_related('components'))
    # Resolve former folder IDs after consolidation before matching the map.
    refs = [(v, {aliases.get(str(f.pk), str(f.pk)) for f in v.components.all()}) for v in versions]
    rows = []
    for component in components:
        linked = [v for v, ids in refs if ids & coverage[str(component.pk)]]
        row = ProductComponentSerializer(component).data
        row['folders'] = list(dict.fromkeys(canonical(f.pk) for f in component.folders.all()))
        row['coverage'] = {
            'cases': len(linked), 'manual': sum(v.state != 'catalog' for v in linked),
            'auto': sum(v.state == 'catalog' for v in linked),
            'approved': sum(v.state == 'approved' for v in linked),
        }
        rows.append(row)
    sources = []
    snapshots = {}
    for snap in CatalogSnapshot.objects.filter(source__project=project).defer('items', 'changes', 'diagnostics', 'structure_map', 'structure_diff').order_by('source_id', '-created_at').distinct('source_id'):
        snapshots[str(snap.source_id)] = snap
    applied = {}
    for snap in CatalogSnapshot.objects.filter(source__project=project, state='applied').defer('items', 'changes', 'diagnostics', 'structure_map', 'structure_diff').order_by('source_id', '-created_at').distinct('source_id'):
        applied[str(snap.source_id)] = snap
    for source in project.automation_sources.all().order_by('name'):
        last, accepted = snapshots.get(str(source.pk)), applied.get(str(source.pk))
        sources.append({'id': str(source.pk), 'name': source.name, 'repository_url': source.repository_url,
                        'branch': source.branch, 'directory': source.directory,
                        'accepted_commit': accepted.commit if accepted else '',
                        'accepted_branch': accepted.branch if accepted else '',
                        'commit_metadata': accepted.commit_metadata if accepted else {},
                        'commit_url': source.repository_url.removesuffix('.git').rstrip('/') + '/-/commit/' + accepted.commit if accepted else '',
                        'settings_changed': bool(accepted and accepted.source_revision != source.revision),
                        'checked_commit': last.commit if last else '',
                        'checked_branch': last.branch if last else '',
                        'checked_at': last.updated_at if last else None,
                        'state': last.state if last else 'not_checked',
                        'profile': last.profile if last else '', 'complete': last.complete if last else False})
    return {
        'project': {'id': str(project.pk), 'key': project.key, 'name': project.name, 'description': project.description,
                    'resources': project.resources, 'run_policy': project.run_policy, 'revision': project.revision},
        'can_edit': role == 'owner', 'can_edit_components': role in ('owner', 'editor'),
        'owners': list(project.members.filter(role='owner', user__is_active=True).values('user_id', 'user__username')),
        'components': rows,
        'folders': [{'id': str(f.pk), 'name': f.name, 'parent': str(f.parent_id) if f.parent_id else None,
                     'source': str(f.source_id) if f.source_id else None, 'local_override': f.local_override} for f in folders],
        'sources': sources,
        'coverage_note': msg('server.53778f22dd8c'),
    }
