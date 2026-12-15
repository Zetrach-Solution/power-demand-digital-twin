# The members' site cut-over to ESI (#468)

The procedure that makes production on ESI (the production account `pgdt-prd`, RUNBOOK "Production on ESI") the members' site and
keeps the Windows members' site as the way back. It is a parallel run, then a switch, then a rollback window: the industry's
parallel-run cut-over, with the old environment kept until the new one has served members cleanly. Every step below is the Lead's or
the Operator's; no agent runs one, and nothing in the repository switches traffic. The switch itself (phase 2) waits for the project
lead's go and for the decisions at the end of this sheet.

Product: the existing mechanism, with no new tool. `conf/deploy/staging_deploy.py` under the production deploy profile serves and rolls back a release,
the systemd user units of `conf/deploy/host_tasks.yaml` (`prd_host_services`, `prd_host_timers`) run it, the Caddy gateway of the
release image terminates TLS, Keycloak's own export and import move the accounts, and Healthchecks.io watches the backups.

`tests/unit/test_members_site_cutover.py` holds this sheet to the repository: every `pgdt-prd-` unit it names is declared, every
Healthchecks check it names is one `orchestration/liveness_ping.py` knows, every file it names exists, and every RUNBOOK section it
quotes is a heading there.

## Phase 0: ready for the parallel run

Each line is a command or a record that already exists; the cut-over starts only when every one holds.

| # | holds when | where it is written |
|---|---|---|
| 0.1 | the account is set up, its secrets file holds the seven names encrypted, and the site's certificate and key are placed | RUNBOOK, "Production on ESI" (set it up; the certificate) |
| 0.2 | a release is served: `staging_deploy.py show --environment production` names it and its rollback target | RUNBOOK, "Staging on ESI", with `--environment production` |
| 0.3 | the five long-running units are active and only `pgdt-prd-web` publishes, on the site address, port 8443 | RUNBOOK, "Production on ESI", Check it |
| 0.4 | the timers `pgdt-prd-keycloak-backup.timer`, `pgdt-prd-pub-backup.timer`, `pgdt-prd-offsite-backup.timer` and `pgdt-prd-check-results.timer` are enabled and each has run clean once | `systemctl --user list-timers 'pgdt-prd-*'`; `journalctl --user -u <unit>` |
| 0.5 | both restore drills ran clean by hand and are recorded in the drills' table | RUNBOOK, "Production on ESI", Restore drills on ESI |
| 0.6 | the import of the Windows Keycloak export into an empty store was rehearsed, and its exact command is written in RUNBOOK "Production on ESI" (Keycloak) | the rehearsal is the Lead's; until it is written, phase 2 does not start |

## Phase 1: the parallel run

Production on ESI serves beside the Windows members' site. Members keep using the Windows site; nobody is pointed to ESI, and no
member account exists there yet (the store holds only the realm file's clients and the master realm's administrator).

1. **Walk it.** The Lead signs in with an account made for the walk (`invite.sh` with `KEYCLOAK_CONTAINER=pgdt-prd-keycloak`), opens
   the map, a station's series and an export. That account is removed before phase 2, step 4, so the imported store holds members only.
2. **Probe it** as the Service levels section does, against the ESI origin: the availability probe and the latency sample, from a
   machine on the campus network.

   ```bash
   ORIGIN="$(. ~/pgdt/repo/conf/deploy/host_env.sh; pgdt_setting PGDT_MEMBERS_SITE_ORIGIN)"
   curl -s -o /dev/null -w '%{http_code}\n' "$ORIGIN/api/v1/copy"                                                  # 200, the certificate verified
   curl -s -o /dev/null -w '%{http_code}\n' "$ORIGIN/auth/realms/pgdt/protocol/openid-connect/auth?client_id=pgdt-web"   # 200
   for i in $(seq 1 100); do curl -s -o /dev/null -w '%{http_code} %{time_total}\n' "$ORIGIN/api/v1/copy"; done    # p95 under the objective
   ```

3. **Deploy through it.** At least one release is deployed and one is rolled back with `staging_deploy.py --environment production`
   during the parallel run, so the way back for a release is proven on this account before members depend on it.

