"""One component tree with immutable history and explicit reversible node aliases."""
import copy
from types import SimpleNamespace
import pytest
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from tms.models import AutomationSource, Component, Case, CaseVersion, Project, Execution
from tms.component_consolidation import (consolidate_components, canonical_component_map,
    canonicalize_component_ids, resolve_component_id, expand_component_ids)
from tms.domain import Conflict


@pytest.fixture
def nodes(world):
    source = AutomationSource.objects.create(project=world.project, name='Product tests',
        repository_url='https://gitlab.example/team/tests', branch='dev', directory='Atlas',
        updated_by=world.users['owner'])
    old = Component.objects.create(project=world.project, name='Backend')
    target = Component.objects.create(project=world.project, name='Backend', source=source,
                                      source_path='Atlas/components/backend')
    child = Component.objects.create(project=world.project, parent=old, name='Custom SNMP checks', local_override=True)
    return SimpleNamespace(source=source, old=old, target=target, child=child,
                           pairs=[{'from': str(old.id), 'to': str(target.id)}])


def preview(world, nodes, pairs=None):
    return consolidate_components(world.project.id, pairs or nodes.pairs, world.users['owner'])


def apply(world, nodes, report=None, pairs=None):
    report = report or preview(world, nodes, pairs)
    return consolidate_components(world.project.id, pairs or nodes.pairs, world.users['owner'],
                                  apply=True, expected_fingerprint=report['fingerprint'])


def make_version(world, nodes, key='CUSTOM-1', state='draft'):
    case = Case.objects.create(project=world.project, key=key)
    case.components.set([nodes.old, nodes.target])
    version = CaseVersion.objects.create(case=case, number=1, author=world.users['editor'], state=state,
        title='Independent check', payload={'steps': [{'id': 's1', 'action': 'Observe', 'expected': 'Correct'}]})
    version.components.set([nodes.old, nodes.target])
    return version


def test_dry_run_changes_nothing(world, nodes):
    version = make_version(world, nodes)
    before = list(Component.objects.values('id', 'parent_id', 'archived', 'redirect_to_id'))
    report = preview(world, nodes)
    assert report['changed'] and not report['applied']
    assert len(report['draft_changes']) == len(report['case_changes']) == 1
    assert report['reparented'][0]['id'] == str(nodes.child.id)
    assert list(Component.objects.values('id', 'parent_id', 'archived', 'redirect_to_id')) == before
    version.refresh_from_db(); assert version.revision == 1


def test_consolidation_keeps_ids_unique_children_and_draft_content(world, nodes):
    version = make_version(world, nodes)
    before = copy.deepcopy(version.payload)
    report = apply(world, nodes)
    assert report['applied']
    nodes.old.refresh_from_db(); nodes.child.refresh_from_db(); version.refresh_from_db()
    assert nodes.old.archived and nodes.old.redirect_to_id == nodes.target.id
    assert nodes.child.parent_id == nodes.target.id and nodes.child.local_override
    assert version.payload == before and version.revision == 2
    assert version.contributors == [world.users['owner'].id]
    assert list(version.components.values_list('id', flat=True)) == [nodes.target.id]
    assert list(version.case.components.values_list('id', flat=True)) == [nodes.target.id]
    assert Case.objects.count() == CaseVersion.objects.count() == 1


@pytest.mark.parametrize('state', ['approved', 'review', 'catalog'])
def test_immutable_versions_keep_old_ids_but_current_classification_resolves(world, nodes, state):
    version = make_version(world, nodes, state=state)
    before = copy.deepcopy(version.payload)
    apply(world, nodes)
    version.refresh_from_db()
    assert version.payload == before and version.revision == 1
    assert set(version.components.values_list('id', flat=True)) == {nodes.old.id, nodes.target.id}
    assert canonicalize_component_ids(world.project, version.components.values_list('id', flat=True)) == [str(nodes.target.id)]
    assert str(nodes.old.id) in expand_component_ids(world.project, nodes.target.id, include_descendants=False)
    assert str(nodes.child.id) in expand_component_ids(world.project, nodes.old.id)


