import hashlib
import json
import shutil
import sqlite3
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from copy import deepcopy

from django.apps import apps
from django.conf import settings
from django.core import serializers
from django.core.management.base import CommandError
from django.db import connections, transaction
from django.db.migrations.executor import MigrationExecutor
from django.db.models import Sum

SOURCE_ALIAS = 'migration_source'
EXCLUDED_APPS = {'admin', 'contenttypes', 'sessions'}


def application_models():
    return [model for model in apps.get_models(include_auto_created=False)
            if model._meta.app_label not in EXCLUDED_APPS and model._meta.model_name != 'permission']


def timestamp():
    return datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')


def sqlite_path(value):
    path = Path(value).expanduser().resolve()
    if not path.is_file():
        raise CommandError(f'Source SQLite database does not exist: {path}')
    return path


def add_source_connection(path):
    source_config = deepcopy(connections.databases['default'])
    source_config.update({'ENGINE': 'django.db.backends.sqlite3', 'NAME': str(path), 'USER': '', 'PASSWORD': '', 'HOST': '', 'PORT': '', 'OPTIONS': {}, 'TIME_ZONE': settings.TIME_ZONE, 'CONN_MAX_AGE': 0, 'CONN_HEALTH_CHECKS': False, 'AUTOCOMMIT': True, 'ATOMIC_REQUESTS': False, 'TEST': {}})
    connections.databases[SOURCE_ALIAS] = source_config
    connection = connections[SOURCE_ALIAS]
    connection.ensure_connection()
    return connection


def validate_migrations(alias):
    connection = connections[alias]
    executor = MigrationExecutor(connection)
    plan = executor.migration_plan(executor.loader.graph.leaf_nodes())
    if plan:
        raise CommandError(f'Database alias {alias!r} has pending migrations. Apply Django migrations before continuing.')


def validate_target(alias='default'):
    config = connections.databases[alias]
    if 'postgresql' not in config.get('ENGINE', ''):
        raise CommandError('Target database must use PostgreSQL. Set DATABASE_ENGINE=postgres and DATABASE_* values.')
    connections[alias].ensure_connection()
    validate_migrations(alias)


def refuse_same_database(source, target_alias='default'):
    target = connections.databases[target_alias]
    target_engine = target.get('ENGINE', '')
    target_name = target.get('NAME')
    if 'sqlite' in target_engine and target_name and Path(target_name).expanduser().resolve() == Path(source).resolve():
        raise CommandError('Source and target resolve to the same SQLite database; refusing to continue.')


def safety_mode(write_target, dry_run, confirm_target, replace_target):
    if write_target and dry_run:
        raise CommandError('Choose either --dry-run or --write-target, not both.')
    if replace_target and not write_target:
        raise CommandError('--replace-target requires --write-target.')
    if write_target and not confirm_target:
        raise CommandError('Target writes require --confirm-target or SQLITE_POSTGRES_CONFIRM=I_UNDERSTAND_TARGET_WRITE.')


def backup_sqlite(source, backup_dir):
    backup_dir = Path(backup_dir).expanduser().resolve()
    backup_dir.mkdir(parents=True, exist_ok=True)
    destination = backup_dir / f'{source.stem}-{timestamp()}.sqlite3'
    with sqlite3.connect(source) as source_db, sqlite3.connect(destination) as backup_db:
        source_db.backup(backup_db)
    digest = hashlib.sha256(destination.read_bytes()).hexdigest()
    checksum = destination.with_suffix(destination.suffix + '.sha256')
    checksum.write_text(f'{digest}  {destination.name}\n', encoding='utf-8')
    return destination, checksum, digest


def export_application_data(alias, destination):
    objects = []
    for model in application_models():
        objects.extend(json.loads(serializers.serialize('json', model.objects.using(alias).all(), use_natural_foreign_keys=False)))
    payload = {'format': 'grocerypilot-application-data-v1', 'created_at': datetime.now(timezone.utc).isoformat(), 'objects': objects}
    Path(destination).write_text(json.dumps(payload, indent=2, default=str), encoding='utf-8')
    return len(objects)


def model_counts(alias):
    return {f'{model._meta.app_label}.{model.__name__}': model.objects.using(alias).count() for model in application_models()}


def is_fresh_migrated_target(counts):
    return counts.get('core.Location', 0) == 1 and all(value == 0 for key, value in counts.items() if key != 'core.Location')


def decimal(value):
    return Decimal(value or 0)


