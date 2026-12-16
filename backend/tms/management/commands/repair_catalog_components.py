import json
from pathlib import Path
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from tms.component_mapping import repair_source


class Command(BaseCommand):
    help = 'Preview explicit component remapping; --apply appends catalog versions and preserves history.'

    def add_arguments(self, parser):
        parser.add_argument('--source', required=True)
        parser.add_argument('--map', required=True)
        parser.add_argument('--user', required=True)
        parser.add_argument('--revision', type=int, required=True)
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        from tms.models import AutomationSource
        from tms.domain import access
        user = get_user_model().objects.get(username=options['user'])
        source = AutomationSource.objects.get(pk=options['source'])
        if not user.is_active:
            raise CommandError('Пользователь отключён')
        access(user, source.project, owner=True)
        mapping = json.loads(Path(options['map']).read_text(encoding='utf-8'))
        plan = repair_source(source.id, mapping, user, apply=options['apply'], expected_revision=options['revision'])
        self.stdout.write(json.dumps(plan, ensure_ascii=False, indent=2))
