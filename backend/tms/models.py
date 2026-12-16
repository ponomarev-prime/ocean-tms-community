from tms.presentation import msg
import uuid
from django.conf import settings
from django.db import models

class Entity(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        abstract = True

class Project(Entity):
    name = models.CharField(max_length=180)
    key = models.SlugField(unique=True, max_length=24)
    next_case = models.PositiveIntegerField(default=1)
    description = models.TextField(blank=True)
    resources = models.JSONField(default=list)
    run_policy = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)

class AutomationSource(Entity):
    project = models.ForeignKey(Project, on_delete=models.CASCADE, related_name='automation_sources')
    name = models.CharField(max_length=180, default=msg('server.b9131e7a3fa4'))
    parent = models.ForeignKey('Component', null=True, blank=True, on_delete=models.PROTECT, related_name='+')
    credential = models.ForeignKey('Credential', null=True, blank=True, on_delete=models.PROTECT)
    consent_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.PROTECT, related_name='+')
    import_docstrings = models.BooleanField(default=True)
    component_map = models.JSONField(default=dict)
    component_manifest = models.CharField(max_length=255, default='components.json')
    repository_url = models.URLField(max_length=500)
    branch = models.CharField(max_length=255)
    directory = models.CharField(max_length=255, default='Atlas')
    revision = models.PositiveIntegerField(default=1)
    verification = models.JSONField(default=dict)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    updated_at = models.DateTimeField(auto_now=True)

class ProjectTemplate(Entity):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    kind = models.CharField(max_length=30, default='case')
    modules = models.JSONField(default=list)
    revision = models.PositiveIntegerField(default=1)
    updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['project','kind'], name='unique_project_template')]

class Membership(models.Model):
    project = models.ForeignKey(Project,on_delete=models.CASCADE,related_name='members')
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    role = models.CharField(max_length=12,choices=[('owner','Owner'),('editor','Editor'),('viewer','Viewer')])
    class Meta:
        constraints = [models.UniqueConstraint(fields=['project','user'],name='unique_member')]

class Component(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    parent = models.ForeignKey('self',null=True,blank=True,on_delete=models.PROTECT)
    name = models.CharField(max_length=180)
    archived = models.BooleanField(default=False)
    source = models.ForeignKey(AutomationSource, null=True, blank=True, on_delete=models.PROTECT)
    source_path = models.CharField(max_length=512, blank=True)
    source_name = models.CharField(max_length=180, blank=True)
    source_node_id = models.CharField(max_length=128, blank=True, editable=False)
    local_override = models.BooleanField(default=False)
    redirect_to = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='redirected_components')
    class Meta:
        constraints = [models.UniqueConstraint(fields=['source','source_path'], name='unique_source_folder'),
            models.UniqueConstraint(fields=('source', 'source_node_id'), condition=~models.Q(source_node_id=''),
                                    name='unique_source_node_id')]

class Case(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    key = models.CharField(max_length=48,unique=True)
    archived = models.BooleanField(default=False)
    components = models.ManyToManyField(Component,blank=True)

class CaseVersion(Entity):
    case = models.ForeignKey(Case,on_delete=models.CASCADE,related_name='versions')
    number = models.PositiveIntegerField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,related_name='+')
    reviewer = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True,related_name='+')
    state = models.CharField(max_length=12,default='draft')
    title = models.CharField(max_length=300)
    payload = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    approved_at = models.DateTimeField(null=True)
    contributors = models.JSONField(default=list)
    template_snapshot = models.JSONField(default=dict)
    components = models.ManyToManyField(Component,blank=True,related_name='case_versions')
    class Meta:
        constraints = [models.UniqueConstraint(fields=['case','number'],name='unique_case_version')]
        indexes = [models.Index(fields=['case','state','number'])]

class CaseComment(Entity):
    version = models.ForeignKey(CaseVersion, on_delete=models.CASCADE, related_name='comments')
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    text = models.TextField()
    class Meta:
        ordering = ['-created_at', '-id']

class SharedSteps(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    version = models.PositiveIntegerField(default=1)
    steps = models.JSONField(default=list)
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)

