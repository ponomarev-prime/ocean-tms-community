from tms.presentation import msg
"""Explicit source identities; labels are never matching keys."""
from urllib.parse import urlsplit
from django.db import transaction
from rest_framework.exceptions import ValidationError
from .models import AutomationTest, CatalogSnapshot, CaseVersion, Execution, ImportJob, AutomationSource
from .domain import audit, Conflict


def repository_key(url):
    u=urlsplit(str(url or ''))
    if u.scheme not in ('http','https') or not u.hostname or u.username or u.password:return None
    return u.netloc.lower(),u.path.rstrip('/').removesuffix('.git')


def observed_repository(job,info):
    if job.connection_id:
        url=job.metadata.get('url','');suffix='/-/jobs/'+str(job.remote_job)
        return repository_key(url[:-len(suffix)]) if url.endswith(suffix) else None
    return repository_key(info.get('repository_url'))


def candidate(job,info,rec):
    aid=rec.get('catalog_id') or rec.get('automation_id','')
    qs=AutomationTest.objects.filter(source__project=job.project).select_related('source','linked_version__case','case')
    sid=rec.get('source_id') or info.get('source_id')
    if sid:
        import uuid
        try:qs=qs.filter(source_id=uuid.UUID(str(sid)))
        except ValueError:return None
    repo=observed_repository(job,info)
    rows=[t for t in qs if not repo or repository_key(t.source.repository_url)==repo]
    exact=[t for t in rows if t.automation_id==aid]
    if exact:return exact[0] if len(exact)==1 else None
    # Legacy nodeid aliases require verified repository provenance, or explicit source.
    if not (repo or sid):return None
    aliases=[t for t in rows if aid in t.data.get('previous_ids',[]) or
             rec.get('nodeid') in t.data.get('legacy_nodeids',[])]
    return aliases[0] if len(aliases)==1 else None


def exact_version(test,info):
    if test.linked_version_id:return None
    sha=info.get('tests_sha') or info.get('commit') or info.get('sha')
    if not sha:return None
    for snap in CatalogSnapshot.objects.filter(source=test.source,state='applied',commit=sha).order_by('-created_at'):
        for row in snap.changes:
            if row['automation_id']==test.automation_id and row.get('version_id') and row['automation_id'] in snap.applied_ids:
                return CaseVersion.objects.filter(pk=row['version_id'],case=test.case,state='catalog').first()
    return None


@transaction.atomic
def reconcile_results(source,user,revision,apply=False):
    source=AutomationSource.objects.select_for_update().get(pk=source.pk)
    if revision!=source.revision:raise Conflict()
    rows=Execution.objects.filter(run__project=source.project,run__kind='auto',case__isnull=True).select_related('run').order_by('pk')
    if rows.count()>10000:raise ValidationError(msg('server.f310cfaa5e57'))
    matches=[];unmatched=0
    for ex in rows.select_for_update():
        jobs=list(ImportJob.objects.filter(run=ex.run).order_by('created_at'))
        candidates={}
        for job in jobs:
            test=candidate(job,ex.run.metadata,ex.raw)
            if test:candidates[str(test.pk)]=test
        if len(candidates)!=1 or next(iter(candidates.values())).source_id!=source.pk:
            unmatched+=1;continue
        test=next(iter(candidates.values()));version=exact_version(test,ex.run.metadata)
        case=version.case if version else test.linked_version.case if test.linked_version_id else test.case
        matches.append({'execution':str(ex.pk),'key':case.key,'automation_id':test.automation_id,
                        'version':version.number if version else None})
        if apply:
            # Only enrich the binding; preserve original raw, statuses, timings and snapshots of execution.
            ex.case=case;ex.version=version
            ex.snapshot={**ex.snapshot,'key':case.key,'unmatched':False,'version_unknown':version is None,
                         'catalog_identity':{'source':str(source.pk),'automation_id':test.automation_id,
                                             'catalog_commit':test.commit,'matched_by':'stable_id_or_explicit_alias'}}
            if version:ex.snapshot['version']=version.number
            ex.revision+=1;ex.save(update_fields=['case','version','snapshot','revision'])
    if apply:audit(user,source.project,'catalog.results.link',source.pk,{'count':len(matches),'execution_ids':[m['execution'] for m in matches]})
    return {'matched':len(matches),'unmatched':unmatched,'applied':apply,'matches':matches}


def receive_catalogs(job,info,manifest,root):
    """Verified bundle files become previews. Import never silently accepts a catalog."""
    import json
    from .source_catalog import prepare
    for entry in manifest.get('files',[]):
        if entry.get('kind')!='catalog':continue
        if entry['size']>16*1024*1024:raise ValidationError(msg('server.64b77fd84ecc'))
        data=json.loads((root/entry['path']).read_text(encoding='utf-8'))
        if data.get('commit')!=(info.get('tests_sha') or info.get('commit') or info.get('sha')):
            raise ValidationError(msg('server.48d14d93c66d'))
        repo=observed_repository(job,info) or repository_key(data.get('repository_url'))
        sources=[s for s in AutomationSource.objects.filter(project=job.project,branch=data.get('branch'))
                 if repository_key(s.repository_url)==repo]
        if len(sources)!=1:continue
        source=sources[0];token={'collection_sha256':entry['sha256']}
        with transaction.atomic():
            AutomationSource.objects.select_for_update().get(pk=source.pk)
            if any(token in s.diagnostics for s in CatalogSnapshot.objects.filter(source=source,commit=data['commit'])):continue
            snap=CatalogSnapshot.objects.create(source=source,author=job.author,source_revision=source.revision,branch=source.branch,diagnostics=[token])
            prepare(snap,data)
