# The agent sandbox: the container every writing agent works in on the shared Linux server, and the one the project lead opens in VS Code.
#
#   devcontainer up --workspace-folder .        (or VS Code: "Reopen in Container"; RUNBOOK.md, "Agent sandbox")
#
# devcontainer.json beside this file builds its `sandbox` stage with the repository root as the build context; Dockerfile.dockerignore beside
# it lets in only requirements_lock.txt, the egress allowlist script and the runner pool's entrypoint (the `runner` stage at the end), so no
# data, no .venv and no secret reaches the build.
#
# What it holds: Python 3.12 with the locked environment at /opt/venv (built here from requirements_lock.txt, every file checked against its
# hash, so a container started for one task starts warm), Node.js 24 and uv copied from their official images, Claude Code at a pinned
# version, and the tools the egress allowlist script needs. The project itself is installed editable when the container is created
# (post-create.sh), without its dependencies, as CLAUDE.md does. The image holds no gh and no GitHub credential: a worker hands back a
# commit, and the Lead pushes. A mounted checkout can still bring one in (RUNBOOK.md, "Limits of the egress allowlist").
#
# The user is `dev` (uid 1000), not root. sudo lets `dev` run one command, /usr/local/bin/egress-allowlist.sh, and nothing else: the egress
# allowlist is set by root at each start, and the agent inside cannot widen it. The script and the sudoers file are root's and read-only.
#
# Every base image is pinned by digest: a tag can move, a digest cannot. Each FROM names its tag and its digest (name:tag@sha256), the
# form Dependabot's docker ecosystem reads and raises (#799); raising a pin is a change to this file, reviewed like any other.
# Python is the same digest as conf/deploy/api.Dockerfile (python:3.12-slim, Debian 13, Python 3.12.16), so the sandbox runs the API's
# interpreter; the two are raised together. Node.js is on Debian 13 too. The Docker Hub digests are read through mirror.gcr.io, Google's
# public read-through mirror of Docker Hub, because anonymous pulls from Docker Hub are rate-limited; a digest names the same bytes on
# either registry. uv's image is Astral's own, on ghcr.io, at the version orchestration/wsl/install_linux_env.sh pins.
# node:24.23.0-trixie-slim was also 24-trixie-slim on 2026-12-02.
FROM mirror.gcr.io/library/node:24.23.0-trixie-slim@sha256:83079001d4ca6bf276035aa1c7b819b9542fc87a858a4fdc52ccc014bbf92143 AS node
FROM ghcr.io/astral-sh/uv:0.12.13@sha256:b485bd65cc2cf1c9a93b3554012c9c3778cf7b1b5fd3d3096ce9e1226c97e1e6 AS uv

# python:3.12-slim is Python 3.12.16 on Debian 13.
FROM mirror.gcr.io/library/python:3.12-slim@sha256:191083cdf6c7bda8c76158983163ead5d5cf7b77cf3033e805bb0f5296f51b4b AS sandbox
ARG CLAUDE_CODE_VERSION=2.1.334

