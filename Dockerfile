FROM python:3.12-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1 \
    TZ=Africa/Nouakchott

WORKDIR /app

# Dépendances d'abord (cache Docker : réinstallées seulement si requirements.txt change)
COPY requirements.txt .
RUN pip install --upgrade pip \
 && pip install -r requirements.txt

# Code de l'application
COPY . .

EXPOSE 7070

# 1) migrations  2) fichiers statiques  3) Gunicorn (exec => reçoit les signaux d'arrêt de Docker)
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py collectstatic --noinput && exec gunicorn BackEnd.wsgi:application --bind 0.0.0.0:7070 --workers ${GUNICORN_WORKERS:-5} --timeout 120 --access-logfile - --error-logfile -"]
