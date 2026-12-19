# The substation load engine's image: the model's runtime, built from this package's uv.lock and nothing else.
#
#   docker build -f packages/substation-load/Dockerfile -t substation-load:<tag> packages/substation-load
#   docker run --rm -v <inputs>:/data/inputs:ro -v <truth>:/data/truth:ro -v <out>:/out substation-load:<tag> \
#       --area TEPCO --truth /data/truth --out /out \
#       [--model-uri models:/substation-load@champion --run-id <id> --model-version <version>]
#
# The build context is this folder; Dockerfile.dockerignore beside this file lets in pyproject.toml, uv.lock and src/ only, so no data and
# no .venv reaches the build. The builder stage installs the locked environment with `uv sync --frozen` (uv checks every file against the
# lock's hashes and resolves nothing), the dependencies first so a code change reuses that layer, then the package itself, not editable.
# The runtime stage copies the environment into a clean Python and runs as a non-root user.
#
# The entry point is a batch command, not a server: it estimates one area and fiscal year from the input files mounted at /data/inputs
# and writes hourly_<AREA>.parquet to the folder given, with the run id and the model version on every row, and beside it
# derived_<AREA>.json, the run's derived quantities, which the orchestrating step records (decision 0082 point 2). The national estimate is about
# 52 million rows, so a caller runs it one area at a time. With --model-uri it loads that MLflow model (MLFLOW_TRACKING_URI from the
# environment), named by its alias and never by a version number (decision 0080 point 1), in this image's own environment: the image
# is the runtime, and MLflow is never asked to rebuild one. Without it, the manuscript's frozen model version packaged with the code is
# used. Either way --truth (the calibration area's ground truth, mounted read-only) is required: the calibration-area load factor is
# recomputed from the inputs on every run and checked against the one the model version stores.
#
# Every base image is pinned by tag and digest, the form Dependabot's docker ecosystem raises (.github/dependabot.yml). Python is the same
# digest as conf/deploy/api.Dockerfile (python:3.12-slim, Debian 13, Python 3.12.16), read through mirror.gcr.io (Docker Hub rate-limits
# anonymous pulls); uv's image is Astral's own, at the version and digest .devcontainer/Dockerfile pins. The builder's virtual environment
# points at /usr/local/bin/python3.12, which the runtime stage has at the same path from the same digest.
FROM ghcr.io/astral-sh/uv:0.12.13@sha256:b485bd65cc2cf1c9a93b3554012c9c3778cf7b1b5fd3d3096ce9e1226c97e1e6 AS uv

FROM mirror.gcr.io/library/python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b AS builder
COPY --from=uv /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    UV_PROJECT_ENVIRONMENT=/opt/venv
WORKDIR /src
COPY pyproject.toml uv.lock ./
RUN uv sync --frozen --no-dev --no-install-project
COPY src ./src
RUN uv sync --frozen --no-dev --no-editable

FROM mirror.gcr.io/library/python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b AS runtime
RUN useradd --system --uid 10001 --no-create-home --shell /usr/sbin/nologin substation-load
COPY --from=builder /opt/venv /opt/venv
# One BLAS thread: the runs are deterministic (the clean-room repository's rule).
ENV PATH=/opt/venv/bin:$PATH \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    OMP_NUM_THREADS=1 \
    OPENBLAS_NUM_THREADS=1 \
    MKL_NUM_THREADS=1
USER 10001
ENTRYPOINT ["substation-load", "score", "--inputs", "/data/inputs"]
