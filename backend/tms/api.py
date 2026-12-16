from tms.presentation import msg
import copy
import csv
import hashlib
import html
import io
import json
import secrets
import uuid
from django.contrib.auth import authenticate, login, logout, update_session_auth_hash, get_user_model
from django.contrib.auth.password_validation import validate_password
from django.contrib.auth.tokens import default_token_generator
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.mail import send_mail
from django.conf import settings
from django.db import transaction
from django.db.models import Count, Q, Avg, Window, F
from django.db.models.functions import RowNumber
from django.db.models.functions import Lower
from .catalog import current_versions, descendants, enrich_versions
from django.http import FileResponse, HttpResponse
from django.middleware.csrf import get_token
from django.shortcuts import get_object_or_404
from django.utils import timezone
from django.utils.encoding import force_bytes, force_str
from django.utils.http import urlsafe_base64_encode, urlsafe_base64_decode
from django.views.decorators.csrf import csrf_protect
from django.utils.decorators import method_decorator
from rest_framework.decorators import action
from rest_framework.views import APIView
from rest_framework.viewsets import ReadOnlyModelViewSet
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from .auth_limits import AuthUnavailable, known_device, protect, remember_device
from rest_framework.exceptions import ValidationError, PermissionDenied
from .run_start import start_manual_run
from .models import *
from .serializers import *
from .domain import access, audit, notify, create_case, change_version, version_action, create_run, save_step, selected_versions, completion_summary, Conflict, validate_payload

User=get_user_model()
def password(value,user=None):
    try:validate_password(value,user)
    except DjangoValidationError as exc:raise ValidationError(exc.messages)

class Session(APIView):
    permission_classes=[AllowAny]
    @method_decorator(csrf_protect)
    def post(self,request):
        username=request.data.get('username','')
        protect(request, 'login', username, 10, 10, 60, known_device(request, username))
        supplied=request.data.get('password','')
        if not isinstance(username,str) or not isinstance(supplied,str):
            raise ValidationError(msg('server.cdad9fc77a73'))
        user=authenticate(request,username=username,password=supplied)
        if user is None:raise ValidationError(msg('server.cdad9fc77a73'))
        login(request,user)
        response=self.get(request)
        remember_device(response, user.get_username())
        return response
    def get(self,request):
        token=get_token(request)
        u=request.user
        return Response({'csrf':token,'user':{'id':u.id,'username':u.username,'admin':u.is_superuser} if u.is_authenticated else None})
    @method_decorator(csrf_protect)
    def delete(self,request):
        logout(request);return Response(status=204)

class Password(APIView):
    def post(self,request):
        protect(request, 'change', request.user.get_username(), 10, 10, 60)
        if not request.user.check_password(request.data.get('current','')):raise ValidationError(msg('server.79197494a632'))
        value=request.data.get('password','');password(value,request.user)
        request.user.set_password(value);request.user.save();update_session_auth_hash(request,request.user)
        audit(request.user,None,'password.change',request.user.id)
        return Response({'ok':True})

class ResetPassword(APIView):
    permission_classes=[AllowAny]
    @method_decorator(csrf_protect)
    def post(self,request):
        confirming=bool(request.data.get('token'))
        account=request.data.get('uid' if confirming else 'email','')
        protect(request, 'reset-confirm' if confirming else 'reset-request', account, 5, 5, 3600)
        if not confirming and not settings.TMS_EMAIL_ENABLED:
            raise AuthUnavailable(msg('auth.resetDisabled'))
        if request.data.get('token'):
            try:user=User.objects.get(pk=force_str(urlsafe_base64_decode(request.data['uid'])),is_active=True)
            except (ValueError,TypeError,User.DoesNotExist,KeyError):raise ValidationError(msg('server.4c2fc1e3a436'))
            if not default_token_generator.check_token(user,request.data['token']):raise ValidationError(msg('server.4c2fc1e3a436'))
            value=request.data.get('password','');password(value,user);user.set_password(value);user.save()
            return Response({'ok':True})
        for user in User.objects.filter(email__iexact=request.data.get('email',''),is_active=True).exclude(email=''):
            link=f'{settings.TMS_PUBLIC_URL}/?reset={urlsafe_base64_encode(force_bytes(user.pk))}&token={default_token_generator.make_token(user)}'
            send_mail(msg('server.956811b0e2ae'),link,settings.DEFAULT_FROM_EMAIL,[user.email],fail_silently=False)
        return Response({'ok':True})

class Users(APIView):
    def get(self,request):
        if not request.user.is_superuser:raise PermissionDenied()
        return Response(list(User.objects.values('id','username','email','is_active','is_superuser').order_by('id')[:1000]))
    def post(self,request):
        if not request.user.is_superuser:raise PermissionDenied()
        password(request.data.get('password',''))
        name=str(request.data.get('username','')).strip()
        if not name or User.objects.filter(username=name).exists():raise ValidationError(msg('server.19ccb39eb335'))
        user=User.objects.create_user(name,request.data.get('email',''),request.data['password'])
        audit(request.user,None,'user.create',user.id)
        return Response({'id':user.id,'username':user.username},status=201)
    def patch(self,request):
        if not request.user.is_superuser:raise PermissionDenied()
        user=get_object_or_404(User,pk=request.data.get('id'))
        if user==request.user:raise ValidationError(msg('server.920bf8747651'))
        user.is_active=bool(request.data.get('is_active',True));user.save()
        audit(request.user,None,'user.active',user.id,{'active':user.is_active})
        return Response({'ok':True})

