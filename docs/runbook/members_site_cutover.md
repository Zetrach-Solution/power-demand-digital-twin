# The members' site cut-over to ESI (#468)

The procedure that makes production on ESI (the production account `pgdt-prd`, RUNBOOK "Production on ESI") the members' site. The
Windows members' site has been stopped since 2026-12-19 and is no way back (the project lead, 2026-12-23, on #468 and #744): there is
nothing to run ESI beside and nothing to point the members back to. The industry's pattern is a private pre-launch of the
production environment, internal only, with TLS from an internal CA until the public certificate is issued; the certificate's presence
is the switch (RUNBOOK, "Production on ESI", The certificate). Every step below is the Lead's or the Operator's; no agent runs one.

Product: the existing mechanism, with no new tool. `conf/deploy/staging_deploy.py` under the production deploy profile serves and rolls back a release,
the systemd user units of `conf/deploy/host_tasks.yaml` (`prd_host_services`) and `conf/deploy/systemd/prd` run it, the Caddy gateway of the
release image terminates TLS (Caddy's `tls internal` on the loopback, the site's certificate in public), Keycloak's own export and import
move the accounts, and Healthchecks.io watches the backups.

`tests/unit/test_members_site_cutover.py` holds this sheet to the repository: every `pgdt-prd-` unit it names is declared, every
Healthchecks check it names is one `orchestration/liveness_ping.py` knows, every file it names exists, and every RUNBOOK section it
quotes is a heading there.

## Step 1: production on the loopback, now

For the team only. The host env file sets `PGDT_MEMBERS_SITE_ORIGIN=https://localhost:8443` and leaves `PGDT_MEMBERS_SITE_ADDRESS`,
`PGDT_MEMBERS_SITE_CERT` and `PGDT_MEMBERS_SITE_KEY` empty: the deploy serves on 127.0.0.1:8443 with Caddy's internal CA.

1. **Deploy**: the account set up and its secrets file holding the seven names (RUNBOOK, "Production on ESI"), a release deployed with
   `staging_deploy.py bundle --environment production`, and `staging_deploy.py show --environment production` naming it.
2. **Walk it** through a tunnel, so that the browser's origin is the served one, https://localhost:8443, and Keycloak's redirects match:
   `ssh -N -L 8443:127.0.0.1:8443 pgdt-prd@<ESI server>`, then the browser on https://localhost:8443 (it warns about the internal CA).
   The Lead signs in with an account made for the walk (`invite.sh` with `KEYCLOAK_CONTAINER=pgdt-prd-keycloak`) and opens the map, a
   station's series and an export.
3. **Probe it** on the host, as the Service levels section does (`-k`: the internal CA is not one the host trusts):

   ```bash
   curl -sk -o /dev/null -w '%{http_code}\n' https://localhost:8443/api/v1/copy                                                  # 200
   curl -sk -o /dev/null -w '%{http_code}\n' "https://localhost:8443/auth/realms/pgdt/protocol/openid-connect/auth?client_id=pgdt-web"   # 200
   ```

4. **Deploy through it**: one release deployed and one rolled back with `staging_deploy.py --environment production`, so that a
   release's way back is proven on this account before members depend on it.
5. **The timers and the drills**: `pgdt-prd-keycloak-backup.timer`, `pgdt-prd-pub-backup.timer`, `pgdt-prd-offsite-backup.timer` and
   `pgdt-prd-check-results.timer` enabled, each run clean once (`systemctl --user list-timers 'pgdt-prd-*'`), and both restore drills
   run clean by hand and recorded (RUNBOOK, "Production on ESI", Restore drills on ESI).

## Step 2: the public listener, next year

The ESI administrator opens TCP 8443 to the campus and VPN sources and the UPKI certificate for the server's name is placed (the leaf,
then its chain, and its key with mode 0600). The Lead sets `PGDT_MEMBERS_SITE_ADDRESS`, `PGDT_MEMBERS_SITE_CERT`,
`PGDT_MEMBERS_SITE_KEY` and `PGDT_MEMBERS_SITE_ORIGIN` (https://<the certificate's name>:8443) in `pgdt-prd`'s host env file and
deploys again: the deploy now serves the public mode, and the probe of step 1 runs against that origin with the certificate verified.

`pgdt-svc`'s MLflow proxy takes the same origin as its OIDC issuer, from inside a container, where `localhost` is the container
itself: it cannot use the loopback origin, so it is set to the public origin at this step and not before.

## Step 3: the accounts

1. **D1**, decided by the project lead with the certificate: how the members reach the site.
2. **The walk accounts of step 1 are removed** from `pgdt-prd-keycloak`, so the store holds members only.
3. **The import is rehearsed** against the final origin, from the Windows Keycloak's last archive (RUNBOOK, "The Keycloak backup"),
   into an empty store, with the client `pgdt-web`'s redirect URIs, web origins and post-logout URI rewritten to the final origin; its
   exact command is then written in RUNBOOK "Production on ESI" (Keycloak).
4. **Move the accounts** by that command; then `systemctl --user restart pgdt-prd-keycloak.service`, `admin_setup.py` again for the
   master realm, and every account checked with `conf/gateway/keycloak_users.py` against the archive's export (exit 0, no account named).

## Step 4: the members are told

The members are told the address of D1 and that their accounts carried over, and one member signs in. The cut-over is done when RUNBOOK
"Production on ESI" says so: the three `-prd` checks `pgdt-pub-backup-prd`, `pgdt-keycloak-backup-prd` and `pgdt-check-results-prd`
exist and each has pinged once.

## The transition backups

The WSL timers of the transition backups (`conf/deploy/host_tasks.yaml` `wsl_timers`) keep backing up the stopped Windows site's stores
and pinging `pgdt-pub-backup-wsl` and `pgdt-offsite-backup-wsl` until #744's retirement of the Windows site. Then (RUNBOOK, "The outside
dead-man switch (Healthchecks.io)", the free plan's limit, step 2) the Lead disables the two WSL timers, deletes those two checks, runs
`terraform apply` with `TF_VAR_deferred_checks` unset, copies `offsite-backup-prd.url` into `pgdt-prd`'s `PGDT_HEALTHCHECKS_DIR`, and
merges the pull request that deletes `wsl_timers` and `WSL_UNTIL_EXIT` in `orchestration/liveness_ping.py`. `pgdt-offsite-backup-prd`
then pings once. Until then the Lead reads `pgdt-prd-offsite-backup`'s result (`systemctl --user --failed`). Removing the Windows
site's volumes is a one-way door and #744's own step, never part of this sheet.

## Decisions for the project lead

Nothing below is taken by this sheet.

| # | decision | recommendation |
|---|---|---|
| D1 | How members are pointed to ESI: a new address announced to them, or the old host name moved to the ESI server (DNS, with a certificate for that name); decided with the certificate (step 2) | the new address announced, because it needs no DNS change |
| D3 | What watches the ESI site's availability: `pgdt-svc`'s blackbox exporter probes the address and host name of its `blackbox.targets.yml` (RUNBOOK, "Observability on ESI (decision 0058)"), and its alerts go through Alertmanager | at step 2, put the ESI site's bind address and host name into `blackbox.targets.yml`; the store reads the file again by itself |
