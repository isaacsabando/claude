#!/bin/sh
# Uso: entrypoint.sh api | worker | dashboard | migrate | <comando funding-radar>
set -e
case "$1" in
  migrate)
    exec alembic upgrade head ;;
  api)
    alembic upgrade head
    funding-radar seed-sources
    exec uvicorn funding_radar.api.main:app --host 0.0.0.0 --port 8000 ;;
  worker)
    # Proceso planificador autónomo: rastreos, recálculo, alertas y resumen semanal.
    exec funding-radar scheduler ;;
  dashboard)
    exec streamlit run dashboard/app.py --server.port 8501 --server.address 0.0.0.0 --server.headless true ;;
  *)
    exec funding-radar "$@" ;;
esac
