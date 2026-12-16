from django.contrib import admin
from django.urls import path,include
from rest_framework.routers import DefaultRouter
from rest_framework.schemas import get_schema_view
from tms import api
from tms.presentation import branding, msg
from tms.catalog import Catalog, Dashboard
from tms.catalog_api import Sources, Snapshots, AutomationTests
from tms.campaigns import Campaigns, DeliveryComponents
router=DefaultRouter()
admin.site.site_header=branding()['fullName']
admin.site.site_title=branding()['fullName']
admin.site.index_title=msg('admin.indexTitle')
for prefix,view in [('projects',api.Projects),('components',api.Components),('versions',api.Versions),('suites',api.Suites),('releases',api.Releases),('environments',api.Environments),('shared-steps',api.Shared),('runs',api.Runs),('executions',api.Executions),('attachments',api.Attachments),('audit',api.Audits),('notifications',api.Notifications),('credentials',api.Credentials),('connections',api.Connections),('imports',api.Imports),('bindings',api.Bindings),('plans',api.Plans),('filters',api.Filters),('exports',api.Exports)]:
    router.register(prefix,view,basename=prefix)
for prefix,view in [('sources',Sources),('catalog-snapshots',Snapshots),('automation-tests',AutomationTests),('campaigns',Campaigns),('delivery-components',DeliveryComponents)]:
    router.register(prefix,view,basename=prefix)
urlpatterns=[path('api/v1/operations/',api.Operations.as_view()),path('api/v1/case-import/',api.CaseImport.as_view()),path('admin/',admin.site.urls),path('api/v1/',include(router.urls)),path('api/v1/session/',api.Session.as_view()),path('api/v1/password/',api.Password.as_view()),path('api/v1/password-reset/',api.ResetPassword.as_view()),path('api/v1/users/',api.Users.as_view()),path('api/v1/analytics/',api.Analytics.as_view()),path('api/v1/export/',api.Export.as_view()),path('api/v1/health/',api.Health.as_view()),path('api/v1/hooks/gitlab/<uuid:pk>/',api.Webhook.as_view()),path('api/v1/schema/',get_schema_view(title='TMS API',version='1.0'))]
urlpatterns += [path('api/v1/catalog/',Catalog.as_view()),path('api/v1/dashboard/',Dashboard.as_view())]




from tms.sharing import ShareExport, ShareImport
urlpatterns += [path("api/v1/sharing/export/",ShareExport.as_view()),path("api/v1/sharing/import/",ShareImport.as_view())]

from tms.assistant import Assistant
urlpatterns.append(path('api/v1/projects/<uuid:project_id>/assistant/', Assistant.as_view()))
