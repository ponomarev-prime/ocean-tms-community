FROM mcr.microsoft.com/playwright/python@sha256:72bd171a9ffc2b4b59532aaa6210e21014d07093120dc25528870c0b840da1f0
ENV PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1 PIP_DISABLE_PIP_VERSION_CHECK=1 PATH=/opt/venv/bin:/opt/uv/bin:$PATH VIRTUAL_ENV=/opt/venv UV_OFFLINE=true UV_PYTHON_DOWNLOADS=never UV_CACHE_DIR=/tmp/uv-cache PLAYWRIGHT_BROWSERS_PATH=/ms-playwright PYTEST_DISABLE_PLUGIN_AUTOLOAD=1
RUN mkdir -p /opt/venv /opt/uv /verified /e2e && chown -R 1000:1000 /opt/venv /opt/uv /verified /e2e
USER 1000:1000
WORKDIR /e2e
COPY --chown=1000:1000 e2e/requirements.lock /verified/requirements.lock
COPY --chown=1000:1000 tools/uv.lock tools/fetch_reviewed_wheels.py /verified/
COPY --chown=1000:1000 audit/browser-packages.json audit/uv-packages.json /verified/
RUN python /verified/fetch_reviewed_wheels.py /verified/wheels /verified/browser-packages.json /verified/uv-packages.json
RUN --network=none python -m venv --without-pip /opt/uv && /usr/bin/python3 -m pip --python /opt/uv install --no-index --find-links=/verified/wheels --only-binary=:all: --require-hashes -r /verified/uv.lock && uv venv --python /usr/bin/python3 /opt/venv && uv pip sync --offline --no-index --find-links=/verified/wheels --only-binary=:all: --require-hashes /verified/requirements.lock && uv pip check && rm -rf /verified/wheels
COPY --chown=1000:1000 e2e /e2e
CMD ["uv","run","--offline","--no-project","python","-m","pytest","-c","/e2e/pytest.ini","/e2e","--junitxml=/results/e2e.xml","--output=/results/browser"]
