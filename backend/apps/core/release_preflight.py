import os

from django.conf import settings
from django.db import connections
from django.db.migrations.executor import MigrationExecutor

REQUIRED_DATABASE_VALUES = (
    'DATABASE_NAME',
    'DATABASE_USER',
    'DATABASE_PASSWORD',
    'DATABASE_HOST',
    'DATABASE_PORT',
)


def _is_true(value):
    return str(value or '').strip().lower() in {'1', 'true', 'yes', 'on'}


def _database_engine(environment):
    configured = str(environment.get('DATABASE_ENGINE') or '').strip().lower()
    if configured:
        return configured
    engine = settings.DATABASES['default'].get('ENGINE', '')
    if engine.endswith('postgresql'):
        return 'postgres'
    if engine.endswith('sqlite3'):
        return 'sqlite'
    return engine or 'unknown'


def _safe_locations(locations):
    return [
        {
            'id': location.get('pk', location.get('id')) if isinstance(location, dict) else location.pk,
            'code': location.get('code') if isinstance(location, dict) else location.code,
            'name': location.get('name', '') if isinstance(location, dict) else location.name,
            'active': location.get('active', True) if isinstance(location, dict) else location.active,
        }
        for location in locations
    ]


def assess_preflight(environment, database_engine, database_values, default_locations, pending_migrations):
    """Assess release gates without changing a database, filesystem, or environment."""
    blockers = []
    actions = []

    def blocker(code, message, action):
        blockers.append({'code': code, 'message': message})
        if action not in actions:
            actions.append(action)

    if _is_true(environment.get('DJANGO_DEBUG')):
        blocker(
            'debug.enabled',
            'DJANGO_DEBUG is enabled; production release mode requires DJANGO_DEBUG=false.',
            'Set DJANGO_DEBUG=false and rerun production_release_preflight.',
        )

    if database_engine not in {'postgres', 'postgresql'}:
        blocker(
            'database.engine',
            'The configured production database is not PostgreSQL; SQLite is not permitted for production.',
            'Set DATABASE_ENGINE=postgres and rerun production_release_preflight.',
        )

    missing = [name for name in REQUIRED_DATABASE_VALUES if not str(database_values.get(name) or '').strip()]
    if missing:
        blocker(
            'database.configuration',
            f'Required database configuration is missing: {", ".join(missing)}.',
            'Provide the missing DATABASE_* values through the deployment secret/configuration store; credentials are never printed by this command.',
        )

    safe_defaults = _safe_locations(default_locations)
    if len(safe_defaults) != 1:
        if not safe_defaults:
            detail = 'No location is marked as the default.'
        else:
            labels = ', '.join(f'{item["code"]} (id {item["id"]})' for item in safe_defaults)
            detail = f'Multiple default locations are marked: {labels}.'
        blocker(
            'location.default_count',
            detail,
            'Stop deployment. Obtain data-owner approval, inspect the conflict with diagnose_location_integrity, and use the documented repair workflow only after a verified backup and explicit approval.',
        )

    if pending_migrations:
        blocker(
            'migrations.pending',
            f'Pending migrations detected: {", ".join(pending_migrations)}.',
            'Stop deployment, review the migration plan, take a verified backup, and apply migrations only during the approved maintenance window.',
        )

    if not blockers:
        actions.append('Release gates passed; obtain the release-owner and data-owner approvals before staging or production deployment.')

    return {
        'status': 'blocked' if blockers else 'pass',
        'blockers': blockers,
        'operator_actions': actions,
        'default_locations': safe_defaults,
        'pending_migrations': list(pending_migrations),
        'database_engine': database_engine,
        'database_configuration_checked': list(REQUIRED_DATABASE_VALUES),
    }


def collect_preflight(environment=None, alias='default'):
    environment = dict(os.environ) if environment is None else dict(environment)
    # A missing variable must not accidentally look production-safe; use Django's
    # effective setting for the local/default configuration.
    if 'DJANGO_DEBUG' not in environment:
        environment['DJANGO_DEBUG'] = 'true' if settings.DEBUG else 'false'
    database = connections[alias]
    database_engine = _database_engine(environment)
    database_values = {name: environment.get(name, '') for name in REQUIRED_DATABASE_VALUES}
    default_locations = []
    pending_migrations = []
    collection_errors = []

    try:
        database.ensure_connection()
        from .models import Location
        default_locations = list(Location.objects.using(alias).filter(is_default=True).order_by('id'))
        executor = MigrationExecutor(database)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        pending_migrations = [f'{migration.app_label}.{migration.name}' for migration, _ in plan]
    except Exception:  # Do not echo connection details or configuration values.
        collection_errors.append('Database preflight checks could not complete; verify connectivity and configuration.')

    report = assess_preflight(
        environment,
        database_engine,
        database_values,
        default_locations,
        pending_migrations,
    )
    if collection_errors:
        report['blockers'].extend({'code': 'database.unavailable', 'message': error} for error in collection_errors)
        report['status'] = 'blocked'
        report['operator_actions'].append('Verify the disposable/staging database target and rerun the preflight; this command does not repair or migrate data.')
    return report
