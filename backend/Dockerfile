FROM python@sha256:ce40764625a4ff50df3548277632e7f96c4e77fe75fa848aae9885476e7df5a4 AS base
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PATH=/opt/venv/bin:/opt/uv/bin:$PATH VIRTUAL_ENV=/opt/venv UV_OFFLINE=true UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/tmp/uv-cache
RUN groupadd --gid 1000 atlas && useradd --uid 1000 --gid 1000 --no-create-home --home-dir /app --shell /usr/sbin/nologin atlas && mkdir -p /opt/venv /opt/uv /app /data/media /verified && chown -R 1000:1000 /opt/venv /opt/uv /app /data /verified
USER 1000:1000
WORKDIR /app

FROM base AS dependencies
COPY --chown=1000:1000 backend/requirements.lock /verified/requirements.lock
COPY --chown=1000:1000 tools/uv.lock tools/fetch_reviewed_wheels.py /verified/
COPY --chown=1000:1000 audit/python-packages.json audit/uv-packages.json /verified/
RUN python /verified/fetch_reviewed_wheels.py /verified/wheels /verified/python-packages.json /verified/uv-packages.json
RUN --network=none python -m venv /opt/uv && /opt/uv/bin/python -m pip install --no-index --find-links=/verified/wheels --only-binary=:all: --require-hashes -r /verified/uv.lock && uv venv --python /usr/local/bin/python /opt/venv && uv pip sync --offline --no-index --find-links=/verified/wheels --only-binary=:all: --require-hashes /verified/requirements.lock && uv pip check && rm -rf /verified/wheels
FROM base AS runtime
COPY --from=dependencies --chown=1000:1000 /opt/venv /opt/venv
COPY --from=dependencies --chown=1000:1000 /opt/uv /opt/uv
COPY --chown=1000:1000 backend /app
COPY --chown=1000:1000 frontend/src/i18n/*.json /app/tms/locales/
COPY --chown=1000:1000 packages/tms-pytest /packages/tms-pytest
ENV PYTHONPATH=/packages/tms-pytest
CMD ["gunicorn","config.wsgi:application","--bind","0.0.0.0:8000","--workers","2","--timeout","120","--config","python:config.gunicorn"]