class Projects(ReadOnlyModelViewSet):
    serializer_class=ProjectSerializer
    @action(detail=True,methods=['get'],url_path='run-policy')
    def run_policy(self,request,pk=None):
        from .run_passport import policy_snapshot, version_suggestions, FIELDS
        p=self.get_object();access(request.user,p)
        policy = policy_snapshot(p)
        return Response({'policy':policy,'fields':FIELDS,'suggestions':version_suggestions(p, policy)})

    @action(detail=True,methods=['get','put'],url_path='card')
    def card(self,request,pk=None):
        from .project_card import project_card, save_card
        p=self.get_object()
        if request.method=='PUT':p=save_card(p,request.user,request.data)
        return Response(project_card(p,request.user))
    def get_queryset(self):
        return Project.objects.all().order_by('name') if self.request.user.is_superuser else Project.objects.filter(members__user=self.request.user).order_by('name')
    def create(self,request):
        if not request.user.is_superuser:raise PermissionDenied(msg('server.77dc5066b32f'))
        ser=self.serializer_class(data=request.data);ser.is_valid(raise_exception=True)
        with transaction.atomic():
            p=ser.save();Membership.objects.create(project=p,user=request.user,role='owner');audit(request.user,p,'project.create',p.id)
        return Response(ser.data,status=201)
    @action(detail=True,methods=['get','put'],url_path='automation-source')
    def automation_source(self,request,pk=None):
        from .automation import snapshot, save_source
        p=self.get_object();role=access(request.user,p,owner=request.method!='GET')
        source=save_source(p,request.user,request.data) if request.method=='PUT' else snapshot(p)
        return Response({'source':source,'can_edit':role=='owner'})

    @action(detail=True,methods=['post'],url_path='automation-source/check')
    def automation_source_check(self,request,pk=None):
        from .automation import verify_source
        p=self.get_object();access(request.user,p,owner=True)
        credential=get_object_or_404(Credential,pk=request.data.get('credential'),owner=request.user)
        return Response({'source':verify_source(p,request.user,credential,request.data.get('revision')),'can_edit':True})

    @action(detail=True,methods=['get','put'],url_path='case-template')
    def case_template(self,request,pk=None):
        from .case_templates import snapshot, defaults, validate_modules
        p=self.get_object();access(request.user,p,owner=request.method!='GET')
        if request.method=='PUT':
            with transaction.atomic():
                Project.objects.select_for_update().get(pk=p.pk)
                current=ProjectTemplate.objects.filter(project=p,kind='case').first()
                revision=current.revision if current else 0
                if type(request.data.get('revision')) is not int or request.data['revision']!=revision:
                    raise Conflict()
                modules=validate_modules(request.data.get('modules'))
                obj,_=ProjectTemplate.objects.update_or_create(project=p,kind='case',defaults={
                    'revision':revision+1,'modules':modules,'updated_by':request.user})
                audit(request.user,p,'template.update',obj.id,{'kind':'case','revision':obj.revision,'modules':modules})
        from .case_templates import expand
        return Response({'template':snapshot(p),'defaults':expand(), 'can_edit':access(request.user,p)=='owner'})

    @action(detail=True,methods=['get','post','delete'])
    def members(self,request,pk=None):
        p=self.get_object();access(request.user,p,owner=request.method!='GET')
        if request.method=='POST':
            u=get_object_or_404(User,username=request.data.get('username'),is_active=True)
            role=request.data.get('role')
            if role not in ['owner','editor','viewer']:raise ValidationError(msg('server.6bb0788de66d'))
            if role!='owner' and p.members.filter(user=u,role='owner').exists() and p.members.filter(role='owner').count()==1:raise ValidationError(msg('server.02a70e9eee67'))
            Membership.objects.update_or_create(project=p,user=u,defaults={'role':role});audit(request.user,p,'member.set',u.id,{'role':role})
        if request.method=='DELETE':
            target=get_object_or_404(Membership,project=p,user_id=request.data.get('user'))
            if target.role=='owner' and p.members.filter(role='owner').count()==1:raise ValidationError(msg('server.02a70e9eee67'))
            target.delete();audit(request.user,p,'member.remove',request.data.get('user'))
        return Response(list(p.members.values('user_id','user__username','role')))

class ProjectView(ReadOnlyModelViewSet):
    def project(self):
        value=self.request.query_params.get('project') or self.request.data.get('project')
        p=get_object_or_404(Project,pk=value);access(self.request.user,p,write=self.request.method not in ['GET','HEAD','OPTIONS'])
        return p
    def get_queryset(self):
        qs=self.queryset.all()
        if not self.request.user.is_superuser:qs=qs.filter(project__members__user=self.request.user)
        if self.request.query_params.get('project'):qs=qs.filter(project_id=self.request.query_params['project'])
        return qs.order_by('-created_at')

class Components(ProjectView):
    queryset=Component.objects.all();serializer_class=ComponentSerializer
    @transaction.atomic
    def create(self,request):
        p=self.project();name=str(request.data.get('name','')).strip()
        Project.objects.select_for_update().get(pk=p.pk)
        if not name:raise ValidationError(msg('server.e45da69c3ec3'))
        parent=get_object_or_404(Component,id=request.data['parent'],project=p,archived=False) if request.data.get('parent') else None
        obj=Component.objects.create(project=p,name=name,parent=parent);audit(request.user,p,'component.create',obj.id)
        return Response(self.serializer_class(obj).data,status=201)
    @transaction.atomic
    def partial_update(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,write=True)
        Project.objects.select_for_update().get(pk=obj.project_id)
        obj.refresh_from_db()
        if obj.redirect_to_id:raise ValidationError(msg('server.7c888d335ccf'))
        if 'parent' in request.data:
            parent=get_object_or_404(Component,id=request.data['parent'],project=obj.project,archived=False) if request.data['parent'] else None
            cursor=parent
            while cursor:
                if cursor.id==obj.id:raise ValidationError(msg('server.b7e8bb4c9923'))
                cursor=cursor.parent
            obj.parent=parent
        if 'name' in request.data:obj.name=request.data['name']
        if obj.source_id and ('name' in request.data or 'parent' in request.data):obj.local_override=True
        if 'archived' in request.data:obj.archived=bool(request.data['archived'])
        obj.save();audit(request.user,obj.project,'component.update',obj.id)
        return Response(self.serializer_class(obj).data)