class Suite(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    selection = models.JSONField(default=dict)
    description = models.TextField(blank=True)
    source = models.OneToOneField(AutomationSource, null=True, blank=True, on_delete=models.PROTECT)
    revision = models.PositiveIntegerField(default=1)

class CatalogSnapshot(Entity):
    source = models.ForeignKey(AutomationSource, on_delete=models.PROTECT)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    source_revision = models.PositiveIntegerField()
    state = models.CharField(max_length=16, default='queued')
    branch = models.CharField(max_length=255)
    commit = models.CharField(max_length=64, blank=True)
    commit_metadata = models.JSONField(default=dict)
    profile = models.CharField(max_length=180, default='static')
    complete = models.BooleanField(default=False)
    items = models.JSONField(default=list)
    changes = models.JSONField(default=list)
    diagnostics = models.JSONField(default=list)
    applied_ids = models.JSONField(default=list)
    structure_map = models.JSONField(default=dict)
    structure_diff = models.JSONField(default=list)
    structure_before = models.CharField(max_length=64, blank=True)
    applied_mode = models.CharField(max_length=16, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

class AutomationTest(Entity):
    source = models.ForeignKey(AutomationSource, on_delete=models.PROTECT)
    automation_id = models.CharField(max_length=512)
    case = models.ForeignKey(Case, on_delete=models.PROTECT)
    linked_version = models.ForeignKey(CaseVersion, null=True, blank=True, on_delete=models.PROTECT)
    data = models.JSONField(default=dict)
    commit = models.CharField(max_length=64)
    profile = models.CharField(max_length=180, default='static')
    missing = models.BooleanField(default=False)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['source','automation_id'], name='unique_source_test')]

class SuiteRevision(Entity):
    suite = models.ForeignKey(Suite, on_delete=models.PROTECT, related_name='revisions')
    number = models.PositiveIntegerField()
    versions = models.JSONField(default=list)
    selection = models.JSONField(default=dict)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['suite','number'], name='unique_suite_revision')]

class DeliveryComponent(Entity):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    repository_url = models.URLField(blank=True)
    services = models.JSONField(default=list)
    code_paths = models.JSONField(default=list)
    description = models.TextField(blank=True)
    parent = models.ForeignKey('self', null=True, blank=True, on_delete=models.PROTECT, related_name='modules')
    folders = models.ManyToManyField(Component, blank=True, related_name='product_components')
    evidence_url = models.URLField(blank=True, max_length=1000)
    revision = models.PositiveIntegerField(default=1)

class Campaign(Entity):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    name = models.CharField(max_length=240)
    baseline = models.JSONField(default=dict)
    required_fields = models.JSONField(default=list)
    metadata = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)

class Release(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    description = models.TextField(blank=True)

class Environment(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    properties = models.JSONField(default=dict)

class TestPlan(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    configuration = models.JSONField(default=dict)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)

class SavedFilter(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    selection = models.JSONField(default=dict)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)

class Run(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    name = models.CharField(max_length=240)
    kind = models.CharField(max_length=12,default='manual')
    state = models.CharField(max_length=16,default='running')
    reason = models.TextField(blank=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    suite = models.ForeignKey(Suite,on_delete=models.SET_NULL,null=True)
    release = models.ForeignKey(Release,on_delete=models.SET_NULL,null=True)
    environment = models.JSONField(default=dict)
    external_key = models.CharField(max_length=240,null=True)
    metadata = models.JSONField(default=dict)
    completed_at = models.DateTimeField(null=True)
    campaign = models.ForeignKey(Campaign, null=True, blank=True, on_delete=models.PROTECT)
    environment_revision = models.PositiveIntegerField(default=1)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['project','external_key'],name='unique_external_run')]
        indexes = [models.Index(fields=['project','created_at'])]

class RunStart(Entity):
    project = models.ForeignKey(Project, on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    key = models.CharField(max_length=128)
    fingerprint = models.CharField(max_length=64)
    run = models.OneToOneField(Run, on_delete=models.CASCADE)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['project','author','key'], name='unique_manual_start')]

class Execution(Entity):
    run = models.ForeignKey(Run,on_delete=models.CASCADE,related_name='executions')
    case = models.ForeignKey(Case,on_delete=models.PROTECT,null=True)
    version = models.ForeignKey(CaseVersion,on_delete=models.PROTECT,null=True)
    snapshot = models.JSONField(default=dict)
    assignee = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT,null=True)
    attempt = models.PositiveIntegerField(default=1)
    status = models.CharField(max_length=20,default='NOT_RUN')
    results = models.JSONField(default=dict)
    revision = models.PositiveIntegerField(default=1)
    automation_id = models.CharField(max_length=512,blank=True)
    external_key = models.CharField(max_length=512,null=True)
    raw = models.JSONField(default=dict)
    duration = models.FloatField(default=0)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['run','external_key'],name='unique_external_execution')]
        indexes = [models.Index(fields=['case','created_at']),models.Index(fields=['run','status'])]

