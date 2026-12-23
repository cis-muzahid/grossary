from django.core.management.base import BaseCommand, CommandError


class Command(BaseCommand):
    help = 'Disabled: destructive demo reset is not supported.'

    def handle(self, *args, **options):
        raise CommandError(
            'reset_demo is disabled because it deletes data. '
            'Use seed_demo_data to add missing demo rows; it never deletes or overwrites existing records.'
        )
