import os
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent.parent
TESTING = os.getenv('TMS_TESTING') == '1'
SECRET_KEY = os.environ.get('DJANGO_SECRET_KEY', 'test-only-secret' if TESTING else '')
if not SECRET_KEY:
    raise RuntimeError('DJANGO_SECRET_KEY is required')
DEBUG = False
ALLOWED_HOSTS = os.getenv('ALLOWED_HOSTS', 'localhost,127.0.0.1,backend,testserver').split(',')
INSTALLED_APPS = ['django.contrib.auth','django.contrib.contenttypes','django.contrib.sessions','django.contrib.messages','django.contrib.staticfiles','django.contrib.admin','rest_framework','tms']
MIDDLEWARE = ['django.middleware.security.SecurityMiddleware','django.contrib.sessions.middleware.SessionMiddleware','django.middleware.common.CommonMiddleware','django.middleware.csrf.CsrfViewMiddleware','django.contrib.auth.middleware.AuthenticationMiddleware','django.contrib.messages.middleware.MessageMiddleware','django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
MIDDLEWARE.insert(0,'tms.middleware.PrivateAPI')
MIDDLEWARE.insert(0,'tms.observability.RequestLog')
TEMPLATES = [{'BACKEND':'django.template.backends.django.DjangoTemplates','DIRS':[],'APP_DIRS':True,'OPTIONS':{'context_processors':['django.template.context_processors.request','django.contrib.auth.context_processors.auth','django.contrib.messages.context_processors.messages']}}]
WSGI_APPLICATION = 'config.wsgi.application'
DATABASES = {'default': {'ENGINE':'django.db.backends.postgresql','NAME':os.getenv('POSTGRES_DB','tms'),'USER':os.getenv('POSTGRES_USER','tms'),'PASSWORD':os.getenv('POSTGRES_PASSWORD',''),'HOST':os.getenv('POSTGRES_HOST','db'),'PORT':'5432','CONN_MAX_AGE':60}}
if TESTING and not os.getenv('POSTGRES_HOST'):
    DATABASES = {'default': {'ENGINE':'django.db.backends.sqlite3','NAME':BASE_DIR/'test.sqlite3'}}
AUTH_PASSWORD_VALIDATORS = [{'NAME':'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},{'NAME':'django.contrib.auth.password_validation.MinimumLengthValidator','OPTIONS':{'min_length':12}},{'NAME':'django.contrib.auth.password_validation.CommonPasswordValidator'},{'NAME':'django.contrib.auth.password_validation.NumericPasswordValidator'}]
LANGUAGE_CODE = 'ru-ru'
TIME_ZONE = 'UTC'
USE_TZ = True
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR/'staticfiles'
MEDIA_ROOT = Path(os.getenv('MEDIA_ROOT','/data/media'))
MEDIA_URL = '/private-media/'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
REST_FRAMEWORK = {'DEFAULT_AUTHENTICATION_CLASSES':['rest_framework.authentication.SessionAuthentication'],'DEFAULT_PERMISSION_CLASSES':['rest_framework.permissions.IsAuthenticated'],'DEFAULT_PAGINATION_CLASS':'rest_framework.pagination.LimitOffsetPagination','PAGE_SIZE':50,'DEFAULT_SCHEMA_CLASS':'rest_framework.schemas.openapi.AutoSchema'}
SESSION_COOKIE_HTTPONLY = True
SESSION_COOKIE_SECURE = not TESTING and os.getenv('ALLOW_HTTP','0') != '1'
CSRF_COOKIE_SECURE = SESSION_COOKIE_SECURE
SESSION_COOKIE_SAMESITE = 'Lax'
CSRF_COOKIE_SAMESITE = 'Lax'
CSRF_TRUSTED_ORIGINS = os.getenv('CSRF_TRUSTED_ORIGINS','http://localhost:8097').split(',')
SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO','https')
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
DATA_UPLOAD_MAX_MEMORY_SIZE = 4*1024*1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024*1024
FILE_UPLOAD_PERMISSIONS = 0o600
TMS_ENCRYPTION_KEY = os.getenv('TMS_ENCRYPTION_KEY','')
TMS_ALLOWED_GITLAB_HOSTS = os.getenv('TMS_ALLOWED_GITLAB_HOSTS','gitlab.example.com').split(',')
TMS_PUBLIC_URL = os.getenv('TMS_PUBLIC_URL','http://localhost:8097')
EMAIL_BACKEND = 'django.core.mail.backends.locmem.EmailBackend' if TESTING else 'django.core.mail.backends.smtp.EmailBackend'
EMAIL_HOST = os.getenv('SMTP_HOST','localhost')
EMAIL_PORT = int(os.getenv('SMTP_PORT','587'))
EMAIL_HOST_USER = os.getenv('SMTP_USER','')
EMAIL_HOST_PASSWORD = os.getenv('SMTP_PASSWORD','')
EMAIL_USE_TLS = os.getenv('SMTP_TLS','1') == '1'
DEFAULT_FROM_EMAIL = os.getenv('SMTP_FROM','tms@localhost')
TMS_EMAIL_ENABLED = os.getenv('SMTP_ENABLED','0')=='1'
CELERY_BROKER_URL = os.getenv('REDIS_URL','redis://redis:6379/0')
CACHES = {'default': {'BACKEND': 'django.core.cache.backends.redis.RedisCache',
                      'LOCATION': CELERY_BROKER_URL.rsplit('/', 1)[0] + '/1'}}
if TESTING:
    CACHES['default']['LOCATION'] = os.getenv('TMS_TEST_CACHE_URL', 'redis://redis:6379/2')
REST_FRAMEWORK.update(DEFAULT_PAGINATION_CLASS='tms.pagination.Pagination',EXCEPTION_HANDLER='tms.errors.handler',NUM_PROXIES=1)
CELERY_TASK_ACKS_LATE = True
CELERY_WORKER_PREFETCH_MULTIPLIER = 1
CELERY_TASK_ALWAYS_EAGER = TESTING
TMS_RECONCILE_ENABLED = os.getenv('TMS_RECONCILE_ENABLED','1') == '1'
CELERY_WORKER_HIJACK_ROOT_LOGGER = False
CELERY_BEAT_SCHEDULE = {'reconcile':{'task':'tms.tasks.reconcile','schedule':300.0}} if TMS_RECONCILE_ENABLED else {}
from tms.observability import logging_config
LOGGING = logging_config()
