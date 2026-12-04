#!/usr/bin/env bash
cd "$HOME/secret-base"
exec "$HOME/secret-base/venv/bin/python" app.py >> "$HOME/secret-base/app.log" 2>&1