def integrity_snapshot(alias):
    locations = {}
    location_model = apps.get_model('core', 'Location')
    balance_model = apps.get_model('core', 'InventoryBalance')
    product_model = apps.get_model('core', 'Product')
    for location in location_model.objects.using(alias).all():
        total = balance_model.objects.using(alias).filter(location_id=location.pk).aggregate(total=Sum('quantity'))['total']
        locations[str(location.pk)] = {'code': location.code, 'quantity': str(decimal(total))}
    default = location_model.objects.using(alias).filter(active=True, is_default=True).first()
    product_stock = product_model.objects.using(alias).aggregate(total=Sum('stock'))['total']
    default_balance = balance_model.objects.using(alias).filter(location_id=default.pk).aggregate(total=Sum('quantity'))['total'] if default else Decimal(0)
    names = {'Product': product_model, 'Location': location_model, 'InventoryBalance': balance_model,
             'Sale': apps.get_model('core', 'Sale'), 'Purchase': apps.get_model('core', 'Purchase'),
             'Order': apps.get_model('core', 'Order'), 'Return': apps.get_model('core', 'Return'),
             'StockTransfer': apps.get_model('core', 'StockTransfer'), 'StockMovement': apps.get_model('core', 'StockMovement')}
    return {'all_model_counts': model_counts(alias),
            'counts': {name: model.objects.using(alias).count() for name, model in names.items()},
            'inventory_by_location': locations, 'product_stock_total': str(decimal(product_stock)),
            'default_location_balance_total': str(decimal(default_balance)),
            'default_location': {'id': default.pk, 'code': default.code} if default else None}


def compare_reports(source_report, target_report):
    mismatches = []
    source_all = source_report.get('all_model_counts', source_report['counts'])
    target_all = target_report.get('all_model_counts', target_report['counts'])
    for key in sorted(set(source_all) | set(target_all)):
        if source_all.get(key) != target_all.get(key):
            mismatches.append(f'{key}: source={source_all.get(key, 0)} target={target_all.get(key, 0)}')
    if source_report['counts'] != target_report['counts']:
        for key in sorted(set(source_report['counts']) | set(target_report['counts'])):
            if source_report['counts'].get(key) != target_report['counts'].get(key):
                mismatches.append(f'{key}: source={source_report["counts"].get(key, 0)} target={target_report["counts"].get(key, 0)}')
    source_locations = {key: (value['code'], decimal(value['quantity'])) for key, value in source_report['inventory_by_location'].items()}
    target_locations = {key: (value['code'], decimal(value['quantity'])) for key, value in target_report['inventory_by_location'].items()}
    if source_locations != target_locations:
        mismatches.append(f'inventory_by_location: source={source_report["inventory_by_location"]} target={target_report["inventory_by_location"]}')
    for key in ('product_stock_total', 'default_location_balance_total', 'default_location'):
        source_value = decimal(source_report[key]) if key != 'default_location' else source_report[key]
        target_value = decimal(target_report[key]) if key != 'default_location' else target_report[key]
        if source_value != target_value:
            mismatches.append(f'{key}: source={source_report[key]} target={target_report[key]}')
    mismatches.extend(internal_integrity_mismatches(source_report, 'source'))
    mismatches.extend(internal_integrity_mismatches(target_report, 'target'))
    return mismatches


def internal_integrity_mismatches(report, label):
    if decimal(report['default_location_balance_total']) != decimal(report['product_stock_total']):
        return [f'{label} Product.stock total does not match the default-location InventoryBalance total']
    return []


def import_application_data(alias, export_file, replace_target=False, fresh_migrated_target=False):
    from django.db.models.deletion import Collector
    from django.core.management.color import no_style

    with transaction.atomic(using=alias):
        if replace_target:
            collector = Collector(using=alias)
            for model in application_models():
                collector.collect(model.objects.using(alias).all())
            collector.delete()
        elif fresh_migrated_target:
            # Migration 0005 creates this compatibility location on an empty database.
            # Remove only that known migration artifact before restoring source primary keys.
            apps.get_model('core', 'Location').objects.using(alias).filter(code='MAIN').delete()
        payload = json.loads(Path(export_file).read_text(encoding='utf-8'))
        if payload.get('format') != 'grocerypilot-application-data-v1':
            raise CommandError('Unsupported migration export format.')
        for obj in serializers.deserialize('json', json.dumps(payload['objects']), using=alias):
            obj.save(using=alias)
        sql = connections[alias].ops.sequence_reset_sql(no_style(), application_models())
        with connections[alias].cursor() as cursor:
            for statement in sql:
                cursor.execute(statement)
