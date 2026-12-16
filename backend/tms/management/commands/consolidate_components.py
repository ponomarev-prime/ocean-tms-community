import json
from pathlib import Path
from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand, CommandError
from tms.component_consolidation import consolidate_components


class Command(BaseCommand):
    help = 'Preview explicit library node consolidation. Apply only with the reviewed fingerprint.'

    def add_arguments(self, parser):
        parser.add_argument('--project', required=True)
        parser.add_argument('--map', required=True)
        parser.add_argument('--user', required=True)
        parser.add_argument('--fingerprint')
        parser.add_argument('--apply', action='store_true')

    def handle(self, *args, **options):
        data = json.loads(Path(options['map']).read_text(encoding='utf-8'))
        if data.get('schema') != 1 or data.get('project') != options['project']:
            raise CommandError('Неверный формат или проект плана объединения')
        user = get_user_model().objects.get(username=options['user'])
        report = consolidate_components(options['project'], data.get('pairs'), user,
            apply=options['apply'], expected_fingerprint=options.get('fingerprint'))
        self.stdout.write(json.dumps(report, ensure_ascii=False, indent=2))