def test_old_draft_and_run_snapshot_are_not_rewritten(world, nodes, run):
    version = make_version(world, nodes, key='CUSTOM-HISTORY')
    latest = CaseVersion.objects.create(case=version.case, number=2, state='draft', title='Next',
                                        payload=version.payload, author=world.users['editor'])
    latest.components.set([nodes.old])
    execution = Execution.objects.first()
    execution.snapshot = {**execution.snapshot, 'components': [str(nodes.old.id)]}; execution.save()
    before = list(Execution.objects.values('id', 'snapshot', 'results'))
    apply(world, nodes)
    version.refresh_from_db(); latest.refresh_from_db()
    assert nodes.old in version.components.all() and version.revision == 1
    assert latest.revision == 2 and nodes.old not in latest.components.all()
    assert list(Execution.objects.values('id', 'snapshot', 'results')) == before


def test_second_apply_is_noop(world, nodes):
    make_version(world, nodes)
    report = preview(world, nodes); apply(world, nodes, report)
    again = apply(world, nodes, report)
    assert not again['changed'] and not again['applied']
    assert CaseVersion.objects.get().revision == 2


def test_changed_preview_or_missing_fingerprint_blocks_write(world, nodes):
    report = preview(world, nodes)
    nodes.child.name = 'Renamed meanwhile'; nodes.child.save()
    with pytest.raises(Conflict): apply(world, nodes, report)
    with pytest.raises(Conflict):
        consolidate_components(world.project.id, nodes.pairs, world.users['owner'], apply=True)
    nodes.old.refresh_from_db(); assert not nodes.old.archived


def test_explicit_nested_pairs_merge_only_selected_nodes(world, nodes):
    other = Component.objects.create(project=world.project, parent=nodes.target, name='SNMP')
    grandchild = Component.objects.create(project=world.project, parent=nodes.child, name='Rare device')
    pairs = nodes.pairs + [{'from': str(nodes.child.id), 'to': str(other.id)}]
    apply(world, nodes, pairs=pairs)
    grandchild.refresh_from_db(); nodes.child.refresh_from_db()
    assert grandchild.parent_id == other.id and nodes.child.archived
    assert resolve_component_id(world.project, nodes.child.id) == str(other.id)


def test_target_inside_old_subtree_is_rejected(world, nodes):
    nodes.target.parent = nodes.child; nodes.target.save()
    with pytest.raises(ValidationError): preview(world, nodes)


def test_project_isolation_and_owner_permission(world, nodes):
    foreign = Project.objects.create(name='Other', key='OTHER')
    component = Component.objects.create(project=foreign, name='Backend')
    with pytest.raises(ValidationError):
        preview(world, nodes, [{'from': str(nodes.old.id), 'to': str(component.id)}])
    with pytest.raises(PermissionDenied):
        consolidate_components(world.project.id, nodes.pairs, world.users['viewer'])
    with pytest.raises(NotFound): resolve_component_id(world.project, component.id)


def test_import_mount_and_import_identity_are_preserved(world, nodes):
    nodes.source.parent = nodes.old; nodes.source.save()
    with pytest.raises(ValidationError): preview(world, nodes)
    nodes.source.parent = None; nodes.source.save()
    with pytest.raises(ValidationError):
        preview(world, nodes, [{'from': str(nodes.target.id), 'to': str(nodes.old.id)}])


def test_redirect_corruption_is_rejected_instead_of_leaking_or_looping(world, nodes):
    nodes.old.redirect_to = nodes.target; nodes.old.save()
    nodes.target.redirect_to = nodes.old; nodes.target.save()
    with pytest.raises(ValidationError): canonical_component_map(world.project)
    foreign = Project.objects.create(name='Other', key='OTHER')
    outsider = Component.objects.create(project=foreign, name='Secret')
    nodes.target.redirect_to = outsider; nodes.target.save()
    with pytest.raises(ValidationError): canonical_component_map(world.project)


def test_same_name_does_not_merge_unlisted_node(world, nodes):
    unrelated = Component.objects.create(project=world.project, name='Backend')
    apply(world, nodes)
    unrelated.refresh_from_db()
    assert not unrelated.archived and unrelated.redirect_to_id is None
