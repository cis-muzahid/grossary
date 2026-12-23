from django.core.management import call_command
from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = (
        'Deprecated compatibility alias for seed_demo_data. '
        'The additive seeder never deletes data and can be run repeatedly.'
    )

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Disabled: destructive demo reset is no longer supported.',
        )

    def handle(self, *args, **options):
        if options.get('reset'):
            raise CommandError(
                'seed_demo --reset is disabled because it deletes data. '
                'Run seed_demo_data instead; it adds missing demo rows and never deletes or overwrites existing records.'
            )
        self.stdout.write(self.style.WARNING(
            'seed_demo is deprecated; running the additive seed_demo_data command instead.'
        ))
        call_command('seed_demo_data', stdout=self.stdout, stderr=self.stderr)
