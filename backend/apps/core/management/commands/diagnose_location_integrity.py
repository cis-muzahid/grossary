import json

from django.core.management.base import BaseCommand, CommandError

from apps.core.location_integrity import diagnostic_report


class Command(BaseCommand):
    help = 'Diagnose default locations and Product.stock versus InventoryBalance integrity.'

    def add_arguments(self, parser):
        parser.add_argument('--json', action='store_true', dest='as_json', help='Print machine-readable JSON.')

    def handle(self, *args, **options):
        report = diagnostic_report()
        if options['as_json']:
            self.stdout.write(json.dumps(report, indent=2, sort_keys=True))
        else:
            self.stdout.write(f"Default locations: {len(report['default_locations'])}")
            self.stdout.write(f"Effective default: {report['effective_default_location'] or 'none'}")
            self.stdout.write(f"Products checked: {len(report['product_comparisons'])}")
            self.stdout.write(f"Missing balances: {len(report['missing_balances'])}; mismatches: {len(report['mismatches'])}; duplicates: {len(report['duplicate_balances'])}; negative values: {len(report['negative_values'])}")
            for error in report['blocking_errors']:
                self.stdout.write(self.style.ERROR(f'FAIL: {error}'))
            if report['ok']:
                self.stdout.write(self.style.SUCCESS('PASS: location and Product.stock integrity is valid.'))
        if not report['ok']:
            raise CommandError('Location integrity diagnostics failed; review the report before migration or repair.')
