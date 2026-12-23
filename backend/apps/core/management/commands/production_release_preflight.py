import json

from django.core.management.base import BaseCommand, CommandError

from apps.core.release_preflight import collect_preflight


class Command(BaseCommand):
    help = 'Read-only production release preflight; never repairs data or applies migrations.'

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', dest='as_json', help='Print machine-readable JSON.')

    def handle(self, *args, **options):
        report = collect_preflight()
        if options['as_json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
        else:
            status = 'BLOCKED' if report['blockers'] else 'PASS'
            style = self.style.ERROR if report['blockers'] else self.style.SUCCESS
            self.stdout.write(style(f'Production release preflight: {status}'))
            self.stdout.write(f'Database engine: {report["database_engine"]}')
            self.stdout.write(f'Default locations found: {len(report["default_locations"])}')
            self.stdout.write(f'Pending migrations: {len(report["pending_migrations"])}')
            self._section('BLOCKERS', report['blockers'], self.style.ERROR)
            self._section('OPERATOR ACTIONS', report['operator_actions'], None)
        if report['blockers']:
            raise CommandError(
                f'Production release preflight blocked by {len(report["blockers"])} issue(s); resolve them and rerun.'
            )

    def _section(self, title, items, style):
        self.stdout.write(title)
        if not items:
            self.stdout.write('  (none)')
        for item in items:
            if isinstance(item, dict):
                message = f'  - [{item["code"]}] {item["message"]}'
            else:
                message = f'  - {item}'
            self.stdout.write(style(message) if style else message)
