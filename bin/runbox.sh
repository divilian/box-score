#!/usr/bin/env bash
direnv exec . python -m gunicorn \
  --bind 127.0.0.1:5000 \
  --access-logfile - \
  'app:create_app()'
