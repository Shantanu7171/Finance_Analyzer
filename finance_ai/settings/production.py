from .base import *
import environ
import os
import dj_database_url

env = environ.Env()
environ.Env.read_env(env_file=BASE_DIR / '.env')

DEBUG = env.bool('DEBUG', default=False)

# Production allowed hosts (allows .onrender.com by default)
ALLOWED_HOSTS = env.list('ALLOWED_HOSTS', default=['*', '.onrender.com', 'localhost', '127.0.0.1'])

# Database configuration using dj-database-url
db_config = dj_database_url.config(
    default=os.environ.get('DATABASE_URL'),
    conn_max_age=600,
    conn_health_checks=True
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

# CSRF and CORS trusted origins for Render
CSRF_TRUSTED_ORIGINS = env.list('CSRF_TRUSTED_ORIGINS', default=['https://*.onrender.com'])
CORS_ALLOWED_ORIGINS = env.list('CORS_ALLOWED_ORIGINS', default=[])