class Versions(ReadOnlyModelViewSet):
    serializer_class=VersionSerializer
    def get_queryset(self):
        q=CaseVersion.objects.select_related('case','author').prefetch_related('components')
        if self.action in ('list','selection') and self.request.query_params.get('latest')=='1':q=q.filter(pk__in=current_versions().values('pk'))
        if not self.request.user.is_superuser:q=q.filter(case__project__members__user=self.request.user)
        for query,field in [('project','case__project_id'),('case','case_id'),('state','state')]:
            if self.request.query_params.get(query):q=q.filter(**{field:self.request.query_params[query]})
        component=self.request.query_params.get('component')
        if component=='unassigned':q=q.filter(components__isnull=True)
        elif component:
            obj=get_object_or_404(Component,pk=component);access(self.request.user,obj.project)
            from .component_consolidation import expand_component_ids
            q=q.filter(components__id__in=expand_component_ids(obj.project,component,self.request.query_params.get('subtree')=='1'))
        task=self.request.query_params.get('task')
        if task=='unlinked':q=q.filter(Q(payload__links=[])|Q(payload__links__isnull=True))
        elif task:q=q.filter(payload__links__contains=[{'url':task}])
        if self.action in ('list','selection') and not self.request.query_params.get('archived'):q=q.filter(case__archived=False)
        if self.request.query_params.get('search'):q=q.filter(Q(title__icontains=self.request.query_params['search'])|Q(case__key__icontains=self.request.query_params['search']))
        if self.request.query_params.get('tag'):q=q.filter(payload__tags__contains=[self.request.query_params['tag']])
        if self.request.query_params.get('source'):q=q.filter(case__automationtest__source_id=self.request.query_params['source'])
        mode=self.request.query_params.get('automation')
        if self.request.query_params.get('hide_auto')=='1':q=q.exclude(state='catalog')
        if mode=='auto':q=q.filter(state='catalog')
        elif mode=='manual':q=q.exclude(state='catalog')
        if self.request.query_params.get('ordering')=='title':return q.order_by(Lower('title'),'case__key').distinct()
        return q.order_by('-created_at').distinct()
    def list(self,request):
        page=self.paginate_queryset(self.get_queryset())
        return self.get_paginated_response(enrich_versions(page,list(self.get_serializer(page,many=True).data)))
    @action(detail=False,methods=['get'])
    def selection(self,request):
        qs=self.get_queryset()
        if qs.count()>20000:raise ValidationError(msg('server.dc3607f228b4'))
        return Response({'case_ids':list(dict.fromkeys(str(v) for v in qs.values_list('case_id',flat=True)))})
    def create(self,request):
        p=get_object_or_404(Project,id=request.data.get('project'))
        v=create_case(p,request.user,request.data);return Response(self.serializer_class(v).data,status=201)
    def partial_update(self,request,pk=None):
        self.get_object();v=change_version(pk,request.user,request.data)
        return Response(self.serializer_class(v).data)
    @action(detail=True,methods=['post'])
    def transition(self,request,pk=None):
        self.get_object();v=version_action(pk,request.user,request.data.get('action'),request.data.get('comment',''))
        return Response(self.serializer_class(v).data)
    @action(detail=True,methods=['get'])
    def history(self,request,pk=None):
        from .version_history import history
        return Response(history(self.get_object(),request.user))
    @action(detail=True,methods=['get'])
    def compare(self,request,pk=None):
        from .version_history import compare
        return Response(compare(self.get_object(),request.user,request.query_params.get('other')))
    @action(detail=True,methods=['post'])
    def restore(self,request,pk=None):
        from .version_history import restore
        self.get_object()
        version=restore(pk,request.user,request.data)
        return Response(self.serializer_class(version).data,status=201)
    @action(detail=True,methods=['get','post'])
    def comments(self,request,pk=None):
        version=self.get_object();access(request.user,version.case.project,write=request.method=='POST')
        if request.method=='POST':
            from .case_templates import effective_template
            template=effective_template(version)
            if not any(m['id']=='comments' and m['enabled'] for m in template['modules']):
                raise ValidationError(msg('server.19d08ee3513a'))
            text=request.data.get('text','')
            if not isinstance(text,str) or not text.strip() or len(text)>10000:
                raise ValidationError(msg('server.641e28f11366'))
            with transaction.atomic():
                c=CaseComment.objects.create(version=version,author=request.user,text=text.strip())
                audit(request.user,version.case.project,'comment.create',version.id,{'comment_id':str(c.id)})
        try:offset=max(0,int(request.query_params.get('offset',0)))
        except (ValueError,TypeError):raise ValidationError(msg('server.1dcdf80de402'))
        qs=version.comments.select_related('author')
        rows=list(qs[offset:offset+51])
        return Response({'results':[{'id':str(c.id),'text':c.text,'author':c.author.username,'created_at':c.created_at} for c in rows[:50]],'next_offset':offset+50 if len(rows)>50 else None})

    @action(detail=True,methods=['post'])
    def archive(self,request,pk=None):
        v=self.get_object();access(request.user,v.case.project,write=True);v.case.archived=True;v.case.save()
        audit(request.user,v.case.project,'case.archive',v.case_id);return Response({'ok':True})

class SimpleProjectView(ProjectView):
    allowed=[]
    def create(self,request):
        p=self.project();data={k:request.data[k] for k in self.allowed if k in request.data}
        ser=self.serializer_class(data={**data,'project':str(p.id)})
        ser.is_valid(raise_exception=True);obj=ser.save();audit(request.user,p,'create.'+obj._meta.model_name,obj.id)
        return Response(ser.data,status=201)
    def partial_update(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,write=True)
        ser=self.serializer_class(obj,data={k:request.data[k] for k in self.allowed if k in request.data},partial=True)
        ser.is_valid(raise_exception=True);ser.save();audit(request.user,obj.project,'update.'+obj._meta.model_name,obj.id)
        return Response(ser.data)

