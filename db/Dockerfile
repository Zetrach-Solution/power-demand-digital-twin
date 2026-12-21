# One recipe for every PostgreSQL major the project runs (#786), chosen by the build argument PG_MAJOR; db/base_images.json is the table of
# each major's base image and digest. A plain build is the 18 image pgdt-pubdb runs (#1357: the 16 base is Debian 11, past its support):
# PG_MAJOR and BASE_IMAGE default to the table's "18" entry (a unit test holds the two equal), so conf/deploy/image_digests.py records the
# same base for it. The 18 image keeps its cluster under its VOLUME /var/lib/postgresql, so every start of pgdt-pubdb on a named volume at
# /var/lib/postgresql/data sets PGDATA=/var/lib/postgresql/data, the layout the 16 image had. The 16 image is built for the warehouse of record,
# its pgBackRest layer and Airflow's metadata database, which run it until the production cut (RUNBOOK, "Upgrading the warehouse of record to
# PostgreSQL 18"); it and every other major are built through the module db/build_image.py, which fills BASE_IMAGE from the table, and the
# upgrade rehearsal builds its 18 server image and its `upgrade` target with it (RUNBOOK, "Major upgrade rehearsal"):
#   python db/pub/restore_drill.py --pgbackrest <stanza> --container <container> --upgrade-to 18 --build \
#     --upgrade-image pgdt-pg-upgrade:16-to-18 --new-image pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest<v>
ARG PG_MAJOR=18
ARG BASE_IMAGE=postgis/postgis:18-3.7@sha256:d15ce49573815bae77db4299ef43571efe5cb334eb9002a761492b6ce3f21269

FROM ${BASE_IMAGE} AS server
ARG PG_MAJOR

# h3-pg (https://github.com/postgis/h3-pg): the official PGDG binary package, same
# GitHub org as PostGIS itself (decision 0019 §1, phase 1 — the grid registry's H3
# index, IWA-154). postgis/postgis's base image already has apt.postgresql.org
# configured, since that is how it installs postgis itself — this is a plain apt
# install of a pinned version, not a from-source compile.
#
# Pinned by exact version, not a floating `apt-get install postgresql-16-h3`: this
# repository pins GitHub Actions by sha and treats requirements_lock.txt as the only
# dependency truth (CLAUDE.md) — an unpinned image would contradict both. A rebuild
# of this file, today or in five years, must produce the same image or fail loudly,
# never silently install a different h3.
#
# Rehearsed twice on a throwaway container and volume, never pgdt-db or
# the frozen baseline: once with a floating `apt-get install postgresql-16-h3` to
# prove the approach, and again built from these exact pinned strings (built
# 2026-09-24, resulting image sha256:b131c4b5f5e881e4e81067d69bfc9fd0319c09c4187b36c2607908fbf540f4f6)
# to prove the pins themselves resolve and work, not only the idea of pinning them.
# Both rehearsals confirmed: data survives recreating the container on this image
# against the same volume; CREATE EXTENSION h3 and h3_postgis both succeed
# (h3_postgis pulls in postgis_raster via CASCADE — named here so it is not
# discovered later in pg_extension); rolling the container back to the plain
# postgis/postgis:16-3.4 image, same volume, boots fine and every ordinary query
# still works — but SELECT * (or naming an h3index column directly) on a table
# that has one fails outright, since Postgres needs that type's now-missing I/O
# functions to format the row at all, not merely to interpret the h3 column.
#
# REQUIREMENT for whoever writes the grid registry and its readers (grid.* does
# not exist yet, and nothing reads it yet): every reader must name its columns
# explicitly, never SELECT * — including governance/role_probes.py's own write-
# grant probes, which use `SELECT *` today and will need a column-named form for
# any grid.* table (tracked on IWA-154, not yet done).
#
# Built by db/build_image.py (dev_database.py builds it when absent): --build-arg PG_MAJOR=16 and the table's 16 base; a plain build is 18.
# docker-compose.yml's db service names this tag explicitly, not
# postgis/postgis:16-3.4 directly — an unbuilt image makes `docker compose up`
# refuse to start rather than silently bring the database up without h3.
#
# The digest above (sha256:b131c4b5...) is REHEARSAL EVIDENCE — proof of exactly
# what was built and tested — not something docker-compose.yml resolves against.
# A locally built image is not bit-reproducible (the base's own packages can
# differ build to build even with these pinned version strings), so compose
# correctly names the tag, never that digest; pinning compose to it would be
# wrong the day this image is built fresh on another host. No image is
# pre-placed for an apply session either, for the same reason: the window
# builds from source as its own first step, and an image sitting on a host
# that nobody can prove came from this file is its own trap.
#
# apt.postgresql.org dropped bullseye-pgdg when Debian 11 left support: a build with no cache
# returned 404 on 2026-10-06 (the earlier 'it builds' was a cached layer), and the base image's
# pgdg.list still names it. PGDG keeps every version it ever published on
# apt-archive.postgresql.org, so the exact pins below resolve there. The source keeps its
# signed-by keyring: apt still verifies the archive's Release signature against it.
#
# 18: postgis/postgis:18-3.7 on Debian 13 (trixie), from the live apt.postgresql.org (no archive rewrite: trixie is supported). From 18 the
# image's VOLUME is /var/lib/postgresql, not .../data. Its PGDG packages are unpinned until their trixie versions are read: the build prints
# each installed version (dpkg-query -W), and the commit after the first build pins them here exactly, as the 16 case pins its own.
RUN set -e; case "$PG_MAJOR" in \
      16) sed -i 's#http://apt.postgresql.org/pub/repos/apt/#http://apt-archive.postgresql.org/pub/repos/apt/#' /etc/apt/sources.list.d/pgdg.list \
          && apt-get update \
          && apt-get install -y --no-install-recommends \
             libh3-1=4.5.0-1.pgdg11+1 \
             postgresql-16-h3=4.2.2-1.pgdg110+1 ;; \
      18) apt-get update \
          && apt-get install -y --no-install-recommends \
             libh3-1 \
             postgresql-18-h3 \
          && dpkg-query -W libh3-1 postgresql-18-h3 ;; \
      *) echo "PG_MAJOR=$PG_MAJOR has no package set in db/Dockerfile" >&2; exit 1 ;; \
    esac \
    && rm -rf /var/lib/apt/lists/*

# upgrade (PG_MAJOR=18 only): the 18 server plus the 16 server, PostGIS and h3 from PGDG trixie, so pg_upgrade finds the old binaries
# (/usr/lib/postgresql/16/bin) and every extension library on both sides. Only restore_drill.py --upgrade-to and the production cut run it,
# with no network. Its packages are unpinned for the reason the 18 case gives. A plain build never builds it: BuildKit builds only the stages
# the target needs, and the default target is the last stage below.
FROM server AS upgrade
ARG PG_MAJOR
RUN set -e; [ "$PG_MAJOR" = 18 ] || { echo "the upgrade target is built with PG_MAJOR=18, not $PG_MAJOR" >&2; exit 1; }; \
    apt-get update \
    && apt-get install -y --no-install-recommends \
       postgresql-16 \
       postgresql-16-postgis-3 \
       postgresql-16-h3 \
    && dpkg-query -W postgresql-16 postgresql-16-postgis-3 postgresql-16-h3 \
    && rm -rf /var/lib/apt/lists/*

# The default target: the server image of PG_MAJOR.
FROM server
