# 0019. PGDT becomes a spatio-temporal grid data platform, with a research lane and a reviewer identity

- Date: 2026-09-15
- Decided by: project lead
- Status: accepted, amended by 0050 (§2, the research lane's bullet "truth stays behind it": the research lane reads
  every dataset, truth included, and a result is promoted frozen and scored forward), and by 0061 (§1: TimescaleDB is
  dropped; time is handled by native partitioning and the lake), and by 0081 (§1, Storage: scenario results go to the
  Iceberg lake of 0045 and 0060, not to a GeoParquet and Zarr lake)

## Context

Decision 0017 put the platform first. On 2026-09-15 the project lead set out what the
platform is for, and the problems it has to solve.

- **Beyond one estimate.** Distribution-substation demand was the first proposal, but it
  may not be what the next phase of the industry collaboration needs in the end. The same
  data should also serve other work:
  - PV generation;
  - power demand;
  - hosting-capacity simulation;
  - further engines;
  - research that brings in new datasets.
- **Space.** Today the estimate is integrated over Voronoi cells around each substation.
  Spatial information should move to a grid, with every variable allocated to grid cells.
  Time is handled by native PostgreSQL partitioning and the lake (decision 0061).
- **Resolution.** The smart-meter data and the licensed Zenrin data both come at a 500 m
  minimum.
- **Pace.** Estimation work stalled here under production-grade governance: a PR and a
  review for each change. Meanwhile an agent in the Paper A workspace derived v6.6 from
  v6.5 quickly. The project lead's review time went into governance, not into the method.
- **Review load.** The project lead still merges several PRs a day, because decision 0018
  residual (a) prevents the gate from telling a reviewer's verdict from the author's.

## Decision

1. **Target architecture: a spatio-temporal grid data platform.**
   - **The grid registry is the spatial key.** The base cell is the JIS standard half mesh
     (500 m). Every open variable is stored at 500 m and aggregated on demand through
     weighted crosswalks: to 1 km and coarser meshes, to an H3 index for analysis, and to
     any boundary (substation service area, feeder, municipality, custom). The Voronoi
     service areas become one crosswalk among these, and replacing it later changes no
     engine and no stored variable.
   - **Storage.**
     - Serving: PostgreSQL with PostGIS and h3-pg.
     - Snapshots and large gridded arrays: a GeoParquet and Zarr lake.
     - Decision 0007's choices stand.
     - Grid variables are stored in factorised form, as cell weights times shared hourly
       bases, and only the aggregates in use are materialised. A full cell × hour table
       would run to billions of rows a year per variable.
   - **Engines share one contract:** grid features in, grid variables out. Each run is
     registered with its code, data and model versions (MLflow, decision 0007) and scored
     before promotion. The first engines are PV generation, power demand, substation
     demand, and hosting capacity (headroom per substation first, feeder models once
     network data exists).
   - **Serving.**
     - Versioned data products, each with a trust level.
     - Map tiles.
     - A scenario API that composes precomputed bases.
     - The metrics layer. `docs/key_numbers.json` stays the only source of published
       figures.
   - **The restricted zone.** Three things are in it:
     - validation truth;
     - the NDA smart-meter data;
     - the licensed Zenrin data.

     They are used inside the platform and never in an external product. **Derived
     substation-level estimates stay inside the lab, by institution policy.** External
     material shows method, architecture and aggregates only.
2. **Two lanes.**
   - **The research lane.**
     - Exploration workspaces iterate without a PR per change.
     - They read the platform's data products read-only, and log each run.
     - They get metrics from the scoring service, and truth stays behind it.
     - A weekly comparison against the frozen v6.5 baseline gives the professor visible
       progress.
     - **The research lane never waits for the platform.** The platform reads research
       outputs as they are, and asks for no restructuring.
   - **The platform lane** is governed as it is now.
   - **Promotion** is the boundary between the two. A method enters the platform with one
     PR, carrying its model card and validation report, and gets one full review.
     Governance applies to what is published, not to what is tried.
3. **v6.6 is accepted as a candidate method, including its disclosed exceptions.** v6.6 is
   the Paper A workspace's version. None of its disclosed exceptions enters an estimation
   formula:
   - its anchor was chosen with the sales-derived band in view;
   - area statistics took part in model selection, under a majority rule;
   - the 5,968-name basis was chosen knowing its effect on the band count.

   Its monthly PV coefficients are fitted to the area PV records, which is the same class
   of data as the integrated PV method under decision 0013. PGDT reads v6.6 from its
   exported files and does not rerun it. It stays unmerged work in progress until the
   project lead merges it in its own workspace. PGDT's independent re-score is recorded
   on its ticket.
4. **Delegation, plan B.** A second GitHub App is created, used only by reviewers. Once
   the gate accepts verdicts only from that App or from the project lead, three things
   change:
   - the gate, the audit, `policy.py` and `as_app.py` lose `project_lead_approval`. They
     stay at tier full, are reviewed through the reviewer identity, and merge through the
     gate;
   - the lead assistant's own PRs merge through the gate after an independent full review,
     except any that change the charter or `roles.yaml`;
   - five things stay with the project lead:
     - `.github/workflows/` (neither App has the Workflows permission);
     - claims (published figures);
     - firewall widening;
     - the charter and `roles.yaml`;
     - migrations that rewrite data.

   The target is project lead reviews about once a week. **The residual:** both private
   keys sit under the same operating-system user. The separation is therefore by tooling
   and by the audit, not by the operating system, which is the same boundary as decision
   0018 (b). Misusing the reviewer key would take a deliberate act, and it would be visible
   in the record.
5. **Phases.** These replace the phase plan in the "Workflow platform design" note.
   1. **Phase 0, research-lane quick win.** Local MLflow, the scoring service, and the
      v6.5 → v6.6 comparison.
   2. **Phase 1, grid foundation.** The grid registry and crosswalks, and the database
      extensions.
   3. **Phase 2, pipelines and quality.** Airflow for ingest and alignment, dbt, and
      OpenLineage.
   4. **Phase 3, engines on the grid.** PV first, then demand. The results are aggregated
      back to substations and checked for continuity against v6.x.
   5. **Phase 4, serving.**
   6. **Phase 5, hosting capacity and production.** The lab's Linux server, and alerting.

   Database extensions and new tables are migrations under decision 0008 §2: each needs a
   fresh backup, and the project lead applies it.

## Consequences

- v6.5 stays the frozen reference that every candidate method is compared against.
- Decision 0017 stands. This decision says what the platform is.
- The repository is kept lean as it grows:
  - generated output stays out of git;
  - superseded documents move to the archive;
  - a hygiene rule stops clutter from coming back.
- Delegation takes effect only when the reviewer App exists and the gate change has
  merged. Until then, decision 0018 applies unchanged.