class Suites(SimpleProjectView):
    queryset=Suite.objects.all();serializer_class=serializer(Suite);allowed=['name','selection','description']

    def validate_selection(self, project, selection):
        if not isinstance(selection, dict):raise ValidationError(msg('server.fcf02c126751'))
        if set(selection)-{'case_ids','version_ids','component','type','priority','external_id','search','tag'}:raise ValidationError(msg('server.467d950132e1'))
        if 'version_ids' in selection:
            ids=selection['version_ids']
            if not isinstance(ids,list) or len(ids)>20000:raise ValidationError(msg('server.4443a9f1d1ae'))
            try:ids=[str(uuid.UUID(str(v))) for v in ids]
            except (ValueError,TypeError):raise ValidationError(msg('server.1e402ef996dd'))
            if set(ids)-set(str(v) for v in CaseVersion.objects.filter(case__project=project,id__in=ids,state__in=['approved','catalog']).values_list('id',flat=True)):
                raise ValidationError(msg('server.d4b2690b6662'))
        for key in ['component','type','priority','external_id','search']:
            if key in selection and not isinstance(selection[key], str):raise ValidationError(msg('server.5a6b85f70c6e')+key)
        if selection.get('type') and selection['type'] not in ['api','ui','e2e']:raise ValidationError(msg('server.c286b177e1c3'))
        ids=selection.get('case_ids')
        if ids is not None:
            if not isinstance(ids,list) or len(ids)>20000:raise ValidationError(msg('server.411c92e77557'))
            try:ids=[str(uuid.UUID(str(value))) for value in ids]
            except (ValueError,TypeError,AttributeError):raise ValidationError(msg('server.5667954e9abe'))
            if set(ids)-set(str(v) for v in Case.objects.filter(project=project,id__in=ids).values_list('id',flat=True)):raise ValidationError(msg('server.42d427783466'))
        if selection.get('component'):
            try:component=uuid.UUID(selection['component'])
            except (ValueError,TypeError):raise ValidationError(msg('server.4d39f25a48e7'))
            if not Component.objects.filter(project=project,id=component).exists():raise ValidationError(msg('server.01d553d5e466'))
        return selection

    def create(self,request):
        self.validate_selection(self.project(),request.data.get('selection',{}))
        return super().create(request)

    def partial_update(self,request,pk=None):
        obj=self.get_object()
        if obj.source_id:raise ValidationError(msg('server.589d92e69520'))
        if 'selection' in request.data:self.validate_selection(obj.project,request.data['selection'])
        return super().partial_update(request,pk)

    @action(detail=True,methods=['post'])
    @transaction.atomic
    def freeze(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,write=True)
        obj=Suite.objects.select_for_update().get(pk=obj.pk)
        versions=selected_versions(obj.project,obj.selection,include_catalog=True)
        number=(obj.revisions.order_by('-number').values_list('number',flat=True).first() or 0)+1
        frozen=SuiteRevision.objects.create(suite=obj,number=number,author=request.user,
            selection=copy.deepcopy(obj.selection),versions=[str(v.id) for v in versions])
        audit(request.user,obj.project,'suite.freeze',frozen.id)
        return Response(serializer(SuiteRevision)(frozen).data,status=201)

    @action(detail=True,methods=['get'],url_path='revisions')
    def revision_list(self,request,pk=None):
        return Response(serializer(SuiteRevision)(self.get_object().revisions.order_by('-number'),many=True).data)

    def preview_response(self,project,selection):
        selection=self.validate_selection(project,selection)
        versions=selected_versions(project,selection,include_catalog=True,include_pending=self.request.query_params.get('include_pending')=='1')
        ready={v.case_id:str(v.id) for v in selected_versions(project,selection)}
        versions.sort(key=lambda v:(v.title.casefold(),v.case.key))
        try:
            offset=max(0,int(self.request.query_params.get('offset',0)))
            limit=max(1,min(100,int(self.request.query_params.get('limit',50))))
        except (ValueError,TypeError):raise ValidationError(msg('server.b72094be8b48'))
        return Response({'count':len(versions),'ready_count':len(ready),'blocked_count':sum(v.case_id not in ready for v in versions),'offset':offset,'limit':limit,'results':[
            {'id':str(v.id),'case':str(v.case_id),'key':v.case.key,'title':v.title,'number':v.number,
             'type':v.payload.get('type','api'),'priority':v.payload.get('priority','normal'),'state':v.state,'ready_version':ready.get(v.case_id)}
            for v in versions[offset:offset+limit]]})

    @action(detail=True,methods=['get'])
    def preview(self,request,pk=None):
        suite=self.get_object()
        return self.preview_response(suite.project,suite.selection)

    @action(detail=False,methods=['post'],url_path='preview')
    def preview_selection(self,request):
        return self.preview_response(self.project(),request.data.get('selection',{}))

class Releases(SimpleProjectView):
    queryset=Release.objects.all();serializer_class=serializer(Release);allowed=['name','description']
class Environments(SimpleProjectView):
    queryset=Environment.objects.all();serializer_class=serializer(Environment);allowed=['name','properties']
class Plans(SimpleProjectView):
    queryset=TestPlan.objects.all();serializer_class=serializer(TestPlan);allowed=['name','configuration']
    def create(self,request):
        p=self.project();obj=TestPlan.objects.create(project=p,owner=request.user,name=request.data.get('name',msg('server.610d4c2115f6')),configuration=request.data.get('configuration',{}))
        audit(request.user,p,'plan.create',obj.id);return Response(self.serializer_class(obj).data,status=201)
    @action(detail=True,methods=['post'])
    def execute(self,request,pk=None):
        plan=self.get_object();run=start_manual_run(plan.project,request.user,request.data,plan=plan)
        return Response(RunSerializer(run).data,status=201)
class Filters(SimpleProjectView):
    queryset=SavedFilter.objects.all();serializer_class=serializer(SavedFilter);allowed=['name','selection']
    def create(self,request):
        p=self.project();obj=SavedFilter.objects.create(project=p,owner=request.user,name=request.data.get('name',msg('server.f26866dadf87')),selection=request.data.get('selection',{}))
        return Response(self.serializer_class(obj).data,status=201)
class Shared(ProjectView):
    queryset=SharedSteps.objects.all();serializer_class=serializer(SharedSteps)
    def create(self,request):
        p=self.project();steps=request.data.get('steps',[]);validate_payload({'steps':steps})
        with transaction.atomic():
            Project.objects.select_for_update().get(pk=p.pk)
            name=request.data.get('name','');number=SharedSteps.objects.filter(project=p,name=name).count()+1
            obj=SharedSteps.objects.create(project=p,name=name,version=number,steps=steps,author=request.user)
        audit(request.user,p,'shared.create',obj.id);return Response(self.serializer_class(obj).data,status=201)

class Runs(ProjectView):
    @action(detail=True, methods=['post'], url_path='html-report')
    def html_report(self, request, pk=None):
        run = self.get_object()
        job = enqueue_export(run.project, request.user, 'html', {'run': str(run.pk)})
        return HttpResponse(status=303, headers={'Location': f'/api/v1/exports/{job.pk}/report/'})

    @action(detail=True,methods=['get','post'])
    def reset(self,request,pk=None):
        from .run_reset import preview, reset
        run=self.get_object()
        if request.method=='GET':return Response(preview(run,request.user))
        return Response(RunSerializer(reset(run.id,request.user,request.data)).data)

    @action(detail=True,methods=['post'])
    def environment(self,request,pk=None):
        from .campaigns import change_environment
        self.get_object()
        run=change_environment(pk,request.user,request.data)
        return Response({**RunSerializer(run).data,'new_attempts':run.new_attempts})
    queryset=Run.objects.prefetch_related('importjob_set');serializer_class=RunSerializer
    def create(self,request):return Response(self.serializer_class(start_manual_run(self.project(),request.user,request.data)).data,status=201)
    @action(detail=True,methods=['get'])
    def completion(self,request,pk=None):
        return Response(completion_summary(self.get_object()))
    @action(detail=True,methods=['post'])
    @transaction.atomic
    def transition(self,request,pk=None):
        run=self.get_object();access(request.user,run.project,write=True)
        run=Run.objects.select_for_update().get(pk=run.id)
        if run.kind!='manual':raise Conflict(msg('server.38fc72a7b9e9'))
        state=request.data.get('state')
        allowed={'running':['paused','completed'],'paused':['running','completed']}
        if state not in allowed.get(run.state,[]):raise Conflict(msg('server.e1d026dc8744'))
        if state=='completed':
            summary=completion_summary(run)
            if summary['incomplete'] and not request.data.get('reason','').strip():raise ValidationError(msg('server.0ca34d3f1dd6'))
            run.completed_at=timezone.now()
        run.state=state;run.reason=request.data.get('reason','');run.save();audit(request.user,run.project,'run.'+state,run.id,{'reason':run.reason})
        return Response(self.serializer_class(run).data)

