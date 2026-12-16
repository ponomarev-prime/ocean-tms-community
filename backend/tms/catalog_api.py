from tms.presentation import msg
"""Project-scoped source configuration and explicit catalog acceptance."""
from django.db import transaction
from django.shortcuts import get_object_or_404
from rest_framework.decorators import action
from rest_framework.response import Response
from rest_framework.exceptions import ValidationError
from .api import ProjectView
from .models import AutomationSource, CatalogSnapshot, AutomationTest, Credential, Component, CaseVersion, Suite
from .serializers import serializer
from .domain import access, Conflict, audit
from .automation import validate_source
from .source_catalog import prepare, scan_source, apply_snapshot

SourceSerializer=serializer(AutomationSource, ['id','project','name','repository_url','branch','directory','revision',
    'verification','parent','credential','consent_by','import_docstrings','component_map','component_manifest','updated_at'])

class Sources(ProjectView):
    queryset=AutomationSource.objects.all();serializer_class=SourceSerializer

    @action(detail=True,methods=['post'],url_path='match-results')
    def match_results(self,request,pk=None):
        from .result_identity import reconcile_results
        source=self.get_object();access(request.user,source.project,write=True)
        if type(request.data.get('apply',False)) is not bool:raise ValidationError(msg('server.a009b26e2775'))
        return Response(reconcile_results(source,request.user,request.data.get('revision'),request.data.get('apply',False)))

    @transaction.atomic
    def create(self,request):
        project=self.project();access(request.user,project,owner=True)
        obj=AutomationSource(project=project,updated_by=request.user)
        self.configure(obj,request)
        obj.save();audit(request.user,project,'automation.source.create',obj.id)
        return Response(self.serializer_class(obj).data,status=201)

    def configure(self,obj,request):
        values=validate_source({**{k:getattr(obj,k) for k in ('repository_url','branch','directory')},**request.data})
        name=request.data.get('name',obj.name)
        if not isinstance(name,str) or not name.strip() or len(name)>160:raise ValidationError(msg('server.9dd45d6580ad'))
        obj.name=name.strip()
        for k,v in values.items():setattr(obj,k,v)
        if 'parent' in request.data:
            parent=get_object_or_404(Component,pk=request.data['parent'],project=obj.project) if request.data['parent'] else None
            cursor=parent
            while cursor:
                if cursor.source_id==obj.id:raise ValidationError(msg('server.78e578a2697f'))
                cursor=cursor.parent
            obj.parent=parent
        if 'credential' in request.data:
            obj.credential=get_object_or_404(Credential,pk=request.data['credential'],owner=request.user) if request.data['credential'] else None
            obj.consent_by=request.user if obj.credential else None
        if 'import_docstrings' in request.data:
            if type(request.data['import_docstrings']) is not bool:raise ValidationError(msg('server.219c0b96319a'))
            obj.import_docstrings=request.data['import_docstrings']
        if 'component_map' in request.data:
            from .component_mapping import validate_map
            obj.component_map=validate_map(obj,request.data['component_map'])
        if 'component_manifest' in request.data:
            from .source_catalog import valid_path
            path=request.data['component_manifest']
            if not valid_path(path) or len(path)>255:raise ValidationError(msg('server.6d74c21f5e38'))
            obj.component_manifest=path
        obj.updated_by=request.user;obj.verification={}

    @transaction.atomic
    def partial_update(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,owner=True)
        obj=AutomationSource.objects.select_for_update().get(pk=obj.pk)
        if request.data.get('revision')!=obj.revision:raise Conflict()
        # An accepted catalog belongs to one immutable repository identity.
        if (AutomationTest.objects.filter(source=obj).exists() or Component.objects.filter(source=obj).exists()) and any(
                request.data.get(k,getattr(obj,k))!=getattr(obj,k) for k in ('repository_url','directory')):
            raise ValidationError(msg('server.e5f4ad745190'))
        self.configure(obj,request);obj.revision+=1;obj.save()
        audit(request.user,obj.project,'automation.source.update',obj.id)
        return Response(self.serializer_class(obj).data)

    @action(detail=True,methods=['post'])
    def scan(self,request,pk=None):
        source=self.get_object();access(request.user,source.project,write=True)
        if request.data.get('revision')!=source.revision:raise Conflict()
        if not source.credential_id:raise ValidationError(msg('server.3686f6121609'))
        obj=CatalogSnapshot.objects.create(source=source,author=request.user,source_revision=source.revision,branch=source.branch)
        # The DB queue is authoritative; periodic reconciliation also dispatches it.
        try:scan_source.delay(str(obj.id))
        except Exception:pass
        return Response({'id':str(obj.id),'state':obj.state},status=202)

    @action(detail=True,methods=['post'],url_path='preview')
    def preview(self,request,pk=None):
        source=self.get_object();access(request.user,source.project,write=True)
        if request.data.get('revision')!=source.revision:raise Conflict()
        with transaction.atomic():
            obj=CatalogSnapshot.objects.create(source=source,author=request.user,source_revision=source.revision,branch=source.branch)
            prepare(obj,request.data.get('catalog'))
        return Response(serializer(CatalogSnapshot)(obj).data,status=201)

class Snapshots(ProjectView):
    queryset=CatalogSnapshot.objects.all();serializer_class=serializer(CatalogSnapshot)
    def get_queryset(self):
        qs=self.queryset.select_related('source__project')
        if not self.request.user.is_superuser:qs=qs.filter(source__project__members__user=self.request.user)
        if self.request.query_params.get('project'):qs=qs.filter(source__project_id=self.request.query_params['project'])
        if self.request.query_params.get('source'):qs=qs.filter(source_id=self.request.query_params['source'])
        return qs.order_by('-created_at','-id')
    @action(detail=True,methods=['post'])
    def apply(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.source.project,write=True)
        return Response(self.serializer_class(apply_snapshot(obj.id,request.user,request.data.get('selected'),request.data.get('mode','tests'))).data)

class AutomationTests(ProjectView):
    queryset=AutomationTest.objects.all();serializer_class=serializer(AutomationTest)
    get_queryset=Snapshots.get_queryset
    @action(detail=True,methods=['post'])
    @transaction.atomic
    def link(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.source.project,write=True)
        version=get_object_or_404(CaseVersion,pk=request.data.get('version'),case__project=obj.source.project,state='approved')
        obj.linked_version=version;obj.save(update_fields=['linked_version'])
        # Preserve the imported case and its evidence, but stop counting it twice.
        obj.case.archived=True;obj.case.save(update_fields=['archived'])
        for suite in Suite.objects.filter(project=obj.source.project):
            ids=suite.selection.get('case_ids')
            if ids is not None and str(obj.case_id) in ids:
                suite.selection={**suite.selection,'case_ids':list(dict.fromkeys(str(version.case_id) if i==str(obj.case_id) else i for i in ids))}
                suite.revision+=1;suite.save()
        audit(request.user,obj.source.project,'automation.link',obj.id,{'version':str(version.id)})
        return Response(self.serializer_class(obj).data)
