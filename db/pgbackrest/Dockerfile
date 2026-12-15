ARG BASE=pgdt-postgis-h3:16-3.4-h3.4.2.2

# pgBackRest (https://pgbackrest.org, MIT licence) inside the warehouse's Postgres container: WAL archiving, point-in-time
# recovery and the tool's own retention (decision 0062, to-do E13t). A layer on the image db/Dockerfile builds, so db/Dockerfile and the
# tag of pgdt_pub and pgdt_airflow_db do not change.
#
# Build (after the base exists; BASE defaults to the 16 image, which db/dev_database.py's PITR_IMAGE names):
#   docker build --no-cache -t pgdt-postgis-h3:16-3.4-h3.4.2.2-pgbackrest2.59.3 -f db/pgbackrest/Dockerfile db/pgbackrest/
#   docker build --no-cache --build-arg BASE=pgdt-postgis-h3:18-3.7-h3.4.2.3 -t pgdt-postgis-h3:18-3.7-h3.4.2.3-pgbackrest<v> \
#     -f db/pgbackrest/Dockerfile db/pgbackrest/                      # the 18 variant (#786), <v> the trixie version below
#
# Pinned versions, one per Debian release of the base, so the build argument chooses a base and never a version:
#   bullseye (16): pgBackRest 2.59.3, built from the release's source tarball in the stage `build` below. PGDG publishes no bullseye
#                  package after 2.59.1-1.pgdg11+1 (bullseye-pgdg on apt-archive.postgresql.org, read 2026-12-15), and every version
#                  before 2.59.3 is affected by the security notice "Weak Encryption Subkeys and Salts" of 2026-10-04
#                  (https://pgbackrest.org/news.html; #1112).
#   trixie (18):   unpinned, the package from the live apt.postgresql.org: its PGDG trixie version has not been read yet; the first build's
#                  log names it (dpkg-query below), and the commit after that build pins it here and in the 18 tag.
# A pin that does not resolve, a tarball whose sha256 differs, or a base of another release fails the build loudly; it never installs another
# version. A new pin is a change to this file and to its tag, and the 16 tag is named in db/dev_database.py (PITR_IMAGE).
#
# Both stages start from the same base, so the binary is compiled against the libraries it runs with. The compiler and the -dev packages
# stay in the stage `build`; the final image receives the one binary.

# Stage `build` (bullseye only; on trixie it leaves /out empty). pgBackRest's own build for Debian, from the 2.59.3 user guide ("Build",
# doc/html/user-guide.html in the tarball): its listed build dependencies, `meson setup` and `ninja`. libc6-dev is named because
# --no-install-recommends drops it from gcc. libpq-dev is held at the base's libpq5 version (PGDG's archive keeps every version), so the
# binary links against the libpq the server already has.
# The sha256 is the release's: the GitHub asset pgbackrest-2.59.3.tar.gz, as its digest, the release's own .sha256sum asset and the
# Checksums-Sha256 of PGDG's pgbackrest_2.59.3.orig.tar.gz (the same 1,165,978 bytes) all give it. pgBackRest's tarball (from 2.59.0)
# ships its generated code, so neither libyaml nor the code generator is needed.
FROM ${BASE} AS build
RUN set -e; \
    . /etc/os-release; \
    install -d /out; \
    case "$VERSION_CODENAME" in \
      bullseye) ;; \
      trixie) exit 0 ;; \
      *) echo "no pgBackRest pin for Debian $VERSION_CODENAME" >&2; exit 1 ;; \
    esac; \
    version=2.59.3; \
    sha256=14037901db002e5536a948bf9f0fc0ff6cde31f4e675d3e9b46f129071bf2e5f; \
    sed -i 's#http://apt.postgresql.org/pub/repos/apt/#http://apt-archive.postgresql.org/pub/repos/apt/#' /etc/apt/sources.list.d/pgdg.list; \
    apt-get update; \
    apt-get install -y --no-install-recommends \
      ca-certificates curl \
      python3-distutils meson gcc libc6-dev pkg-config \
      "libpq-dev=$(dpkg-query -W -f='${Version}' libpq5)" \
      libssl-dev libxml2-dev liblz4-dev libzstd-dev libbz2-dev libz-dev libssh2-1-dev libsystemd-dev; \
    curl -fsSL -o /tmp/pgbackrest.tar.gz "https://github.com/pgbackrest/pgbackrest/releases/download/release%2F${version}/pgbackrest-${version}.tar.gz"; \
    echo "${sha256}  /tmp/pgbackrest.tar.gz" | sha256sum -c -; \
    install -d /build; \
    tar -xzf /tmp/pgbackrest.tar.gz -C /build; \
    meson setup /build/pgbackrest "/build/pgbackrest-${version}"; \
    ninja -C /build/pgbackrest; \
    install -m 0755 /build/pgbackrest/src/pgbackrest /out/pgbackrest