class Executions(ReadOnlyModelViewSet):
    @action(detail=True,methods=['get'],url_path='qa-draft')
    def qa_draft(self,request,pk=None):
        ex=self.get_object()
        kind=request.query_params.get('kind','comment')
        if kind not in ('comment','defect'):raise ValidationError(msg('server.bac7556fed29'))
        from .result_drafts import result_draft
        return Response({'kind':kind,'text':result_draft(ex,kind),'published':False})

    serializer_class=ExecutionSerializer
    def get_queryset(self):
        q=Execution.objects.select_related('run__project')
        if not self.request.user.is_superuser:q=q.filter(run__project__members__user=self.request.user)
        for k in ['run','case','assignee']:
            if self.request.query_params.get(k):q=q.filter(**{k+'_id':self.request.query_params[k]})
        if self.action == 'list':
            from .execution_navigation import filtered
            q = filtered(q, self.request.query_params)
        return q.order_by('created_at', 'id')
    @action(detail=False,methods=['get'])
    def summary(self,request):
        from .execution_navigation import summary
        run_id=request.query_params.get('run')
        if not run_id:raise ValidationError(msg('server.4f0eebd62fb8'))
        run=get_object_or_404(Run,pk=run_id)
        access(request.user,run.project)
        return Response(summary(self.get_queryset().filter(run=run)))

    @action(detail=True,methods=['get'],url_path='next-unchecked')
    def next_unchecked(self,request,pk=None):
        from .execution_navigation import next_unchecked
        current=self.get_object()
        following=next_unchecked(self.get_queryset(),current)
        return Response({'execution':self.serializer_class(following).data if following else None})

    @action(detail=True,methods=['patch'])
    def step(self,request,pk=None):
        self.get_object();return Response(self.serializer_class(save_step(pk,request.user,request.data)).data)
    @action(detail=True,methods=['post'])
    @transaction.atomic
    def retry(self,request,pk=None):
        ex=self.get_object();access(request.user,ex.run.project,write=True)
        if ex.run.kind!='manual':raise Conflict(msg('server.9536bf1d009a'))
        run=Run.objects.select_for_update().get(pk=ex.run_id)
        if run.state!='running':raise Conflict(msg('server.f429866efd95'))
        n=run.executions.filter(case_id=ex.case_id).aggregate(n=__import__('django.db.models',fromlist=['Max']).Max('attempt'))['n']+1
        new=Execution.objects.create(run=run,case=ex.case,version=ex.version,snapshot=copy.deepcopy(ex.snapshot),assignee=ex.assignee,attempt=n)
        audit(request.user,run.project,'execution.retry',new.id,{'source':str(ex.id)})
        return Response(self.serializer_class(new).data,status=201)
    @action(detail=True,methods=['post'])
    def assign(self,request,pk=None):
        ex=self.get_object();access(request.user,ex.run.project,owner=True)
        member=get_object_or_404(Membership,project=ex.run.project,user_id=request.data.get('user'),role__in=['owner','editor'])
        ex.assignee=member.user;ex.save();audit(request.user,ex.run.project,'execution.assign',ex.id,{'user':member.user_id})
        notify(ex.run.project,msg('server.5b74af98e097')+ex.snapshot.get('key',''),f'assign:{ex.id}:{member.user_id}',[member.user_id])
        return Response(self.serializer_class(ex).data)

class Attachments(ProjectView):
    queryset=Attachment.objects.all();serializer_class=AttachmentSerializer
    def get_queryset(self):
        q=super().get_queryset()
        for k in ['version','execution']:
            if self.request.query_params.get(k):q=q.filter(**{k+'_id':self.request.query_params[k]})
        return q
    def create(self,request):
        p=self.project();version=None;execution=None
        if request.data.get('version'):
            version=get_object_or_404(CaseVersion,pk=request.data['version'],case__project=p)
            if version.state!='draft':raise Conflict(msg('server.511e984830c0'))
        if request.data.get('execution'):
            execution=get_object_or_404(Execution,pk=request.data['execution'],run__project=p,run__kind='manual',run__state='running')
            if execution.assignee_id!=request.user.id and access(request.user,p)!='owner':raise PermissionDenied()
        if bool(version)==bool(execution):raise ValidationError(msg('server.316ae06adf71'))
        file=request.FILES.get('file')
        if not file or file.size>100*1024*1024:raise ValidationError(msg('server.aa3c8e540c09'))
        sid=request.data.get('step_id','')
        if sid and sid not in {s['id'] for s in (version.payload if version else execution.snapshot).get('steps',[])}:raise ValidationError(msg('server.5a12b09d5c33'))
        digest=hashlib.sha256()
        for chunk in file.chunks():digest.update(chunk)
        file.seek(0);name=file.name[:240];file.name=str(uuid.uuid4())
        obj=Attachment.objects.create(project=p,version=version,execution=execution,step_id=sid,file=file,name=name,sha256=digest.hexdigest(),size=file.size,author=request.user)
        audit(request.user,p,'attachment.create',obj.id)
        return Response(self.serializer_class(obj).data,status=201)
    @action(detail=True,methods=['get'])
    def download(self,request,pk=None):
        obj=self.get_object();return FileResponse(obj.file.open('rb'),as_attachment=True,filename=obj.name,content_type='application/octet-stream')

class Audits(ProjectView):
    queryset=Audit.objects.all();serializer_class=serializer(Audit)
    def get_queryset(self):
        q=super().get_queryset()
        if self.request.query_params.get('target'):q=q.filter(target=self.request.query_params['target'])
        return q

