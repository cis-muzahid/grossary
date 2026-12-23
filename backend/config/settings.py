import os
from pathlib import Path

from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR.parent / '.env')
load_dotenv(os.getenv('DEMO_SEED_ENV_FILE', BASE_DIR.parent / '.demo-seed.env'))


def env_bool(name, default=False):
    value = os.getenv(name)
    if value is None:
        return default
    return value.strip().lower() in {'1', 'true', 'yes', 'on'}


def env_list(name, default=''):
    return [item.strip() for item in os.getenv(name, default).split(',') if item.strip()]


DEBUG = env_bool('DJANGO_DEBUG', True)
PRODUCTION = not DEBUG
SECRET_KEY = os.getenv('DJANGO_SECRET_KEY', '')
if PRODUCTION and (not SECRET_KEY or SECRET_KEY == 'dev-only-change-this-secret-key-32chars'):
    raise ImproperlyConfigured('DJANGO_SECRET_KEY must be set to a non-default value when DJANGO_DEBUG=false.')
SECRET_KEY = SECRET_KEY or 'dev-only-change-this-secret-key-32chars'

ALLOWED_HOSTS = env_list('DJANGO_ALLOWED_HOSTS', 'localhost,127.0.0.1' if DEBUG else '')
if PRODUCTION and not ALLOWED_HOSTS:
    raise ImproperlyConfigured('DJANGO_ALLOWED_HOSTS must contain at least one host when DJANGO_DEBUG=false.')

INSTALLED_APPS = ['django.contrib.admin', 'django.contrib.auth', 'django.contrib.contenttypes', 'django.contrib.sessions', 'django.contrib.messages', 'django.contrib.staticfiles', 'corsheaders', 'rest_framework', 'rest_framework_simplejwt', 'apps.core', 'apps.catalog', 'apps.inventory', 'apps.sales', 'apps.customers', 'apps.reports', 'apps.demo']
MIDDLEWARE = ['corsheaders.middleware.CorsMiddleware', 'django.middleware.security.SecurityMiddleware', 'django.contrib.sessions.middleware.SessionMiddleware', 'django.middleware.common.CommonMiddleware', 'django.middleware.csrf.CsrfViewMiddleware', 'django.contrib.auth.middleware.AuthenticationMiddleware', 'django.contrib.messages.middleware.MessageMiddleware', 'django.middleware.clickjacking.XFrameOptionsMiddleware']
ROOT_URLCONF = 'config.urls'
WSGI_APPLICATION = 'config.wsgi.application'
TEMPLATES = [{'BACKEND': 'django.template.backends.django.DjangoTemplates', 'DIRS': [], 'APP_DIRS': True, 'OPTIONS': {'context_processors': ['django.template.context_processors.request', 'django.contrib.auth.context_processors.auth', 'django.contrib.messages.context_processors.messages']}}]

def build_database_config(engine, base_dir, values=None):
    values = os.environ if values is None else values
    engine = engine.strip().lower()
    if engine == 'sqlite':
        database_name = values.get('DATABASE_NAME', 'db.sqlite3')
        name = Path(database_name) if Path(database_name).is_absolute() else base_dir / database_name
        return {'default': {'ENGINE': 'django.db.backends.sqlite3', 'NAME': name}}
    if engine in {'postgres', 'postgresql'}:
        database_name = values.get('DATABASE_NAME', 'grocerypilot')
        database = {'ENGINE': 'django.db.backends.postgresql', 'NAME': database_name, 'USER': values.get('DATABASE_USER', 'grocerypilot'), 'PASSWORD': values.get('DATABASE_PASSWORD', ''), 'HOST': values.get('DATABASE_HOST', 'localhost'), 'PORT': values.get('DATABASE_PORT', '5432'), 'CONN_MAX_AGE': int(values.get('DATABASE_CONN_MAX_AGE', '60')), 'OPTIONS': {}}
        sslmode = values.get('DATABASE_SSLMODE')
        if sslmode:
            database['OPTIONS']['sslmode'] = sslmode
        return {'default': database}
    raise ImproperlyConfigured(f'Unsupported DATABASE_ENGINE={engine!r}; use sqlite or postgres.')


DATABASE_ENGINE = os.getenv('DATABASE_ENGINE', 'sqlite').strip().lower()
SUPPORTED_DATABASE_ENGINES = {'sqlite', 'postgres', 'postgresql'}
if DATABASE_ENGINE not in SUPPORTED_DATABASE_ENGINES:
    raise ImproperlyConfigured(
        f'Unsupported DATABASE_ENGINE={DATABASE_ENGINE!r}; '
        'use sqlite, postgres, or postgresql.'
    )
if PRODUCTION and DATABASE_ENGINE == 'sqlite':
    raise ImproperlyConfigured('DATABASE_ENGINE=postgres is required when DJANGO_DEBUG=false; SQLite remains for local development only.')
DATABASES = build_database_config(DATABASE_ENGINE, BASE_DIR, os.environ)

AUTH_PASSWORD_VALIDATORS = []
LANGUAGE_CODE = 'en-us'
TIME_ZONE = 'Asia/Kolkata'
USE_I18N = True
USE_TZ = True
STATIC_URL = '/static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'

CORS_ALLOWED_ORIGINS = env_list('CORS_ALLOWED_ORIGINS')
CORS_ALLOW_ALL_ORIGINS = False
CSRF_TRUSTED_ORIGINS = env_list('DJANGO_CSRF_TRUSTED_ORIGINS')
if DEBUG and env_bool('CORS_ALLOW_ALL_ORIGINS', False):
    CORS_ALLOW_ALL_ORIGINS = True

SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https') if env_bool('DJANGO_TRUST_PROXY', PRODUCTION) else None
SECURE_SSL_REDIRECT = env_bool('DJANGO_SECURE_SSL_REDIRECT', False)
SESSION_COOKIE_SECURE = env_bool('DJANGO_SECURE_COOKIES', PRODUCTION)
CSRF_COOKIE_SECURE = env_bool('DJANGO_SECURE_COOKIES', PRODUCTION)
SECURE_HSTS_SECONDS = int(os.getenv('DJANGO_HSTS_SECONDS', '0'))
SECURE_HSTS_INCLUDE_SUBDOMAINS = env_bool('DJANGO_HSTS_INCLUDE_SUBDOMAINS', False)
SECURE_HSTS_PRELOAD = env_bool('DJANGO_HSTS_PRELOAD', False)

REST_FRAMEWORK = {'DEFAULT_AUTHENTICATION_CLASSES': ('rest_framework_simplejwt.authentication.JWTAuthentication',), 'DEFAULT_PERMISSION_CLASSES': ('rest_framework.permissions.IsAuthenticated',), 'DEFAULT_PAGINATION_CLASS': 'rest_framework.pagination.PageNumberPagination', 'PAGE_SIZE': 25}
