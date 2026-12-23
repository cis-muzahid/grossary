import os
from datetime import datetime, timezone
from pathlib import Path

from django.conf import settings
from django.core import checks
from django.db import connections
from django.db.migrations.executor import MigrationExecutor

from .deployment_checks import DEFAULT_SECRET, evaluate_release_settings
from .location_integrity import diagnostic_report

MIGRATION_0007 = 'core.0007_location_one_default'

INTEGRITY_COUNT_KEYS = (
    'default_locations',
    'missing_balances',
    'mismatches',
    'duplicate_balances',
    'negative_values',
)


def entry(code, message):
    return {'code': code, 'message': message}


def database_details(alias='default'):
    config = connections[alias].settings_dict
    engine = config.get('ENGINE', '')
    name = str(config.get('NAME') or '')
    details = {'alias': alias, 'engine': engine, 'name': name, 'connected': False, 'error': None}
    try:
        is_memory = name == ':memory:' or name.startswith('file:')
        if 'sqlite' in engine and name and not is_memory and not Path(name).exists():
            details['error'] = f'SQLite database file does not exist: {name}'
            return details
        connections[alias].ensure_connection()
        details['connected'] = True
    except Exception as exc:  # pragma: no cover - defensive; surfaced in report
        details['error'] = str(exc)
    return details


def migration_details(alias='default'):
    details = {'pending': [], 'applied_count': 0, 'has_0007': False, 'error': None}
    try:
        connection = connections[alias]
        executor = MigrationExecutor(connection)
        plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
        details['pending'] = [f'{migration.app_label}.{migration.name}' for migration, _ in plan]
        details['applied_count'] = len(executor.loader.applied_migrations)
        details['has_0007'] = MIGRATION_0007 not in details['pending']
    except Exception as exc:  # pragma: no cover - defensive; surfaced in report
        details['error'] = str(exc)
    return details


def integrity_details(alias='default'):
    try:
        return diagnostic_report(alias)
    except Exception as exc:  # pragma: no cover - defensive; surfaced in report
        return {
            'ok': False,
            'blocking_errors': [f'Location integrity diagnostics could not run: {exc}'],
            'error': str(exc),
            'default_locations': [],
            'product_comparisons': [],
            'missing_balances': [],
            'mismatches': [],
            'duplicate_balances': [],
            'negative_values': [],
        }


def system_check_issues():
    try:
        return [{'level': issue.level, 'id': issue.id, 'message': issue.msg}
                for issue in checks.run_checks()]
    except Exception as exc:  # pragma: no cover - defensive; surfaced in report
        return [{'level': checks.ERROR, 'id': 'django.checks.failed', 'message': str(exc)}]


def static_root_present():
    try:
        return Path(settings.STATIC_ROOT).is_dir()
    except Exception:  # pragma: no cover - defensive; surfaced as a warning
        return False


def runtime_config_findings():
    """Read the effective Django settings, not only the process environment."""
    blockers = []
    if settings.DEBUG:
        blockers.append(('settings.debug', 'Django settings have DEBUG=True.'))
    if settings.SECRET_KEY == DEFAULT_SECRET:
        blockers.append(('settings.secret', 'Django settings use the default development SECRET_KEY.'))
    if not settings.ALLOWED_HOSTS or '*' in settings.ALLOWED_HOSTS:
        blockers.append(('settings.hosts', 'Django ALLOWED_HOSTS is empty or contains a wildcard.'))
    return blockers, []


def integrity_summary(report):
    return {
        'ok': bool(report.get('ok')),
        'blocking_errors': list(report.get('blocking_errors') or []),
        'error': report.get('error'),
        'counts': {key: len(report.get(key) or []) for key in INTEGRITY_COUNT_KEYS},
        'default_locations': [
            {'id': item.get('id'), 'code': item.get('code'), 'name': item.get('name')}
            for item in (report.get('default_locations') or [])
        ],
    }


