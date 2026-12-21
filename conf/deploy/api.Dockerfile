# The API image (Zetrach-Solution/power-grid-dt-history#1649): dt/api, its repository imports and the locked packages it needs, and nothing from the host: no .venv, no host path.
#
#   docker build -f conf/deploy/api.Dockerfile -t pgdt-api:<tag> .        (run from the repository root: it is the build context)
#
# The builder stage derives what the image holds from the repository and from requirements_lock.txt (conf/deploy/api_closure.py), downloads each
# package against the lock's hashes and installs with --require-hashes. If the API needs something the lock does not hold, the build stops and names it.
# The runtime stage copies the result into a clean Python, runs as a non-root user and listens on 0.0.0.0:8000 inside the container network; nothing
# is published here. Every setting comes from the environment (dt/api/main.py lists the names); a missing one stops the start naming the variable.
#
# The base image is pinned by tag and digest: a tag can move, a digest cannot, and the tag lets Dependabot propose a raise, reviewed like any other change.
# Both stages are python:3.12-slim (Debian 13, Python 3.12.16); a raise stays on that tag line. The digest is Docker Hub's; it is read through
# mirror.gcr.io, Google's public read-through mirror of Docker Hub, because anonymous pulls from Docker Hub are rate-limited (429 on 2026-11-26).
# A digest names the same bytes on either registry.
FROM mirror.gcr.io/library/python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS builder
WORKDIR /src
COPY requirements_lock.txt ./
COPY conf/deploy/api_closure.py conf/deploy/api_closure.py
COPY pyproject.toml ./
COPY dt ./dt
COPY packages/scenario-engine/src packages/scenario-engine/src
COPY governance/policies/disclosure.yaml governance/policies/disclosure.yaml
COPY docs/key_numbers.json docs/key_numbers.json
COPY conf/deploy/host_tasks.yaml conf/deploy/host_tasks.yaml
COPY conf/deploy/systemd conf/deploy/systemd
COPY orchestration/dags orchestration/dags
RUN python conf/deploy/api_closure.py --out /out \
 && python -m pip install --no-index --find-links /out/wheels --require-hashes --no-deps --disable-pip-version-check --target /out/site -r /out/requirements.txt
# The closure must be able to verify a token: sign and verify one RS256 token with what was just installed. PyJWT does this only when cryptography is present and says nothing
# at import time when it is not, so without this line a build with the library missing would succeed and the API would refuse every valid token.
RUN PYTHONPATH=/out/site python -c "import jwt; from cryptography.hazmat.primitives.asymmetric import rsa; k = rsa.generate_private_key(public_exponent=65537, key_size=2048); t = jwt.encode({'sub': 'x'}, k, algorithm='RS256'); assert jwt.decode(t, k.public_key(), algorithms=['RS256'])['sub'] == 'x'"
# The scenario spec's modification types are found through the entry-point group pddt.scenarios, which the root pyproject.toml alone declares: build the
# repository's wheel with the locked setuptools (hashes, no index) and keep only its .dist-info, so importlib.metadata finds the group. pddt_scenarios.spec
# raises at import when it finds no modification type, so importing it here proves the group resolves.
RUN python -m pip install --require-hashes --no-deps --disable-pip-version-check -r /out/build-requirements.txt \
 && python -m pip wheel --no-deps --no-build-isolation --no-index --disable-pip-version-check --wheel-dir /tmp/wheel . \
 && python -m zipfile -e /tmp/wheel/pgdt-*.whl /tmp/unpacked \
 && cp -r /tmp/unpacked/pgdt-*.dist-info /out/site/ \
 && python -I -c "import sys; sys.path[:0] = ['/out/app', '/out/site']; import pddt_scenarios.spec"

FROM mirror.gcr.io/library/python:3.12-slim@sha256:d348349087e79cfc52b4a3eda389c62ff9cee8f71f01cafb9e0f4e3e7eb70c14 AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin pgdt
COPY --from=builder /out/site /opt/site
COPY --from=builder /out/app /app
ENV PYTHONPATH=/app:/opt/site \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1
WORKDIR /app
# The series export keeps a record of every delivery under /audit (PGDT_AUDIT_PATH), and the stack mounts a fresh named volume there. A named volume takes the owner and mode
# of the image's folder the first time it is mounted, so the folder has to exist, owned by the user the server runs as, before USER: without it the volume comes up root-owned,
# the audit location is not writable, and the member export answers 503 while the stack looks healthy.
RUN mkdir /audit && chown 10001:10001 /audit && chmod 750 /audit
# The dataset downloads (GET /v1/export/dataset) build each dataset's whole-year files once per sealed run under /exports (PGDT_EXPORT_DIR), a named volume the stack mounts
# there; like /audit, the folder is made for the server's user before USER. The catalogue reads the published dataset definitions the bundle build cut from a `dbt parse` of
# the tag (conf/deploy/build_bundle.py, dataset_definitions): without the file the image does not build.
RUN mkdir /exports && chown 10001:10001 /exports && chmod 750 /exports
COPY dbt/target/datasets.json /app/dbt/datasets.json
ENV PGDT_DBT_MANIFEST=/app/dbt/datasets.json
USER 10001
EXPOSE 8000
HEALTHCHECK --interval=10s --timeout=5s --start-period=20s --retries=6 \
  CMD ["python", "-c", "import urllib.request; urllib.request.urlopen('http://127.0.0.1:8000/healthz', timeout=4).read()"]
CMD ["python", "-m", "uvicorn", "dt.api.main:app", "--host", "0.0.0.0", "--port", "8000"]