class Notifications(ReadOnlyModelViewSet):
    serializer_class=serializer(Notification)
    def get_queryset(self):return Notification.objects.filter(user=self.request.user,project__members__user=self.request.user).order_by('-created_at')
    @action(detail=True,methods=['post'])
    def read(self,request,pk=None):
        obj=self.get_object();obj.read=True;obj.save();return Response({'ok':True})

class Credentials(ReadOnlyModelViewSet):
    serializer_class=CredentialSerializer
    def get_queryset(self):return Credential.objects.filter(owner=self.request.user).order_by('-created_at')
    def create(self,request):
        from .gitlab import validate_url, encrypt
        url=validate_url(request.data.get('base_url',''))
        token=request.data.get('token','')
        if not token:raise ValidationError(msg('server.85b10bd799b2'))
        obj=Credential.objects.create(owner=request.user,name=request.data.get('name','GitLab'),base_url=url,ciphertext=encrypt(token))
        audit(request.user,None,'credential.create',obj.id)
        return Response(self.serializer_class(obj).data,status=201)
    def partial_update(self,request,pk=None):
        from .gitlab import encrypt
        obj=self.get_object()
        if not request.data.get('token'):raise ValidationError(msg('server.48f138c598a8'))
        obj.ciphertext=encrypt(request.data['token']);obj.state='unchecked';obj.save();audit(request.user,None,'credential.rotate',obj.id)
        ImportJob.objects.filter(connection__credential=obj,state='error').update(state='queued',attempts=0)
        return Response(self.serializer_class(obj).data)
    def destroy(self,request,pk=None):
        obj=self.get_object();obj.ciphertext='';obj.state='revoked';obj.save();Connection.objects.filter(credential=obj).update(enabled=False)
        audit(request.user,None,'credential.revoke',obj.id);return Response(status=204)
    @action(detail=True,methods=['post'])
    def check(self,request,pk=None):
        from .gitlab import GitLab
        obj=self.get_object()
        try:GitLab(obj).json('/user');obj.state='valid'
        except Exception:obj.state='invalid'
        obj.checked_at=timezone.now();obj.save()
        return Response(self.serializer_class(obj).data)

class Connections(ProjectView):
    queryset=Connection.objects.all();serializer_class=serializer(Connection,['id','project','credential','remote_project','consent_by','enabled','cursor','created_at','job_names','branches'])
    def create(self,request):
        from .gitlab import GitLab
        p=self.project();access(request.user,p,owner=True)
        cred=get_object_or_404(Credential,pk=request.data.get('credential'),owner=request.user)
        remote=int(request.data.get('remote_project',0))
        try:GitLab(cred).json(f'/projects/{remote}');GitLab(cred).json(f'/projects/{remote}/packages?per_page=1')
        except Exception:raise ValidationError(msg('server.b3c70a22392d'))
        secret=secrets.token_urlsafe(32)
        obj=Connection.objects.create(project=p,credential=cred,remote_project=remote,consent_by=request.user,webhook_hash=hashlib.sha256(secret.encode()).hexdigest())
        audit(request.user,p,'connection.consent',obj.id)
        return Response({**self.serializer_class(obj).data,'webhook_secret':secret},status=201)
    def partial_update(self,request,pk=None):
        obj=self.get_object();access(request.user,obj.project,owner=True)
        if request.data.get('credential'):
            from .gitlab import GitLab
            cred=get_object_or_404(Credential,pk=request.data['credential'],owner=request.user)
            try:GitLab(cred).json(f'/projects/{obj.remote_project}');GitLab(cred).json(f'/projects/{obj.remote_project}/packages?per_page=1')
            except Exception:raise ValidationError(msg('server.b1f1355e7b87'))
            obj.credential=cred;obj.consent_by=request.user
            audit(request.user,obj.project,'connection.reassign',obj.id)
        if obj.credential.owner_id!=request.user.id:raise PermissionDenied(msg('server.05ffe83b2e68'))
        for field in ['job_names','branches']:
            if field in request.data:
                value=request.data[field]
                if not isinstance(value,list) or len(value)>100 or any(not isinstance(x,str) or not x.strip() or len(x)>255 for x in value):raise ValidationError(msg('server.f27e9e6d1f14'))
                setattr(obj,field,value)
        obj.enabled=bool(request.data.get('enabled',obj.enabled));obj.save();return Response(self.serializer_class(obj).data)

class Imports(ProjectView):
    queryset=ImportJob.objects.all();serializer_class=ImportSerializer
    @action(detail=True,methods=['get'])
    def download(self,request,pk=None):
        obj=self.get_object()
        file=obj.full_archive if request.query_params.get('full')=='1' else obj.source
        if not file:raise ValidationError(msg('server.91d2d506b54c'))
        return FileResponse(file.open('rb'),as_attachment=True,filename=f'tms-evidence-{obj.id}.zip',content_type='application/octet-stream')
    def create(self,request):
        from .tasks import process_import,enqueue
        p=self.project();upload=request.FILES.get('file')
        if upload:
            if upload.size>2*1024**3:raise ValidationError(msg('server.343ff6f09d15'))
            upload.name=str(uuid.uuid4())+'.zip';job=ImportJob.objects.create(project=p,author=request.user,source=upload)
        else:
            conn=get_object_or_404(Connection,pk=request.data.get('connection'),project=p,enabled=True)
            job,_=ImportJob.objects.get_or_create(connection=conn,remote_job=request.data.get('job_id'),defaults={'project':p,'author':request.user})
        transaction.on_commit(lambda:enqueue(process_import,str(job.id)))
        return Response(self.serializer_class(job).data,status=202)
    @action(detail=True,methods=['post'])
    def retry(self,request,pk=None):
        from .tasks import process_import,enqueue
        obj=self.get_object();access(request.user,obj.project,write=True)
        with transaction.atomic():
            obj=ImportJob.objects.select_for_update().get(pk=obj.id)
            if obj.state=='running':raise Conflict(msg('server.2c84e2b02be4'))
            obj.state='queued';obj.attempts=0;obj.save()
            transaction.on_commit(lambda:enqueue(process_import,str(obj.id)))
        return Response({'ok':True})

