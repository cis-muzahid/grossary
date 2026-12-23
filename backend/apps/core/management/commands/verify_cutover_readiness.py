import json

from django.core.management.base import BaseCommand, CommandError

from apps.core.cutover_readiness import collect_readiness


class Command(BaseCommand):
    help = (
        'Read-only cutover readiness: release configuration, Django checks, migration state, '
        'location/inventory integrity, and static root. Never writes databases, files, or environment.'
    )

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', dest='as_json', help='Print machine-readable JSON.')

    def handle(self, *args, **options):
        report = collect_readiness()
        if options['as_json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True, default=str))
        else:
            self._write_text(report)
        if report['blockers']:
            raise CommandError(
                f'Cutover readiness failed with {len(report["blockers"])} blocking issue(s); resolve them before cutover.'
            )

    def _write_text(self, report):
        status = 'BLOCKED' if report['blockers'] else 'READY'
        style = self.style.ERROR if report['blockers'] else self.style.SUCCESS
        summary = report['summary']
        self.stdout.write(style(
            f'Cutover readiness: {status} '
            f'({summary["blockers"]} blockers, {summary["warnings"]} warnings, {summary["verified"]} verified)'
        ))
        database = report['database']
        self.stdout.write(
            f'Database: {database["alias"]} ({database["engine"]}, {database["name"] or "no name"})'
        )
        self.stdout.write('')
        self._write_section('BLOCKERS', report['blockers'], self.style.ERROR)
        self._write_section('WARNINGS', report['warnings'], self.style.WARNING)
        self._write_section('VERIFIED', report['verified'], self.style.SUCCESS)
        self._write_section('OPERATOR ACTIONS', report['operator_actions'], None)

    def _write_section(self, title, items, style):
        self.stdout.write(title)
        if not items:
            self.stdout.write('  (none)')
        for item in items:
            message = f'  - [{item["code"]}] {item["message"]}'
            self.stdout.write(style(message) if style else message)
        self.stdout.write('')
