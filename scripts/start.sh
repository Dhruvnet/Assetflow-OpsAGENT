#!/bin/sh
set -e
python manage.py migrate --noinput
gunicorn config.wsgi:application --bind 0.0.0.0:${PORT:-8000} &
exec python -m ops_agent.slack_bot.app