# The final image. On bullseye the binary comes from the stage `build`, with the libraries it links that the base may lack (libssh2-1 among
# them). --no-upgrade leaves every package the base already has at its version, and the build fails if any PostgreSQL package or libpq5
# changed, or if the binary misses a library. On trixie the PGDG package is installed, as before. Either way the binary must answer
# `pgbackrest version` as postgres (from 2.59.0, root needs allow-root).
#
# The three directories are made here, owned by postgres, mode 0750. An empty named volume takes the ownership of the directory it is
# first mounted on, which is what makes the repository volume work under rootless Docker without a chown at run time.
#
# The configuration holds no secret: the repository's cipher key reaches pgbackrest through the container's environment, by name.
FROM ${BASE}
COPY --from=build /out/ /usr/bin/
RUN set -e; \
    . /etc/os-release; \
    pg_before="$(dpkg-query -W -f='${Package}=${Version}\n' 'postgresql*' libpq5)"; \
    case "$VERSION_CODENAME" in \
      bullseye) sed -i 's#http://apt.postgresql.org/pub/repos/apt/#http://apt-archive.postgresql.org/pub/repos/apt/#' /etc/apt/sources.list.d/pgdg.list \
                && apt-get update \
                && apt-get install -y --no-install-recommends --no-upgrade \
                   libxml2 libssh2-1 liblz4-1 libzstd1 libbz2-1.0 zlib1g libssl1.1 libsystemd0 libpq5 \
                && if ldd /usr/bin/pgbackrest | grep 'not found'; then echo "pgbackrest misses a library" >&2; exit 1; fi \
                && if [ "$pg_before" != "$(dpkg-query -W -f='${Package}=${Version}\n' 'postgresql*' libpq5)" ]; then \
                     echo "installing pgBackRest's libraries changed a PostgreSQL package" >&2; exit 1; \
                   fi ;; \
      trixie) apt-get update \
              && apt-get install -y --no-install-recommends pgbackrest \
              && dpkg-query -W pgbackrest ;; \
      *) echo "no pgBackRest pin for Debian $VERSION_CODENAME" >&2; exit 1 ;; \
    esac; \
    rm -rf /var/lib/apt/lists/*; \
    install -d -o postgres -g postgres -m 0750 /var/lib/pgbackrest /var/log/pgbackrest /var/spool/pgbackrest; \
    su postgres -s /bin/sh -c 'pgbackrest version'

# The mode is set here, not taken from the checkout: on ESI the accounts' umask is 0007, so a checkout's file is 0660 and the postgres
# user could not read a root-owned copy (pgBackRest error 041, rehearsal of 2026-12-10). The file holds no secret. The folder is made
# first: COPY --chmod would give a folder it creates the file's mode (0644, not searchable).
RUN install -d -m 0755 /etc/pgbackrest
COPY --chmod=0644 pgbackrest.conf /etc/pgbackrest/pgbackrest.conf
