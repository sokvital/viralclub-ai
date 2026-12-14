#!/bin/sh
set -eu

# Каждое развёртывание сначала приводит схему БД к актуальной версии.
python -m alembic upgrade head
exec python -m app.run_railway