class Bindings(ProjectView):
    queryset=AutomationBinding.objects.all();serializer_class=serializer(AutomationBinding)
    def create(self,request):
        p=self.project();version=get_object_or_404(CaseVersion,id=request.data.get('version'),case__project=p,state='approved')
        ids=request.data.get('step_ids',[])
        if not set(ids)<={s['id'] for s in version.payload.get('steps',[])}:raise ValidationError(msg('server.405e6ea45a75'))
        obj,_=AutomationBinding.objects.update_or_create(project=p,automation_id=request.data['automation_id'],defaults={'version':version,'step_ids':ids})
        audit(request.user,p,'binding.set',obj.id);return Response(self.serializer_class(obj).data,status=201)
    @action(detail=False,methods=['get'])
    def export(self,request):
        p=self.project()
        from .automation import snapshot
        return Response({'schema':1,'project':p.key,'source':snapshot(p),'bindings':[{'automation_id':b.automation_id,'case_id':str(b.version.case_id),'case_key':b.version.case.key,'version_id':str(b.version_id),'step_ids':b.step_ids} for b in self.get_queryset().filter(project=p).select_related('version__case')]}, headers={'Content-Disposition':'attachment; filename="atlas-bindings.json"'})

class Webhook(APIView):
    permission_classes=[AllowAny]
    authentication_classes=[]
    def post(self,request,pk):
        conn=get_object_or_404(Connection,pk=pk,enabled=True)
        supplied=hashlib.sha256(request.headers.get('X-Gitlab-Token','').encode()).hexdigest()
        if not secrets.compare_digest(conn.webhook_hash,supplied):raise PermissionDenied()
        # Payload is a hint only. Worker fetches authoritative GitLab state.
        from .tasks import reconcile_connection
        key=request.headers.get('X-Gitlab-Event-UUID') or hashlib.sha256(request.body).hexdigest()
        if len(key)>128:raise ValidationError(msg('server.008468d351b2'))
        event,_=WebhookEvent.objects.get_or_create(connection=conn,event_key=key)
        if event.processed_at is None:
            try:reconcile_connection.delay(str(conn.id))
            except Exception:pass  # Persisted event and periodic polling survive broker outage.
        return Response({'accepted':True},status=202)

class Analytics(APIView):
    def get(self,request):
        p=get_object_or_404(Project,pk=request.query_params.get('project'));access(request.user,p)
        filters = {k: request.query_params[k] for k in ('component','type','priority','external_id','search') if request.query_params.get(k)}
        suite_id = request.query_params.get('suite')
        suite = get_object_or_404(Suite, project=p, pk=suite_id) if suite_id else None
        selection = suite.selection if suite else filters
        def members(pending):
            rows = selected_versions(p, selection, include_pending=pending)
            if suite and filters:
                matching = {v.id for v in selected_versions(p, filters, include_pending=pending)}
                rows = [v for v in rows if v.id in matching]
            return rows
        approved = {v.case_id: v for v in members(False)}
        visible = {v.case_id: v for v in members(True)}
        # Count coverage against the executable version even if a newer draft exists.
        versions = {**visible, **approved}.values()
        case_ids = list(approved)
        composition = {state: 0 for state in ('approved', 'draft', 'review', 'catalog')}
        executions = Execution.objects.filter(run__project=p)
        if filters:
            executions = executions.filter(case_id__in=set(visible) | set(approved))
        for key,field in [('release','run__release_id'),('suite','run__suite_id'),('kind','run__kind'),('environment','run__environment__id'),('product_version','run__metadata__product_version'),('assignee','assignee_id'),('since','created_at__gte'),('until','created_at__lte')]:
            if request.query_params.get(key):executions=executions.filter(**{field:request.query_params[key]})
        counts=dict(executions.values('status').annotate(n=Count('id')).values_list('status','n'))
        coverage={'manual':0,'partial':0,'automated':0,'stale':0}
        bindings=AutomationBinding.objects.filter(project=p,version__case_id__in=case_ids).select_related('version')
        by_case={}
        for b in bindings:by_case.setdefault(b.version.case_id,[]).append(b)
        matrix=[]
        for v in versions:
            bs=by_case.get(v.case_id,[]);current=[b for b in bs if b.version_id==v.id]
            covered=set(s for b in current for s in b.step_ids);required={s['id'] for s in v.payload.get('steps',[]) if s.get('required',True)}
            key='manual' if not bs else 'stale' if not current else 'automated' if required and required<=covered else 'partial'
            composition[v.state] += 1
            if v.state == 'approved':
                coverage[key] += 1
            else:
                key = 'catalog' if v.state == 'catalog' else 'pending'
            matrix.append({'case_id':str(v.case_id),'key':v.case.key,'title':v.title,'version_id':str(v.id),'version':v.number,'state':v.state,'coverage':key,'covered_steps':sorted(covered),'required_steps':sorted(required),'automation_ids':[b.automation_id for b in bs]})
        if request.query_params.get('matrix')=='1':
            offset=max(0,int(request.query_params.get('offset',0)));page=matrix[offset:offset+50]
            history=executions.filter(case_id__in=[r['case_id'] for r in page]).annotate(rank=Window(expression=RowNumber(),partition_by=[F('case_id'),F('run__kind')],order_by=[F('created_at').desc()])).filter(rank=1)
            latest={(str(e.case_id),e.run.kind):{'id':str(e.id),'run_id':str(e.run_id),'status':e.status,'version_id':str(e.version_id),'at':e.created_at} for e in history.select_related('run')}
            for row in page:row['manual']=latest.get((row['case_id'],'manual'));row['auto']=latest.get((row['case_id'],'auto'))
            return Response({'count':len(matrix),'results':page})
        first=executions.filter(attempt=1)
        latest=executions.annotate(rank=Window(expression=RowNumber(),partition_by=[F('run_id'),F('case_id'),F('automation_id'),F('snapshot__parameters'),F('raw__nodeid')],order_by=[F('attempt').desc(),F('created_at').desc()])).filter(rank=1)
        latest_counts={}
        for status in latest.values_list('status',flat=True):latest_counts[status]=latest_counts.get(status,0)+1
        patterns={}
        for aid,status in executions.filter(run__kind='auto').values_list('automation_id','status').distinct():patterns.setdefault(aid,set()).add(status)
        tested=executions.filter(case_id__in=case_ids,status__in=['PASSED','FAILED']).values('case_id').distinct().count()
        return Response({'cases':len(approved),'library_total':len(versions),'composition':composition,'suite_runs':Run.objects.filter(project=p,suite=suite).count() if suite else None,'coverage':coverage,'results':counts,'latest_results':latest_counts,'planned_cases':executions.values('case_id').distinct().count(),'tested_cases':tested,'unverified_cases':len(approved)-tested,'attempts':executions.count(),'first_attempts':first.count(),'first_passed':first.filter(status='PASSED').count(),'mean_duration':executions.aggregate(mean=Avg('duration'))['mean'],'flaky_candidates':[a for a,s in patterns.items() if 'PASSED' in s and ('FAILED' in s or 'ERROR' in s)],'delivery_errors':ImportJob.objects.filter(project=p,state='error').count(),'unmatched_results':Execution.objects.filter(run__project=p,case__isnull=True).count(),'definitions':{'results':msg('server.fa2b521a0475'),'latest_results':msg('server.2a027276e6a1'),'coverage':msg('server.3d4caaf6cbf9'),'tested_cases':msg('server.d86943df04b9'),'flaky_candidates':msg('server.ec081e602b09'),'delivery_errors':msg('server.12d7a97c8fa3'),'unmatched_results':msg('server.a076764c094b')}})