**Go, no-go.** The Lead gives the go in the issue when, over the parallel run, the probe and the latency sample meet RUNBOOK "Service
levels" for the ESI origin, every `pgdt-prd-` timer of 0.4 ran clean every night, and the walk and the release rollback of steps 1 and 3
worked. Any miss is no-go: it is fixed, and the parallel run continues.

## Phase 2: the switch

In one window agreed with the members, away from the backups' times (01:45 to 04:30 Tokyo time). The order matters: the Windows site
stops before its accounts are exported, so no account changes between the export and the import.

1. **Stop invitations** on both hosts from here to the end of the rollback window (the glossary's rollback window).
2. **A Keycloak backup of the Windows site** (RUNBOOK, "The Keycloak backup"): `db/archive_keycloak.py lan`, by hand, one archive
   dated in the window.
3. **Stop the Windows members' site**, stop only (never `down`, never `-v`; its volumes are the way back):
   `docker stop pgdt_gateway_lan-caddy-1 pgdt_gateway_lan-api-1 pgdt_gateway_lan-keycloak-1`.
4. **Move the accounts**: the export of step 2 imported into the store of `pgdt-prd-kcdb` by the command 0.6 wrote, with the client
   `pgdt-web`'s redirect URIs, web origins and post-logout URI rewritten to the ESI origin; then
   `systemctl --user restart pgdt-prd-keycloak.service`, `admin_setup.py` again for the master realm, and every account checked with
   `conf/gateway/keycloak_users.py` against the export (exit 0, no account named).
5. **The watch stays on both sites** (RUNBOOK, "The outside dead-man switch (Healthchecks.io)", the free plan's limit): nothing is
   deleted in Healthchecks. The WSL timers of the transition backups (`conf/deploy/host_tasks.yaml` `wsl_timers`) keep backing up the stopped
   Windows site, the way back, and keep pinging `pgdt-pub-backup-wsl`, `pgdt-keycloak-backup-wsl` and `pgdt-offsite-backup-wsl`
   until the rollback window ends (phase 3). `pgdt-pub-backup-prd`, `pgdt-keycloak-backup-prd` and `pgdt-check-results-prd` already
   watch ESI's site; `pgdt-offsite-backup-prd` has no slot until phase 3, so until then the Lead reads `pgdt-prd-offsite-backup`'s
   result each morning (`systemctl --user list-timers 'pgdt-prd-*'`, `systemctl --user --failed`).
6. **Point the members to ESI** by the means decision D1 below names.
7. **Probe it** as phase 1, step 2, and have one member sign in. The cut-over is done when RUNBOOK "Production on ESI" says so: the
   three `-prd` checks `pgdt-pub-backup-prd`, `pgdt-keycloak-backup-prd` and `pgdt-check-results-prd` exist and each has pinged once.
   The fourth, `pgdt-offsite-backup-prd`, is created in phase 3.

## The way back

Within the rollback window, when the ESI site misses its service levels in a way a release rollback
(`staging_deploy.py rollback --environment production`) does not repair, or when the Lead says so. Every step is reversible; none
removes a volume.

```bash
# as pgdt-prd on ESI (sudo -iu pgdt-prd), with the environment of RUNBOOK "Production on ESI":
export XDG_RUNTIME_DIR=/run/user/$(id -u) && export DOCKER_HOST=unix://$XDG_RUNTIME_DIR/docker.sock
# 1. stop serving, so no member signs in on ESI while the members are pointed back; disabled, because a stopped but
#    enabled unit starts again at the host's next boot
systemctl --user disable --now pgdt-prd-web.service
# 2. which accounts changed on ESI since the switch: the live rows of pgdt-prd-kcdb against the export of phase 2, step 2
#    (the file the Lead keeps outside every repository); exit 0 is no difference, each DIFF: line names one account, never a credential
docker exec pgdt-prd-kcdb psql -U keycloak -d keycloak -At -F'|' -c "select u.username, u.enabled, count(c.id) from user_entity u join realm r on r.id = u.realm_id left join credential c on c.user_id = u.id where r.name = 'pgdt' group by u.username, u.enabled" | python3 ~/pgdt/repo/conf/gateway/keycloak_users.py <the export of phase 2, step 2>
```

```powershell
# 3. on the Windows host: start the members' site again, the same containers phase 2 stopped
docker start pgdt_gateway_lan-keycloak-1 pgdt_gateway_lan-api-1 pgdt_gateway_lan-caddy-1
```

Step 2 compares each account's existence, enabled flag and number of credentials (the query is `ACCOUNTS_SQL` of
`conf/gateway/release_up.sh`). A password changed on ESI keeps the credential count, so step 2 does not name that account.

Until the cut-over starts again at phase 1, the Lead runs no `staging_deploy.py bundle`, `rollback` or `rebuild` with
`--environment production`: each one restarts `pgdt-prd-web` even when it is disabled, and ESI would serve again while the members
are pointed at Windows. A release problem on ESI in that time is fixed before phase 1, not by a deploy.

4. Point the members back by the reverse of D1, then the Service levels probe against the Windows site's address.
5. Nothing in Healthchecks is undone: phase 2, step 5 deleted no check, so the WSL timers of the transition backups still back up the Windows
   site and their three `-wsl` checks still watch them.
6. Each account step 2 named is told what changed. Because step 2 cannot see a password changed on ESI, the message that a password
   set on ESI is the old one again goes to every member who could have signed in on ESI since the switch. Then the cause is found
   and fixed, and the cut-over starts again at phase 1, with `systemctl --user enable --now pgdt-prd-web.service` as its first
   command.

## Phase 3: the rollback window and the retirement

For 14 days after the switch, the Windows members' site stays stopped and unchanged (RUNBOOK, "Production on ESI", The rollback
window), and the WSL timers of the transition backups keep backing it up, watched. After 14 days with the service levels met, the Lead retires it
with the Windows exit (#744). Removing its volumes is a one-way door and its own step there, never part of this sheet.

The transition backups retire at the same point, their retire condition met (RUNBOOK, "The outside dead-man switch (Healthchecks.io)", the free
plan's limit, step 2): the Lead disables the three WSL timers of `wsl_timers`, deletes `pgdt-pub-backup-wsl`,
`pgdt-keycloak-backup-wsl` and `pgdt-offsite-backup-wsl`, runs `terraform apply` with `TF_VAR_deferred_checks` unset, copies `offsite-backup-prd.url` into
`pgdt-prd`'s `PGDT_HEALTHCHECKS_DIR`, and merges the pull request that deletes `wsl_timers` and `WSL_UNTIL_EXIT` in
`orchestration/liveness_ping.py`. `pgdt-offsite-backup-prd` then pings once, and every `-prd` check exists.

## Decisions for the project lead

Nothing below is taken by this sheet; each is the project lead's before phase 2.

| # | decision | recommendation |
|---|---|---|
| D1 | How members are pointed to ESI: a new address announced to them, the old host name moved to the ESI server (DNS, with a certificate for that name), or a redirect left on the Windows proxy | the new address announced, because it needs no DNS change and no change to the stopped Windows site; the way back is the same message reversed |
| D2 | How long the parallel run lasts, and whether a member besides the Lead walks it | one week, with one member's walk |
| D3 | What watches the ESI site's availability after the switch: the slots stay full (20 of 20), `PGDT_LivenessPing` probes the Windows origin, and `pgdt-prd-availability-ping` is written disabled until it has checks of its own (it probes the site at its bind address, `PGDT_MEMBERS_SITE_ADDRESS`, as the deploy's probe does, so it needs no change at the switch) | move the four availability checks' URL files to `pgdt-prd`, enable its availability ping and disable `PGDT_LivenessPing` in the same window, so the count stays 20 and the serving site is watched |
| D4 | The Windows site during the rollback window: stopped (the glossary's rollback window) or kept running (RUNBOOK's "kept as it is") | stopped, as phase 2, step 3: accounts cannot diverge, and the way back is `docker start` |
