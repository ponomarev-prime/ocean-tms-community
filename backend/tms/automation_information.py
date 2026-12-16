"""Read-only provenance projection, including historical catalog revisions."""
from collections import defaultdict
from urllib.parse import quote
from django.db.models import Q
from .models import AutomationTest, CatalogSnapshot
from .component_mapping import mapped_node


def information_for_versions(versions):
    versions = list(versions)
    ids = [v.case_id for v in versions]
    tests = list(AutomationTest.objects.filter(Q(case_id__in=ids) | Q(linked_version__case_id__in=ids))
                 .select_related('source', 'linked_version'))
    by_case = defaultdict(list)
    for test in tests:
        by_case[test.case_id].append(test)
        if test.linked_version_id:
            by_case[test.linked_version.case_id].append(test)
    snapshots = defaultdict(list)
    commits = {v.payload.get('automation', {}).get('commit') for v in versions} | {t.commit for t in tests}
    for snap in CatalogSnapshot.objects.filter(source_id__in={t.source_id for t in tests}, commit__in=commits,
            state='applied').only('source_id','commit','profile','branch','complete','applied_ids','items').order_by('created_at'):
        snapshots[(snap.source_id, snap.commit)].append(snap)
    result = {}
    for version in versions:
        links = []
        for test in by_case[version.case_id]:
            own = test.case_id == version.case_id
            saved = version.payload.get('automation', {}) if own else {}
            commit = saved.get('commit', test.commit)
            item = {}; snap = None
            for candidate in snapshots[(test.source_id, commit)]:
                match = next((i for i in candidate.items if i['automation_id'] == test.automation_id), None)
                if match is not None and test.automation_id in candidate.applied_ids:
                    item = match; snap = candidate; break
            # Current catalog metadata must not be substituted for an older revision.
            if not item and commit == test.commit:
                item = test.data
            path = saved.get('path', item.get('path', ''))
            repository = saved.get('repository_url', test.source.repository_url)
            node = mapped_node(test.source, path)
            profile = saved.get('profile', snap.profile if snap else '')
            links.append({'source_id': str(test.source_id), 'source_name': test.source.name,
                'repository_url': repository, 'branch': saved.get('branch', snap.branch if snap else ''),
                'commit': commit, 'path': path, 'automation_id': test.automation_id,
                'nodeid': saved.get('nodeid', item.get('nodeid', '')),
                'source_url': repository.rstrip('/') + '/-/blob/' + quote(commit, safe='') + '/' + quote(path, safe='/') if path and commit else '',
                'provisional': saved.get('provisional', item.get('provisional', True)),
                'description': version.payload.get('description', '') if own else item.get('description', ''),
                'discovery': 'static' if profile == 'static' else 'collection' if profile else 'unknown',
                'catalog_profile': profile, 'complete': saved.get('complete', snap.complete if snap else False),
                'component_path': node['path'] if node else '', 'component_status': 'mapped' if node else 'unmapped',
                'component_map_commit': test.source.component_map.get('commit', ''),
                'component_map_status': test.source.component_map.get('status', 'declared') if node else 'unmapped',
                'component_map_evidence': test.source.component_map.get('evidence', ''),
                'missing': test.missing, 'linked_version': str(test.linked_version_id) if test.linked_version_id else None})
        result[version.id] = {'automation_info': links[0] if links else None, 'automation_links': links,
                              'execution_kind': 'auto' if version.state == 'catalog' else 'linked' if links else 'manual'}
    return result
