> Archived 2026-12-22 (#1495): `db/pub/readiness.py` is deleted. The chain is held by the blackbox probe of `/healthz` and `/api/v1/copy` with its alerts (`conf/observability/blackbox.yml`, `rules.yaml`), the pub target's dbt data tests (`dbt/tests/pub_build/`), the seal (`db/pub/seal_run.py`) and the deploy's `conf/gateway/env_check.py`.

# The demo build over the publication API (checklist item 8)

The production web build reads the 0033 API and refuses to fall back to the synthetic fixture (`web/vite.config.ts`). This page lists, in order, what has to be true before
that build shows the sealed champion run, who does each step, and how to see which steps are still open. It states no current state: `db/pub/readiness.py` reads it.

## See what is open (read-only, any time)

```bash
PGDT_PUB_DSN_RO=<pub_api_ro DSN> PGDT_PUB_DSN_INTERNAL=<pub_api_internal DSN> python db/pub/readiness.py
```

The DSNs are in the Operator's secrets file for the publication database; they are not in the repository. The script connects read-only as those two roles and refuses any
other, prints OK, MISSING or NOT CHECKED per line, and exits 1 if any line is not OK. Without the internal DSN the `pub_internal` tables are NOT CHECKED, which is not OK.

## The chain, in order

| # | Step | Who | How it is known to be done |
|---|---|---|---|
| 1 | `pgdt_pub` is up on 127.0.0.1:55433 with `migrate_pub_001` to `006` applied and the four roles' passwords set | Operator | `readiness.py` connects at all |
| 2 | Fill 1 is loaded for one run: every table in `dt/core/seal.FILL_1_TABLES` has rows for it | Platform (loaders), Operator (window) | one OK line per table |
| 3 | The run's build definitions are recorded: the map scale and gridlines, the frame floor and hash, `opening_finding_agreed`, `share_below_zero_rule_agreed` | Platform (`dt/publish/build_record.py`) | one OK line per definition |
| 4 | The key numbers include the three headroom keys: regenerate `docs/key_numbers.json` against the sealed run so `headroom.n_no_value` is present, then load it | Operator (read slot), Platform | the `key number` lines |
| 5 | The product text is loaded in both languages | Platform (`dbt build --target pub --select tag:pub_build`) | the `product text` lines |
| 6 | The Validator's first-fill acceptance passes and the Lead gives the GO | Validator, Lead | the acceptance file exists |
| 7 | The run is sealed: `ALLOW_DB_WRITE=1 python db/pub/seal_run.py --run-id R --acceptance acceptance_R.json --apply` | Operator | the `a sealed run` line |
| 8 | The API runs in the stack (`conf/gateway/compose.yaml`) with `PGDT_PUB_DSN_RO`, `PGDT_PUB_DSN_INTERNAL`, `PGDT_PUB_DSN_LOG` (the access log, role `pub_log_w`) and `PGDT_ISSUER` set in the stack's env file. Each role's password is the env file's `PUB_API_RO_PASSWORD`, `PUB_API_INTERNAL_PASSWORD` or `PUB_LOG_W_PASSWORD`, which `db/pub/pub-restore.sh` sets on the role when it restores the database; to set one by hand, psql's own `\password <role>` hashes it before it is sent, so the password never reaches the server or its log | Operator | the `API environment` lines, then `docker compose ps` showing the api healthy |
| 9 | The gateway is up and proxies the API's paths, including `/api/v1/copy`, `/api/v1/key-numbers` (the two public paths) and `/api/v1/headroom/export` | Control Plane, Operator | the Caddyfile names each path; `conf/gateway/check_gateway.py` passes |
| 10 | The web build is made with `VITE_API_URL` set to the gateway origin and served from the gateway | Product Engineer, Operator | the sign-in page loads its text and the map shows the run |

Step 2 and the seal are the long ones: a run is served only once it is sealed, and a sealed run never changes, so a fix to any of steps 3 to 5 after sealing means a new run.

## Routes the web client calls and the API does not serve yet

Found by the Data engineer on 2026-11-03 (main 6266d748) and checked here against `web/src/data/api.ts`, `dt/api/app.py` and `tests/unit/test_api_contract.py` (`TO_COME`). The contract
names these eight paths and the web client calls them, and no route serves them, so an API build stops at the shell (every region uses the bundle):

`/v1/bundle`, `/v1/frames` (an hour, or a range), `/v1/stations/{key}/series`, `/v1/stations/{key}/series.bin`, `/v1/stations/{key}/typical`, `/v1/stations/{key}/duration`,
`/v1/stations/{key}/headroom/series`, `/v1/findings/opening`.

Also: the client calls `/v1/claims/{claimId}`, which is not in the contract at all (a typed stub in `api.ts`); and the server serves `/v1/frames/columns` and `/v1/frames/file`, which the
client never calls. Every other path the client uses is served. This is step 0 of the chain: the checklist items (opening record, headroom card with its series) cannot be walked on an API
build until the routes exist, whatever `readiness.py` says about the data. The data they read is in fill 1 (`pub.station_series`, `pub.station_mean`, `pub.station_typical`, `pub.finding`,
`pub.frames`, `pub.service_area`, `pub.station`); what is missing is the routes, their contract entries where absent, and their disclosure grains.

## Two dependencies that are easy to miss

- The opening record (checklist item 4) reads `opening_finding_agreed` from the run's build definitions; the web fixture carries `agreed: false` until step 3 has written `1` for the run.
- `headroom.n_no_value` is absent from `docs/key_numbers.json` until step 4, and **step 4 as the generator is written today cannot come before step 7.** The generator counts the stations
  with no value in the newest SEALED run, but the key numbers must be loaded into the run (step 4) before it can be sealed (the seal requires every table of fill 1, and a loader
  refuses to write into a sealed run). The count itself is a read of `pub.station.reverse_eligible`, which `pub_api_ro` can read for an unsealed run too. So the generator needs to
  be told which loaded run to count (an option naming the run, refused for any run that is not in `pgdt_pub`), and the key file then goes in before the seal. Until that change,
  the file is generated with `--without-pub` and the key stays absent. It is a small change to `dt/publish/gen_key_numbers.py` and waits for the PR that adds the key to merge.
