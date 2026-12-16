"""Synthetic users only, guarded against all non-test databases."""
import os
from django.core.management import BaseCommand, CommandError, call_command
from django.contrib.auth import get_user_model
from django.conf import settings


class Command(BaseCommand):
    def handle(self, *args, **kwargs):
        if not settings.TESTING or os.getenv('POSTGRES_DB') != 'atlas_test' or os.getenv('POSTGRES_HOST') != 'db':
            raise CommandError('Only the isolated ocean-community-tests database is allowed')
        call_command('migrate', verbosity=0)
        for role in ('admin', 'owner', 'reviewer', 'viewer', 'outsider'):
            user, _ = get_user_model().objects.get_or_create(username='e2e-' + role)
            user.is_active = True
            user.is_superuser = role == 'admin'
            user.is_staff = role == 'admin'
            user.set_password('Synthetic-E2E-Only-Password-274!')
            user.save()
        self.stdout.write('Prepared synthetic E2E users in isolated atlas_test')
