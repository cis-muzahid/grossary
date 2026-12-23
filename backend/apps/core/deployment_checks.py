DEFAULT_SECRET = 'dev-only-change-this-secret-key-32chars'


def evaluate_release_settings(values):
    values = values or {}
    failures, warnings = [], []
    if str(values.get('DJANGO_DEBUG', '')).lower() in {'1', 'true', 'yes', 'on'}:
        failures.append('DJANGO_DEBUG must be false for release.')
    if not values.get('DJANGO_ALLOWED_HOSTS') or values.get('DJANGO_ALLOWED_HOSTS').strip() == '*':
        failures.append('DJANGO_ALLOWED_HOSTS must be restricted and non-empty.')
    if not values.get('DJANGO_SECRET_KEY') or values.get('DJANGO_SECRET_KEY') == DEFAULT_SECRET:
        failures.append('DJANGO_SECRET_KEY must be set to a non-default secret.')
    if str(values.get('DATABASE_ENGINE', '')).lower() not in {'postgres', 'postgresql'}:
        failures.append('DATABASE_ENGINE must be postgres for release.')
    for name in ('DATABASE_NAME', 'DATABASE_USER', 'DATABASE_PASSWORD', 'DATABASE_HOST', 'DATABASE_PORT'):
        if not values.get(name):
            failures.append(f'{name} is required for PostgreSQL release configuration.')
    if not values.get('DJANGO_CSRF_TRUSTED_ORIGINS'):
        warnings.append('DJANGO_CSRF_TRUSTED_ORIGINS is empty; verify the deployment is same-origin or configure it.')
    if str(values.get('DJANGO_SECURE_SSL_REDIRECT', '')).lower() not in {'1', 'true', 'yes', 'on'}:
        warnings.append('DJANGO_SECURE_SSL_REDIRECT is not enabled; verify TLS redirect is handled by the proxy.')
    return failures, warnings
