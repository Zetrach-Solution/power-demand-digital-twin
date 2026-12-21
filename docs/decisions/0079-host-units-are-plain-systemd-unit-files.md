# 0079. The ESI host units are plain systemd unit files in the repository, installed as they are

- Date: 2026-12-15
- Decided by: the project lead, who accepted it on 2026-12-21 (link below); drafted by an agent job for the Lead. Only the build-vs-buy
  programme's row "Ansible or Podman Quadlet" (issue #876) stays open, and this decision does not depend on it
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session).
- Amends: 0063 point 2, as 0070 restates it: an ESI host unit is declared as a unit file of its own, not as an entry of
  `conf/deploy/host_tasks.yaml`. 0059 point 8 stands: Ansible stays the target of the host configuration layer, and takes these files over
  unchanged if it is adopted.

## Context

The project lead's order of 2026-12-12 retires homegrown tooling for bought, standard products (#876). One row of that programme is
`governance/host_tasks.py` with `conf/deploy/host_tasks.yaml`, measured on main at `3d114cf32`: 1,627 lines of Python, 1,683 lines of YAML
and 2,506 lines of tests (`tests/unit/test_host_tasks.py`, 125 tests).

**What the YAML declares.** On the ESI server, as user units of accounts with no sudo, installed by `orchestration/host/install_user_env.sh
--role <role>`:

| role (accounts) | timers: enabled, written disabled | long-running services: a container, a process | unit files |
|---|---|---|---|
| every role (`user_host_timers`) | 2: 2, 0 | none | 4 |
| `user` (`pgdt-stg` and the personal account) | none | 5: 4 (staging, the development database), 1 (the runner pool's scaler) | 5 |
| `svc` (`pgdt-svc`) | 10: 3, 7 | 10: 4, 6 (Airflow, MLflow, Prometheus, the collector, Grafana, the deploy runner) | 30 |
| `prd` (`pgdt-prd`) | 10: 4, 6 | 5: 5, 0 | 25 |
| **ESI, all roles** | **22: 9, 13** | **20: 13, 7** | **64** |

Each unit's text is already literal systemd syntax inside a YAML string (871 of the 1,304 YAML lines of the ESI sections). Every container
runs on the account's rootless Docker (`docker run`, `docker start -a`), not on Podman. On the Windows host the same file declares 7 scheduled
tasks and 5 WSL timers (10 unit files); they retire with the Windows exit (#744, decision 0070 point 3) and get no new mechanism.

**What `host_tasks.py` does**, by subcommand and caller:

| duty | host | callers |
|---|---|---|
| `load()`: the file's shape (unit names, ASCII and LF text, no placeholder on ESI, `enabled`, a timer per timer entry, Healthchecks keys) | both | every subcommand; `tests/unit/test_host_tasks.py` |
| `render <unit>` of an ESI unit, `user_host_units()`, `enabled_host_timers()`, `HOST_ROLES` | ESI | `install_user_env.sh` step 5 (`render`, then its `put_file`, `daemon-reload`, `enable --now` of each timer declared enabled), run by `promote.yml` `deploy-svc` on every deploy; `ROLE_UNITS` and `ROLE_TIMERS` of that script repeat the lists, and a test holds them equal |
| `timer_calendars()`, `HOST_TIMER_SECTIONS`, `healthchecks:` | ESI | `dt/publish/check_result.py` (`expected()`, `ping_schedule()`; the API image carries both files, `conf/deploy/api.Dockerfile`, `api_closure.py`), `tests/unit/test_healthchecks_tofu.py` |
| `compare` (schtasks XML, WSL units, `installed_files`) | Windows | RUNBOOK "Host tasks" by the Lead; it never reads ESI ("compare does not read that host") |
| `render` of a task, `--units`, `--system-units` | Windows, WSL | RUNBOOK by the Lead |
| `checkout --to/--back/--show`, `--target ops` | Windows | RUNBOOK by the Lead |
| `checkout --target clone` | ESI | `promote.yml` `deploy-svc` step 3; RUNBOOK "Deploying to an ESI account"; `sync_clone.sh` reads its record |
| `migrate` (Flyway) | ESI | `promote.yml` `deploy-svc` step 5; RUNBOOK |
| `wsl_resolver()`, `load()["wsl_timers"]` | Windows | `governance/check_backup_fresh.py` |

The drift report for ESI is not `host_tasks.py`'s: `install_user_env.sh --check` compares each unit file byte for byte (`put_file`) and exits
1 on a difference.

## Decision

1. **A host unit of an ESI account is a systemd unit file in the repository**, under `conf/deploy/systemd/<role>/` (`common/` for the units
   every role installs), named as today (`pgdt-<name>.service`, `pgdt-<name>.timer`), its text the text the account runs, comments
   included. The product is systemd itself; no wrapper format holds the text.
2. **A timer is enabled when its file has an `[Install]` section.** A timer written disabled has none, so systemd reports it `static` and
   it starts only by hand (`systemctl --user start <unit>.service`); enabling it is a pull request that adds `[Install]` with
   `WantedBy=timers.target`. The `enabled:` field, `ROLE_TIMERS` and `enabled_host_timers()` go. A long-running service keeps
   `WantedBy=default.target` and is still enabled by hand once (RUNBOOK names each step), as today.
3. **The installer stays `install_user_env.sh`**, its step 5 reading the role's folders instead of `render`: `systemd-analyze --user verify`
   on the files (on the host, where the binaries exist), its existing `put_file` into `~/.config/systemd/user`, `systemctl --user
   daemon-reload` when a file changed, then `enable --now` of each timer with `[Install]`. Copies, not `systemctl --user link`: a linked
   file would change under the running manager whenever the clone moves to another tag, before any reload. `--check` stays the drift
   report.
4. **Readers read the files.** `check_result.py` reads a timer's `OnCalendar=` lines from its file and the Healthchecks check it pings from
   its `liveness_ping.py <check>` line, as it already reads a DAG's; the `healthchecks:` field goes. The API image carries the folder from
   slice 1 on, and `host_tasks.yaml` until slice 5.
5. **Containers stay `.service` files that run rootless Docker.** Podman Quadlet is not adopted now (see "Mainstream equivalent").
6. **Ansible is not adopted for the units now.** It stays 0059's target (ring `assess`) for the host configuration layer as a whole, that
   is `install_user_env.sh`; if it is adopted, an `ansible.builtin.copy` of these folders and `ansible.builtin.systemd_service` with
   `scope: user` replace point 3's step, and the files do not change.
7. **Out of scope**: `checkout --target clone` and `migrate` (the deployment concern; the production deploy runs both, decision 0073), and
   the Windows and WSL duties, which leave with #744.

### Slices

One pull request each. Each moves units byte for byte except the `[Install]` sections of point 2. Its proof is the full test modules it
touches, `install_user_env.sh --role <role> --check` printing `ok:` for every unchanged file on the host, and `systemctl --user list-timers
'pgdt-*'` the same before and after.

| # | moves | deletes | the Lead's host steps |
|---|---|---|---|
| 1 | `svc_host_timers`, `pgdt-svc`'s 10 timers (20 files), into `conf/deploy/systemd/svc/`. `render <unit>` and `user_host_units()` read the folder for them, so step 5 and its output are unchanged except the 7 timers that lose `[Install]`; `check_result.py` reads them, and `api_closure.py` and `api.Dockerfile` carry the folder | the section (lines 600-949), its tests in `test_host_tasks.py`, the `healthchecks:` lists of those 10 entries | before: `systemctl --user list-unit-files 'pgdt-*.timer'` as `pgdt-svc`, pasted into the pull request, so that a timer enabled by hand keeps `[Install]`; after: none to run, since the next `promote.yml` deploy installs it; read its step 5 log (`ok:` for 13 files, 7 timers rewritten) and the timer list |
| 2 | `prd_host_timers`, 10 timers (20 files), into `prd/` | the section (lines 1214-1551) and its tests | the same listing as `pgdt-prd`; `install_user_env.sh --role prd --check`, then without `--check` (that account is not on a deploy runner yet, #497) |
| 3 | `user_host_timers`, Docker hygiene and the disk budget (4 files), into `common/`; after #879, which rewrites the hygiene unit | the section (lines 380-454), the last timer branch of `load()`, `enabled_host_timers()`, `ROLE_TIMERS` | `--check`, then the run, in each of the four accounts |
| 4 | the 20 services of the three roles into their folders | the three service sections, `HOST_ROLES`, `user_host_units()`, the ESI branch of `render`, `ROLE_UNITS`, `install_user_env.sh`'s call to Python for its units | `--check`, then the run, in each account; no service is restarted by the move |
| 5 | with #744: nothing moves | the Windows tasks, the WSL timers, `compare`, `render`, `--system-units`, `checkout` of the jobs and ops checkouts, `check_backup_fresh.py`'s twins, and `host_tasks.yaml` itself; what remains of `host_tasks.py` is `checkout --target clone` and `migrate` | the Windows exit's own steps |

## Mainstream equivalent

Unit files kept in the repository and installed as they are is the ordinary way to ship systemd services: it is what a distribution package
and an Ansible role's `files/` folder both hold. The installers compared, against the duties above:

| duty | (a) Ansible, an inventory of the three accounts | (b) plain unit files and a short install step (chosen) |
|---|---|---|
| declare the unit text | `files/` or `templates/` of a role | the folder |
| validate | `ansible-lint` for the playbook; the units still need `systemd-analyze verify` | `systemd-analyze verify`, which checks "unknown sections and directives" and commands "not found in the system or not executable" (systemd-analyze(1)) |
| enable state | `ansible.builtin.systemd_service: enabled:` per unit, a list in host or group variables | the `[Install]` section; systemd's own `static` state for the rest |
| install and reload | `ansible.builtin.copy`, `systemd_service: daemon_reload: true, scope: user`; "the executing user must have its own instance of dbus", set through `XDG_RUNTIME_DIR` (module documentation) | `put_file`, `systemctl --user daemon-reload` and `enable --now`, which exist |
| drift report | `--check --diff`: "In check mode, Ansible runs without making any changes"; `copy` shows the before and after, `systemd_service` predicts changes in check mode but has no diff support (its attributes table) | `install_user_env.sh --check`, which exists; a `diff -u` beside `put_file` is one line if a diff is wanted |
| reach the account | a local connection inside each account: decision 0073's ruling 3 rules out a control node that holds credentials for every account | the account's own installer, run by its own deploy job |
| new on each account | `ansible-core`, pinned, and a playbook and inventory | nothing |
| homegrown left | the readers of point 4 and a list of enabled units | the readers of point 4 and about 20 lines of step 5 |

(a) brings a second declaration format for one host and three accounts, and its strengths (many hosts, push over SSH) are the ones decision
0073 rules out here. Its real gain is the rest of `install_user_env.sh` (pinned downloads with checksums, the folder layout), which is 0059's
open `assess` and not this row; (b) leaves it open and does nothing it would undo.

**Podman Quadlet** generates services from `.container` files placed, rootless, in `~/.config/containers/systemd/` "during boot (and when
`systemctl daemon-reload` is run)" (podman-systemd.unit(5)); it drives Podman only. The 13 container units run rootless Docker, which the
runner pool's scaler, `docker exec` of pgBackRest, `staging_deploy.py` and Docker's own garbage collection (#879) also use. Adopting Quadlet
is a change of container runtime, not of unit format, and is not made here.

| Mainstream | What we use instead | Why not now | Revisit when |
|---|---|---|---|
| Podman Quadlet `.container` units | `.service` files that run rootless Docker | Quadlet needs Podman; every container tool of the ESI accounts is Docker's | a record moves the ESI accounts from rootless Docker to Podman |
| Ansible for the systemd user units | unit files installed by the account's own `install_user_env.sh` | one host, three accounts, no push across accounts (0073); the units need no templating | Ansible is adopted for `install_user_env.sh` (0059 point 8), or the units run on a second host |

**systemd presets** were considered for the enable state and are not usable: user preset files are read only from `/etc`, `/run` and
`/usr` (systemd.preset(5)), which an account with no sudo cannot write.

## Consequences

- `host_tasks.yaml` shrinks by 1,304 lines over slices 1 to 4, and the ESI half of `load()`, `render` and their tests go; the unit text moves
  into 64 files and is no longer escaped inside YAML. Homegrown Python and shell fall over the series (slice 4 removes step 5's Python call
  and the role lists, slice 5 most of `host_tasks.py`); a slice that adds a line in the guarded folders pays for it in the same pull
  request.
- A unit file is reviewed as the unit it is; an editor and `systemd-analyze` read it directly.
- The enable state of a timer is in the file. A timer enabled by hand on the host without a pull request shows as drift (`is-enabled`
  `enabled` where the file has no `[Install]`).
- Rules out: a second format that wraps unit text; units templated per account; a timer enabled by a list kept outside its file.
- `docs/architecture/model.yaml`, concerns `scheduling` and `host_configuration`, name the folder as canonical in slice 1 and drop
  `host_tasks.yaml` in slice 5.

## Evidence

- Issue #876 (the programme; the row "Ansible or Podman Quadlet: `host_tasks.py` and `host_tasks.yaml`, ~4,200 lines"); the counts above on
  main `3d114cf32`.
- systemd: systemctl(1) (`link`, `enable`, `preset`), systemd.preset(5), systemd-analyze(1), all at freedesktop.org/software/systemd/man/latest.
- Ansible: `ansible.builtin.systemd_service` module documentation; "Validating tasks: check mode and diff mode", docs.ansible.com.
- Podman: podman-systemd.unit(5), docs.podman.io.
- Decisions 0059 (point 8), 0063, 0070, 0073.
