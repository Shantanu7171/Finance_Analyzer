FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    DJANGO_SETTINGS_MODULE=finance_ai.settings.production \
    PORT=8000

WORKDIR /app

# Create a non-root user for runtime security
RUN groupadd --system app && useradd --system --gid app app

COPY requirements.txt .
RUN pip install --upgrade pip && pip install -r requirements.txt

COPY . .

# Collect static assets without requiring a real DB or SECRET_KEY at build time
RUN DJANGO_SETTINGS_MODULE=finance_ai.settings.local python manage.py collectstatic --noinput \
    && chown -R app:app /app

USER app

EXPOSE 8000

CMD ["sh", "-c", "gunicorn finance_ai.wsgi:application --bind 0.0.0.0:${PORT:-8000} --workers 2 --threads 4 --timeout 120"]