class Attachment(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    version = models.ForeignKey(CaseVersion,on_delete=models.PROTECT,null=True)
    execution = models.ForeignKey(Execution,on_delete=models.PROTECT,null=True)
    step_id = models.CharField(max_length=100,blank=True)
    file = models.FileField(upload_to='evidence/%Y/%m/%d')
    name = models.CharField(max_length=240)
    sha256 = models.CharField(max_length=64)
    size = models.BigIntegerField()
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)

class Audit(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE,null=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.SET_NULL,null=True)
    action = models.CharField(max_length=100)
    target = models.CharField(max_length=100)
    detail = models.JSONField(default=dict)

class Notification(Entity):
    user = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    text = models.CharField(max_length=500)
    link = models.CharField(max_length=240,blank=True)
    dedupe = models.CharField(max_length=500,unique=True)
    read = models.BooleanField(default=False)
    emailed_at = models.DateTimeField(null=True)
    email_attempts = models.PositiveIntegerField(default=0)

class Credential(Entity):
    owner = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.CASCADE)
    name = models.CharField(max_length=180)
    base_url = models.URLField()
    ciphertext = models.TextField()
    state = models.CharField(max_length=20,default='unchecked')
    checked_at = models.DateTimeField(null=True)

class Connection(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    credential = models.ForeignKey(Credential,on_delete=models.PROTECT)
    remote_project = models.PositiveIntegerField()
    consent_by = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    enabled = models.BooleanField(default=True)
    webhook_hash = models.CharField(max_length=64)
    cursor = models.DateTimeField(null=True)
    job_names = models.JSONField(default=list)
    branches = models.JSONField(default=list)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['project','remote_project'],name='unique_connection')]

class WebhookEvent(Entity):
    connection = models.ForeignKey(Connection, on_delete=models.CASCADE)
    event_key = models.CharField(max_length=128)
    processed_at = models.DateTimeField(null=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['connection','event_key'], name='unique_webhook_event')]

class ImportJob(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    connection = models.ForeignKey(Connection,on_delete=models.SET_NULL,null=True)
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    remote_job = models.PositiveIntegerField(null=True)
    state = models.CharField(max_length=20,default='queued')
    error = models.TextField(blank=True)
    source = models.FileField(upload_to='imports/%Y/%m/%d',blank=True)
    full_archive = models.FileField(upload_to='full-evidence/%Y/%m/%d',blank=True)
    metadata = models.JSONField(default=dict)
    checksum = models.CharField(max_length=64,blank=True)
    run = models.ForeignKey(Run,on_delete=models.SET_NULL,null=True)
    attempts = models.PositiveIntegerField(default=0)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['connection','remote_job'],name='unique_remote_import')]

class AutomationBinding(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    automation_id = models.CharField(max_length=512)
    version = models.ForeignKey(CaseVersion,on_delete=models.PROTECT)
    step_ids = models.JSONField(default=list)
    class Meta:
        constraints = [models.UniqueConstraint(fields=['project','automation_id'],name='unique_binding')]

class ExportJob(Entity):
    project = models.ForeignKey(Project,on_delete=models.CASCADE)
    author = models.ForeignKey(settings.AUTH_USER_MODEL,on_delete=models.PROTECT)
    format = models.CharField(max_length=8)
    options = models.JSONField(default=dict)
    state = models.CharField(max_length=20,default='queued')
    file = models.FileField(upload_to='exports/%Y/%m/%d',blank=True)
    error = models.TextField(blank=True)