def assess_readiness(environment, database, migrations, integrity,
                     django_issues=None, static_present=True,
                     runtime_blockers=None, runtime_warnings=None):
    blockers, warnings, verified, actions = [], [], [], []

    def add_blocker(code, message):
        item = entry(code, message)
        if item not in blockers:
            blockers.append(item)

    def add_warning(code, message):
        item = entry(code, message)
        if item not in warnings:
            warnings.append(item)

    def add_verified(code, message):
        verified.append(entry(code, message))

    def add_action(code, message):
        item = entry(code, message)
        if item not in actions:
            actions.append(item)

    add_action(
        'safety.maintenance',
        'Confirm a maintenance window and stop application writes before any backup, repair, or migration.',
    )

    config_failures, config_warnings = evaluate_release_settings(environment)
    for failure in config_failures:
        add_blocker('config', failure)
    for warning in config_warnings:
        add_warning('config', warning)
    for code, message in runtime_blockers or []:
        add_blocker(code, message)
    for code, message in runtime_warnings or []:
        add_warning(code, message)
    if not config_failures and not runtime_blockers:
        add_verified('config', 'Required release configuration values are present.')

    engine = database.get('engine') or ''
    if 'postgresql' not in engine:
        add_blocker(
            'database.engine',
            'The active database connection is not PostgreSQL; configure DATABASE_ENGINE=postgres for the target.',
        )
    if database.get('error'):
        add_blocker('database.connection', f'Database connection failed: {database["error"]}')
    elif database.get('connected') and 'postgresql' in engine:
        add_verified('database.connection', 'PostgreSQL target database connection succeeded.')

    if migrations.get('error'):
        add_blocker('migrations.state', f'Migration state could not be read: {migrations["error"]}')
    else:
        pending = migrations.get('pending') or []
        if pending:
            add_blocker(
                'migrations.pending',
                f'{len(pending)} migration(s) are not applied: {", ".join(pending)}.',
            )
        elif not migrations.get('has_0007', False):
            add_blocker(
                'migrations.0007',
                f'Migration {MIGRATION_0007} is not recorded as applied.',
            )
        else:
            add_verified(
                'migrations.state',
                f'All {migrations.get("applied_count", 0)} recorded migrations are applied, including 0007_location_one_default.',
            )

    if integrity.get('error'):
        add_blocker(
            'integrity.error',
            f'Location integrity diagnostics could not run: {integrity["error"]}',
        )
    elif integrity.get('ok'):
        add_verified(
            'integrity',
            f'Location integrity passed with {len(integrity.get("default_locations") or [])} default location(s) and no stock mismatches.',
        )
    else:
        for message in integrity.get('blocking_errors') or ['Location integrity diagnostics failed.']:
            add_blocker('integrity', message)

    django_issues = list(django_issues or [])
    for issue in django_issues:
        message = f'{issue.get("id")}: {issue.get("message")}'
        if issue.get('level', 0) >= checks.ERROR:
            add_blocker('django.checks', message)
        elif issue.get('level', 0) >= checks.WARNING:
            add_warning('django.checks', message)
    if not any(issue.get('level', 0) >= checks.ERROR for issue in django_issues):
        add_verified('django.checks', 'Django system checks reported no errors.')

    if static_present:
        add_verified('static.root', f'STATIC_ROOT exists: {settings.STATIC_ROOT}.')
    else:
        add_warning(
            'static.root',
            f'STATIC_ROOT does not exist: {settings.STATIC_ROOT}. Run collectstatic in the deployment step.',
        )
        add_action(
            'static.collect',
            'Run collectstatic --noinput during deployment; this readiness command never creates or collects static files.',
        )

    integrity_blocked = any(item['code'].startswith('integrity') for item in blockers)
    pending = migrations.get('pending') or []
    if config_failures or runtime_blockers or 'postgresql' not in engine:
        add_action(
            'config.target',
            'Configure DJANGO_DEBUG=false, a non-default DJANGO_SECRET_KEY, restricted DJANGO_ALLOWED_HOSTS, and PostgreSQL DATABASE_* values, then rerun this command.',
        )
    if integrity_blocked:
        add_action(
            'integrity.repair',
            'Create a verified SQLite backup, run diagnose_location_integrity --json, then run repair_location_integrity with the operator-selected --location-id and --dry-run before any --write --confirm-repair.',
        )
    if integrity_blocked:
        add_action(
            'migrations.order',
            'Do not apply migration 0007_location_one_default (or any pending migration) until location integrity passes.',
        )
    elif pending:
        add_action(
            'migrations.apply',
            'Apply pending migrations with backend/manage.py migrate after the verified backup and integrity sign-off.',
        )
    if database.get('error') or 'postgresql' not in engine:
        add_action(
            'database.target',
            'Provision or repair the PostgreSQL staging target, apply migrations, and rerun this command before importing data.',
        )
    if blockers:
        add_action(
            'cutover.stop',
            'Do not cut over until every blocker is resolved and this command exits zero.',
        )
    else:
        add_action(
            'staging.rehearsal',
            'Proceed with the staging SQLite-to-PostgreSQL dry run and confirmed import rehearsal; do not modify production yet.',
        )
        add_action(
            'postgres.backup',
            'Take and verify a PostgreSQL backup before any production cutover.',
        )
    add_action(
        'rerun',
        'Rerun verify_cutover_readiness after each repair or migration; this command is read-only.',
    )

    return {
        'status': 'blocked' if blockers else 'pass',
        'summary': {
            'blockers': len(blockers),
            'warnings': len(warnings),
            'verified': len(verified),
            'operator_actions': len(actions),
        },
        'blockers': blockers,
        'warnings': warnings,
        'verified': verified,
        'operator_actions': actions,
    }


def collect_readiness(environment=None, alias='default'):
    environment = dict(os.environ) if environment is None else environment
    database = database_details(alias)
    migrations = migration_details(alias)
    integrity = integrity_details(alias)
    runtime_blockers, runtime_warnings = runtime_config_findings()
    report = assess_readiness(
        environment,
        database,
        migrations,
        integrity,
        system_check_issues(),
        static_root_present(),
        runtime_blockers,
        runtime_warnings,
    )
    report['generated_at'] = datetime.now(timezone.utc).isoformat()
    report['database'] = database
    report['migrations'] = migrations
    report['integrity'] = integrity_summary(integrity)
    return report