class Export(APIView):
    def get(self,request):
        p=get_object_or_404(Project,pk=request.query_params.get('project'));access(request.user,p)
        kind=request.query_params.get('format','json')
        if request.query_params.get('run'):
            run=get_object_or_404(Run,pk=request.query_params['run'],project=p)
            rows=[{'key':e.snapshot.get('key',''),'title':e.snapshot.get('title',''),'status':e.status,'attempt':e.attempt,'version':str(e.version_id),'id':str(e.id)} for e in run.executions.all()]
        else:
            rows=[{'case_id':str(v.case_id),'key':v.case.key,'version_id':str(v.id),'number':v.number,'title':v.title,'payload':v.payload} for v in selected_versions(p,{})]
        if kind=='json':return Response({'schema':1,'project':p.key,'items':rows})
        if kind=='csv':
            out=io.StringIO();writer=csv.DictWriter(out,fieldnames=list(rows[0]) if rows else ['id']);writer.writeheader()
            for row in rows:
                safe={k:("'"+str(v) if str(v).startswith(('=','+','-','@')) else str(v)) for k,v in row.items()};writer.writerow(safe)
            response=HttpResponse('\ufeff'+out.getvalue(),content_type='text/csv; charset=utf-8');response['Content-Disposition']='attachment; filename="tms-export.csv"';return response
        if kind=='html':
            content=msg('server.0b8bf4d038ed')
            for row in rows:content+='<tr>'+''.join('<td>'+html.escape(str(v))+'</td>' for v in row.values())+'</tr>'
            response=HttpResponse(content+'</table></html>');response['Content-Disposition']='attachment; filename="tms-report.html"';return response
        raise ValidationError(msg('server.72a572a55d74'))

class Health(APIView):
    permission_classes=[AllowAny]
    def get(self,request):
        from django.db import connection
        with connection.cursor() as c:c.execute('SELECT 1')
        return Response({'status':'ok'})

class CaseImport(APIView):
    def post(self,request):
        from .migration import import_cases
        p=get_object_or_404(Project,pk=request.data.get('project'))
        return Response(import_cases(p,request.user,request.data.get('items'),request.data.get('dry_run',True)))

def enqueue_export(project, author, fmt, options):
    from .exporting import generate_export
    job = ExportJob.objects.create(project=project, author=author, format=fmt, options=options)
    transaction.on_commit(lambda: generate_export.delay(str(job.id)))
    return job


class Exports(ProjectView):
    @action(detail=True, methods=['get'])
    def report(self, request, pk=None):
        from django.template.loader import render_to_string
        job = self.get_object()
        if job.format != 'html' or not job.options.get('run'):
            raise ValidationError(msg('server.d6d3df0fc792'))
        if job.state == 'completed' and job.file:
            response = FileResponse(job.file.open('rb'), content_type='text/html; charset=utf-8')
        else:
            response = HttpResponse(render_to_string('tms/report_status.html', {'job': job}))
        response['Cache-Control'] = 'private, no-store'
        response['Content-Security-Policy'] = "default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        return response

    queryset=ExportJob.objects.all();serializer_class=serializer(ExportJob,['id','project','author','format','state','error','created_at','options'])
    @action(detail=False,methods=['get'])
    def preview(self,request):
        p=self.project()
        from .run_reports import report_options, estimate
        supplied={'run':request.query_params['run']} if request.query_params.get('run') else {'scope':request.query_params.get('scope','latest')}
        if supplied=={'scope':'latest'} and not Run.objects.filter(project=p).exists():
            return Response({'runs':0,'attempts':0,'steps':0,'large':False,'latest_id':None,'latest_name':''})
        options=report_options(p,supplied)
        return Response(estimate(p,options))
    def create(self,request):
        p=get_object_or_404(Project,pk=request.data.get('project'));access(request.user,p)
        fmt=request.data.get('format','json')
        if fmt not in ['json','csv','html','xlsx']:raise ValidationError(msg('server.72a572a55d74'))
        options=request.data.get('options',{})
        if not isinstance(options,dict):raise ValidationError(msg('server.64a08227320f'))
        if fmt=='xlsx':
            from .run_reports import report_options
            options=report_options(p,options)
        if options.get('run'):get_object_or_404(Run,pk=options['run'],project=p)
        obj=enqueue_export(p,request.user,fmt,options)
        return Response(self.serializer_class(obj).data,status=202)
    @action(detail=True,methods=['get'])
    def download(self,request,pk=None):
        obj=self.get_object()
        if obj.state!='completed':raise Conflict(msg('server.8c53f31a0a4e'))
        return FileResponse(obj.file.open('rb'),as_attachment=True,filename=f'tms-{obj.id}.{obj.format}')

class Operations(APIView):
    def get(self,request):
        if not request.user.is_superuser:raise PermissionDenied()
        import shutil
        from redis import Redis
        try:
            redis=Redis.from_url(settings.CELERY_BROKER_URL,socket_timeout=2)
            queue=redis.llen('celery')
        except Exception:queue=None
        disk=shutil.disk_usage(settings.MEDIA_ROOT)
        return Response({'queue':queue,'imports':dict(ImportJob.objects.values('state').annotate(n=Count('id')).values_list('state','n')),'exports':dict(ExportJob.objects.values('state').annotate(n=Count('id')).values_list('state','n')),'disk_free_bytes':disk.free,'disk_total_bytes':disk.total,'active_connections':Connection.objects.filter(enabled=True).count()})
