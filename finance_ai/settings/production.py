from django.core.exceptions import ImproperlyConfigured
import dj_database_url
import environ
import os

from .base import *

env = environ.Env()
environ.Env.read_env(env_file=BASE_DIR / '.env')

DEBUG = env.bool('DEBUG', default=False)

SECRET_KEY = env('SECRET_KEY', default='').strip()
if not SECRET_KEY:
    raise ImproperlyConfigured('SECRET_KEY environment variable must be set in production.')

# Production allowed hosts (explicit list; wildcards are disallowed)
ALLOWED_HOSTS = [
    host.strip()
    for host in env.list('ALLOWED_HOSTS', default=['.onrender.com', 'localhost', '127.0.0.1'])
    if host.strip()
]
if not ALLOWED_HOSTS or '*' in ALLOWED_HOSTS:
    raise ImproperlyConfigured('ALLOWED_HOSTS must list explicit hosts and cannot contain "*" in production.')

# Database configuration using dj-database-url
db_config = dj_database_url.config(
    default=os.environ.get('DATABASE_URL'),
    conn_max_age=600,
    conn_health_checks=True,
)

if db_config:
    DATABASES = {'default': db_config}
else:
    DATABASES = {'default': env.db('DATABASE_URL')}

SECURE_SSL_REDIRECT = env.bool('SECURE_SSL_REDIRECT', default=False)
SESSION_COOKIE_SECURE = env.bool('SESSION_COOKIE_SECURE', default=True)
CSRF_COOKIE_SECURE = env.bool('CSRF_COOKIE_SECURE', default=True)
SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True

# CSRF trusted origins for Render
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=['https://*.onrender.com'])