RUN apt-get update \
 && apt-get install -y --no-install-recommends git iptables ipset iproute2 dnsutils curl ca-certificates jq sudo tzdata tmux less \
 && rm -rf /var/lib/apt/lists/*

COPY --from=node /usr/local/bin/node /usr/local/bin/node
COPY --from=node /usr/local/lib/node_modules /usr/local/lib/node_modules
RUN ln -s /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -s /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx
COPY --from=uv /uv /uvx /usr/local/bin/

RUN npm install -g --no-fund --no-audit "@anthropic-ai/claude-code@${CLAUDE_CODE_VERSION}" \
 && npm cache clean --force

# The user, its sudo rule and the folders a named volume or the editable install will be mounted over or write to. A named volume takes the
# owner of the image's folder the first time it is mounted, so /home/dev/.claude must exist and be dev's before the volume comes.
RUN useradd --create-home --uid 1000 --shell /bin/bash dev \
 && mkdir -p /home/dev/.claude /workspace /opt/venv \
 && chown dev:dev /home/dev/.claude /workspace /opt/venv
COPY --chown=root:root --chmod=0755 .devcontainer/egress-allowlist.sh /usr/local/bin/egress-allowlist.sh
RUN echo "dev ALL=(root) NOPASSWD: /usr/local/bin/egress-allowlist.sh" > /etc/sudoers.d/dev-egress-allowlist \
 && chmod 0440 /etc/sudoers.d/dev-egress-allowlist \
 && visudo -cf /etc/sudoers.d/dev-egress-allowlist

ENV TZ=Asia/Tokyo \
    DT_SKIP_CONTAINER_TESTS=1 \
    CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1 \
    PYTHONDONTWRITEBYTECODE=1 \
    UV_PYTHON_DOWNLOADS=never \
    UV_LINK_MODE=copy \
    VIRTUAL_ENV=/opt/venv \
    PATH=/opt/venv/bin:$PATH

# The locked environment, as the user who will later add the editable project to it. Under rootless Docker the mounted checkout's files
# belong to the host user, who is root inside, so git would refuse /workspace as another user's repository: it is named safe for dev.
# The lock's sha256 is written beside the environment (/opt/venv/.pgdt-lock-sha256), in the same layer, so it names exactly the lock the
# environment was built from. The runner pool's jobs read it: .github/actions/setup-pgdt uses /opt/venv when the checkout's lock has that
# hash, and builds from the lock otherwise. Docker's build cache keys this layer on the lock's content, so a changed lock rebuilds it.
USER dev
RUN git config --global --add safe.directory /workspace
COPY --chown=dev:dev requirements_lock.txt /tmp/requirements_lock.txt
RUN /usr/local/bin/python3.12 -m venv --without-pip /opt/venv \
 && uv pip install --no-cache -p /opt/venv/bin/python --require-hashes -r /tmp/requirements_lock.txt \
 && sha256sum /tmp/requirements_lock.txt | cut -d' ' -f1 > /opt/venv/.pgdt-lock-sha256 \
 && rm /tmp/requirements_lock.txt

WORKDIR /workspace

# ---- the runner pool's image (RUNBOOK.md, "Runner pool on ESI"): the sandbox with GitHub's Actions runner, one container per job
#
#   docker buildx build --load --target runner -t pgdt-runner -f .devcontainer/Dockerfile .
#
# devcontainer.json builds the `sandbox` stage (its build target), so this stage changes nothing of the agent sandbox. It adds the official
# actions/runner Linux x64 release at a pinned version, its sha256 checked before the archive is unpacked, the libraries the runner's .NET
# needs that the sandbox lacks, and /etc/pgdt/egress-profile, which widens the same egress allowlist by the names GitHub publishes for a
# self-hosted runner (api.github.com/meta, domains.actions_inbound.full_domains). The file is root's and read-only, as the script is, and
# the sandbox stage has none, so `dev` cannot widen the sandbox's list. The runner runs as `dev`; no Docker socket is ever mounted into it.
# RUNNER_SHA256 is the release notes' "BEGIN SHA linux-x64" line of v2.338.2 (published 2026-10-26), the same as the asset's digest that
# GitHub shows on the release; both read on 2026-12-02. Raise the version and the hash together.
# The second apt line is what the locked wheels load and the slim base lacks (ldd over site-packages, 2026-12-03): opencv
# needs libxcb, libGL, glib and the X11 client libraries; importing it fails on a missing one. The third is the psql client, Debian's own:
# the gates workflow's database job (label esi-db) reads the development database through dt/db's DSN route, which runs a local psql for
# the contracts' and the golden reference's queries (dt/db/client.py, psql()), and stops by name when there is none.
FROM sandbox AS runner
ARG RUNNER_VERSION=2.338.2
ARG RUNNER_SHA256=baebf204307bac6193480852732f0aba2ae97b6c5597c244f4d5558390147c40
USER root
RUN apt-get update \
 && apt-get install -y --no-install-recommends libicu76 libkrb5-3 libgssapi-krb5-2 liblttng-ust1t64 zlib1g \
    libxcb1 libgl1 libglib2.0-0t64 libsm6 libice6 libx11-6 libxext6 \
    postgresql-client \
 && rm -rf /var/lib/apt/lists/*
RUN curl -fsSL --retry 3 -o /tmp/actions-runner.tar.gz \
      "https://github.com/actions/runner/releases/download/v${RUNNER_VERSION}/actions-runner-linux-x64-${RUNNER_VERSION}.tar.gz" \
 && echo "${RUNNER_SHA256}  /tmp/actions-runner.tar.gz" | sha256sum -c - \
 && mkdir -p /opt/actions-runner \
 && tar -xzf /tmp/actions-runner.tar.gz -C /opt/actions-runner \
 && rm /tmp/actions-runner.tar.gz \
 && chown -R dev:dev /opt/actions-runner
RUN mkdir -p /etc/pgdt && echo runner > /etc/pgdt/egress-profile && chmod 0644 /etc/pgdt/egress-profile
# Claude Code's GitHub Action (anthropics/claude-code-action) installs its JavaScript packages with Bun at the start of every run. On this pool
# each job is a new container behind the egress allowlist, and that install alone took 181 s (PR #688, run 48251624036). The image carries Bun
# and a warm Bun package cache for the pinned action, so the install reads the cache instead of the registry. The action is fetched by its
# commit and git checks that the checkout is that commit; Bun's release archive is checked against its published sha256 before it is unpacked
# (by Python: the image has no unzip). CLAUDE_CODE_ACTION_SHA moves with the workflows' pin of the action (decision 0066), and the image is rebuilt.
ARG BUN_VERSION=1.4.4
ARG BUN_SHA256=bf8ccbfb2b0b80159e0f9a6d15c55317add8077534dbc6130a3edb52fccb395c
ARG CLAUDE_CODE_ACTION_SHA=d305b0f28abc435c6c13fb5a49abec683fbfc74f
ENV BUN_INSTALL_CACHE_DIR=/home/dev/.bun/install/cache
RUN curl -fsSL --retry 3 -o /tmp/bun.zip "https://github.com/oven-sh/bun/releases/download/bun-v${BUN_VERSION}/bun-linux-x64.zip" \
 && echo "${BUN_SHA256}  /tmp/bun.zip" | sha256sum -c - \
 && python3 -I -S -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" /tmp/bun.zip /tmp/bun \
 && install -m 0755 /tmp/bun/bun-linux-x64/bun /usr/local/bin/bun \
 && rm -rf /tmp/bun /tmp/bun.zip
# terraform.yml (decision 0088) plans and applies infra/terraform/github on this pool, behind the egress allowlist, which holds no HashiCorp
# host and gains none. So the image carries the Terraform CLI, within versions.tf's range, and a filesystem mirror of the one provider that
# configuration pins, integrations/github 6.6.0, in Terraform's packed layout; /etc/terraformrc installs providers from the mirror alone, and
# `init -lockfile=readonly` checks each against infra/terraform/github/.terraform.lock.hcl. Each archive's sha256 is checked before it is
# unpacked or placed: TERRAFORM_SHA256 is the linux_amd64 line of releases.hashicorp.com's terraform_1.17.3_SHA256SUMS, TF_GITHUB_SHA256 the
# linux_amd64 line of the provider release's SHA256SUMS (also the registry's `shasum`), both read on 2026-12-21. Raise a version and its
# hash together; a new provider version is a change to versions.tf, its lock file and this stage in one pull request.
ARG TERRAFORM_VERSION=1.17.3
ARG TERRAFORM_SHA256=c020da3e2b9e6ab1484119034bfe4233aa2b1669fc10e2455edded020ccd0510
ARG TF_GITHUB_VERSION=6.6.0
ARG TF_GITHUB_SHA256=772edb5890d72b32868f9fdc0a9a1d4f4701d8e7f8acb37a7ac530d053c776e3
ARG TF_MIRROR=/usr/local/share/terraform/providers
RUN curl -fsSL --retry 3 -o /tmp/terraform.zip \
      "https://releases.hashicorp.com/terraform/${TERRAFORM_VERSION}/terraform_${TERRAFORM_VERSION}_linux_amd64.zip" \
 && echo "${TERRAFORM_SHA256}  /tmp/terraform.zip" | sha256sum -c - \
 && python3 -I -S -c "import sys, zipfile; zipfile.ZipFile(sys.argv[1]).extractall(sys.argv[2])" /tmp/terraform.zip /tmp/terraform \
 && install -m 0755 /tmp/terraform/terraform /usr/local/bin/terraform \
 && rm -rf /tmp/terraform /tmp/terraform.zip \
 && mkdir -p "${TF_MIRROR}/registry.terraform.io/integrations/github" \
 && curl -fsSL --retry 3 -o "${TF_MIRROR}/registry.terraform.io/integrations/github/terraform-provider-github_${TF_GITHUB_VERSION}_linux_amd64.zip" \
      "https://github.com/integrations/terraform-provider-github/releases/download/v${TF_GITHUB_VERSION}/terraform-provider-github_${TF_GITHUB_VERSION}_linux_amd64.zip" \
 && echo "${TF_GITHUB_SHA256}  ${TF_MIRROR}/registry.terraform.io/integrations/github/terraform-provider-github_${TF_GITHUB_VERSION}_linux_amd64.zip" | sha256sum -c - \
 && printf 'provider_installation {\n  filesystem_mirror {\n    path    = "%s"\n    include = ["registry.terraform.io/integrations/github"]\n  }\n}\n' "${TF_MIRROR}" > /etc/terraformrc \
 && chmod -R a+rX "${TF_MIRROR}" /etc/terraformrc
ENV TF_CLI_CONFIG_FILE=/etc/terraformrc \
    CHECKPOINT_DISABLE=1
USER dev
RUN git init -q /tmp/cca \
 && git -C /tmp/cca fetch -q --depth 1 https://github.com/anthropics/claude-code-action "${CLAUDE_CODE_ACTION_SHA}" \
 && git -C /tmp/cca checkout -q FETCH_HEAD \
 && test "$(git -C /tmp/cca rev-parse HEAD)" = "${CLAUDE_CODE_ACTION_SHA}" \
 && for d in /tmp/cca /tmp/cca/base-action; do if [ -f "$d/package.json" ]; then (cd "$d" && bun install --frozen-lockfile); fi; done \
 && rm -rf /tmp/cca \
 && test -d "${BUN_INSTALL_CACHE_DIR}"
COPY --chown=root:root --chmod=0755 orchestration/runners/entrypoint.sh /usr/local/bin/runner-entrypoint.sh
# The digest of this stage's build inputs on main (orchestration/runners/scaler.py, ensure_image: this file, its .dockerignore and the files
# that lets in), read back with `docker image inspect`; a change to any of them rebuilds the image. Last, so no layer's cache depends on it.
ARG PGDT_RUNNER_INPUTS=none
LABEL pgdt.runner.inputs=${PGDT_RUNNER_INPUTS}
USER dev
WORKDIR /opt/actions-runner
ENTRYPOINT ["/usr/local/bin/runner-entrypoint.sh"]
