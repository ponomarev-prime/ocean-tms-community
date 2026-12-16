import os
from celery import Celery
os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'config.settings')
app = Celery('tms')
app.config_from_object('django.conf:settings', namespace='CELERY')
app.autodiscover_tasks()
from tms.observability import install_celery_logging
install_celery_logging()
