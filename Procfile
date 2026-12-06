web: python manage.py migrate --noinput && gunicorn foodbridge.wsgi:application --workers 2 --threads 4 --timeout 120 --access-logfile - --error-logfile -
