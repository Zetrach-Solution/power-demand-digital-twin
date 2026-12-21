# 0073. Pull-based deployment by the owning account: a runner per ESI account takes the promote gate's own deploy job

- Date: 2026-12-11
- Decided by: project lead (four rulings of 2026-12-11, issue #795; the shape of the job, review of the pull request for #795)
- Status: accepted. [Accepted by the project lead on 2026-12-21](https://github.com/Zetrach-Solution/power-demand-digital-twin/pull/1340#issuecomment-7897556013) (Lead session). The job itself is applied to `promote.yml` by the Lead's
  companion pull request, since agents cannot write `.github/workflows/`
- Amends: 0051, slice 4 (where the gated deploy job runs), "Rules out" (a standing registry credential on the host), and its open S6
  (moving to new tags automatically)

## Context

On 2026-12-11 five releases were deployed by hand. After `promote.yml` cut each tag, the Lead session built a git bundle on Windows,
streamed it over ssh into `pgdt-svc`, ran a move script from `/tmp` there (`checkout --target clone` and `install_user_env.sh --role svc`),
then `host_tasks.py migrate`. None of these steps was in the repository's deploy path, and the pipeline waited on that session: 11
minutes after #779 merged, nothing had acted. Decision 0051 planned slice 4 as a job on the Windows `deploy` runner, which would deploy
into ESI from another host and account. A first route, a CI runner started by the runner pool's scaler (#761), crossed accounts and was
reverted (#765).

The project lead ruled on 2026-12-11:

1. A read-only deploy key or a read token on a service account is acceptable.
2. Event-driven automation needs a realtime event and a polling fallback.
3. The account that owns a database operates on it: no cross-account credential or port.
4. Buy before build: the homegrown glue goes. Homegrown platform code only shrinks (#854).

## Decision

1. **The deploy is a GitHub Actions job.** `promote.yml`'s job `deploy-svc` runs after `record`, for a `data-platform` record of
   `promote` or `rollback`, in the environment `production`, on a GitHub Actions runner registered under the target's own account
   (label `pgdt-svc`). Its target is the tag the `record` step just wrote: `record` hands its deployment id, product and tag to the job
   as step outputs. A rollback is `promote.yml rollback`, which records the earlier tag and runs the same job.
2. **Its steps call products and the commands that already exist**; no wrapper is written for it:
   1. the window: wait while it is 01:45-07:00 Tokyo time or Airflow's REST API on the loopback reports a DAG run running or queued;
   2. `git fetch --prune --tags origin` in the account's clone;
   3. `host_tasks.py checkout --target clone --role svc --to <tag>`, which refuses a tag off `origin/main` or a dirty clone and puts
      the previous commit back when the clone's environments or imports fail;
   4. the moved clone's `orchestration/host/install_user_env.sh --role svc`;
   5. its `host_tasks.py migrate` (Flyway, forward only);
   6. `systemctl --user restart pgdt-airflow.service`;
   7. `curl` on Airflow's `/api/v2/monitor/health` until the metadatabase and the scheduler are healthy;
   8. `promote.py finish` with the job's outcome, unless the run was cancelled.
   A failure after step 3 fails the job and `finish` records `failure`; the way back is `promote.yml rollback`.
3. **The polling fallback is the runner's own.** The runner keeps an outbound HTTPS long poll to GitHub, and GitHub keeps a job no
   runner has taken queued for 24 hours. A job dispatched while the runner is down runs when it returns. No timer of the account
   deploys or fetches.
4. **The runner's own guard.** The runner's job-started hook (`orchestration/host/deploy_runner_hook.sh`) fails every job that is not
   `promote.yml` on `main` of this repository, started by `workflow_dispatch` or `workflow_run`. The runner sits in a runner group of
   its own, restricted to this repository and to that workflow. No job a pull request reaches may select a deploy runner's label
   (`governance/runner_labels.py`).
5. **Credentials.** The account holds one read-only git deploy key for its clone, mode 0600. The deploy job holds nothing standing:
   it uses the job's `GITHUB_TOKEN`, in the `finish` step alone.
6. **0051 slice 4** runs on the target's own account, not on the Windows `deploy` runner. **0051's S6** is closed by this record for
   `pgdt-svc`; `pgdt-stg` and `pgdt-prd` follow once the images are published to GHCR (#497).
7. **Who approves is unchanged.** The Lead's `promote` dispatch and the `production` environment's reviewer stay the gate (SO-10 B;
   0051 point 3). There is no continuous deployment to production without that gate.

### Event delivery

The realtime event reaches the account without anything listening on the host. The runner keeps an outbound HTTPS long poll to GitHub
on port 443 ("the runner then starts listening for jobs via the message queue HTTP long poll"), so the university border needs no
inbound rule. GitHub keeps a queued job for 24 hours before it cancels it, so a runner that is down for less than that loses no event.
A webhook receiver (Komodo's `/listener`, Portainer's and Doco-CD's webhooks) needs an inbound route and is not used.

## Mainstream equivalent

Pull-based continuous delivery by an in-environment agent behind a deployment-environment gate: a GitHub Actions self-hosted runner
taking a deployment job of an environment is GitHub's own form of it. A GitOps controller (Argo CD or Flux on Kubernetes; Komodo,
Doco-CD or Portainer on Compose) is the other; it is not used now, and is a row of 0059's "Deliberate deviations":

| Mainstream | What we use instead | Why not now | Revisit when |
|---|---|---|---|
| A GitOps controller (Argo CD or Flux on Kubernetes; Komodo, Doco-CD or Portainer on Compose) | a GitHub Actions runner per ESI account taking the gate's own deploy job (decision 0073) | ESI runs systemd units, not Compose stacks; the controllers' realtime path is an inbound webhook; a controller adds a control plane that commands other accounts | the services move to Kubernetes or to Compose stacks on more than one host, or a promoted target stays unapplied for more than 24 hours because the runner was down |

The candidates compared (issue #795): Komodo tracks image digests or a Stack's `commit`, beside the records, and its Core commands every
account; Portainer CE has limits on rootless Docker and no host pre-deploy step; Doco-CD runs no host command, so `host_tasks.py
migrate` could not run before a deploy, and polls one fixed reference where each release is a new tag; Dockge has no git source. None
reads the promote gate.

## Consequences

- No hand step after the gate for `pgdt-svc`: the bundle, the ssh stream, the move script in `/tmp` and the hand `finish` go. The
  clone's hourly fetch timer goes too (the job fetches first), and so does `checkout --target clone --back` (a rollback is
  `promote.yml rollback`).
- One process per account: the runner updates itself (GitHub's default) and is removed by GitHub after 14 days offline.
- A job cancelled after 24 hours in the queue leaves its record `in_progress`; the Lead sees it in `promote.yml status` and dispatches
  `rollback` or a new `promote` once the runner is back.
- Rules out: a deploy runner in another account; an inbound listener for deploy events; a `pull_request` trigger on any job a deploy
  label can take; an ephemeral-runner scaler per account; a deploy wrapper or reconcile timer of our own.

## Evidence

- Issue #795 (the rulings, the candidate table and its sources); #761 reverted by #765 (the cross-account route); #854 (homegrown code
  only shrinks).
- The hook's tests in `tests/unit/test_host_tasks.py`; the label rule in `tests/unit/test_runner_labels.py`; the step outputs in
  `tests/unit/test_promote.py`.
