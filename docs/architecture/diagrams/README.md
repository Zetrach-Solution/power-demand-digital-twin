# PDDT architecture views

Ten views of the Power Demand Digital Twin (PDDT), drawn from one model. The facts (people, systems, containers and their technology, components, deployment
instances with their binds, relations, host job classes, decision statuses, and each view's version and date) are written once,
in [`../model.yaml`](../model.yaml); `make_diagrams.py` reads it for every view and holds only the layout and the house style. For
each view, the `.drawio` file is the editable source; the `.svg` (shown in `docs/ARCHITECTURE.md` and the pages of
`docs/architecture/`) and the `.png` are drawn from the same geometry. Each view carries a key and a title block with its version,
date, status "Draft for review" and owner: Platform (the owner `governance/policies/roles.yaml` gives `docs/architecture/`), or
PDDT Lead for the API component view.

`tests/unit/test_architecture_model.py` holds the model to the code on every pull request: the containers and published ports of
the compose files that define the stacks, the Healthchecks checks of the host jobs, the decision records' statuses, this table, and
the committed `.drawio` and `.svg` files, which must equal a fresh render of the model.

| View | Notation | Question it answers |
|---|---|---|
| `c4_l1_system_context` | C4 level 1, system context | Who uses PDDT, and which outside systems does it depend on? |
| `c4_l2_containers_as_is` | C4 level 2, containers | What runs inside PDDT today, and how do the parts talk to each other? |
| `c4_l2_containers_to_be` | C4 level 2, containers, target | What runs today, what changes, what is new and what retires under decisions 0049, 0080 and 0081, and which record decides each change? |
| `c4_l3_api_components` | C4 level 3, components | What is inside the API container, the members' boundary: which routes, which checks, and which roles reach `pgdt_pub`? |
| `c4_l3_web_components` | C4 level 3, components | What is inside the web application: sign-in, the shell, the pages, the state, the generated client and the map stack? |
| `c4_l3_model_and_scenario_platform` | C4 level 3, components, target | How does a model package run as an MLflow pyfunc in the calibration and batch inference pipelines, how is a scenario delta applied to the base case, and where is each result written and read (decisions 0080 and 0081)? |
| `c4_deployment` | C4 deployment view | Where does each container run, what does it bind to, and which network zone can reach it? |
| `data_flow_and_classification` | Data flow, medallion layers | Where does each dataset come from, what class is it, what is kept out of the estimate, and where does data leave the platform? |
| `well_architected_scorecard` | AWS Well-Architected Framework, six pillars | Where is PDDT weakest, and in what order should the gaps be closed? |
| `c4_environments_and_promotion` | C4 deployment view, environments | How does a merge reach staging and then prod, where is the approval, and how is a release rolled back (decision 0051)? |

## Notation

- **C4 model** (Simon Brown) for the C4 views. Element types are tagged in brackets:
  `[Person]`, `[Software System]`, `[Container: technology]`, `[Deployment Node: technology]`,
  `[Component: module]`, `[Infrastructure: ...]`. C4 colours: person #08427B, PDDT #1168BD, container #438DD5,
  component #85BBF0, external system #999999. Every relationship is labelled "verb phrase [protocol]". A dashed grey element or line
  is built but not running (status `parked` in the model), or not built yet (`planned`).
- **Target views** (`target: true` in the model; the containers target and the model and scenario platform): the model's `to_be`
  block of an element or a relation says how the target differs from today. What runs today and does not change is solid in the C4
  colours. **Changes**: an orange outline. **New**: a dashed orange outline on a pale blue fill. **Retires**: a red outline on a pale
  red fill, the name struck through. A dashed line is a new relationship, a red line one that retires. Each changed element carries a
  chip per decision record that decides the change: navy when the record is accepted, purple with its status when it is not, such
  as "0081 (proposed)". The statuses come from the model, which the unit test holds to the records.
- **Data flow view**: Bronze is `public_data`, Silver is `canonical`, Gold is the estimates schema (today: `lab_data`) plus the
  sealed release in `pgdt_pub`. The fill shows the data class: Public, Internal, Restricted.
  The published model's inputs (its model card) are drawn as a boundary, and the egress points E1 to E3 are numbered.
  Measured flows are drawn as member content, as decision 0039 rules; only the answer key is Restricted.
- **Scorecard**: the six pillars of the AWS Well-Architected Framework. It is a self-assessment, not an audit.
- **Environments view**: what runs today is drawn solid in the C4 colours; what is not built yet is dashed and grey, with an orange
  chip naming the slice of decision 0051 that builds it. A slice the model records as done (`slices_done` of 0051) turns solid, with
  a green chip. The rollback path is the red dashed line.
- **Deployment view**: the scheduled host jobs are drawn by class (`host_jobs` in the model), not task by task.
  Technology badges (PG, PY, DK and so on) are text badges, not vendor logos.

## Editing

A fact (a name, a technology, a port, a relation, a status) changes in `model.yaml`; a position or a line route changes in
`make_diagrams.py`. Then regenerate from this folder with the host `.venv` (it needs Pillow, PyYAML and the Arial fonts of Windows)
and commit the `.drawio`, `.svg` and `.png` it writes:

```
python make_diagrams.py --png          # all ten views, with the PNGs
python make_diagrams.py c4_deployment  # one view, .drawio and .svg only
```

The script writes into this folder only. It checks the layout (overlaps, lines crossing boxes, text too large for its box, the
10 px grid) and refuses a relation whose ends are not the shapes of the model's `from` and `to`. It uses only draw.io core shapes,
and renders the PNG with Microsoft Edge in headless mode, which opens no window. Each render writes a temporary Edge profile to
`%TEMP%` and removes it afterwards.

Open a `.drawio` file in the draw.io desktop app to look or to try a layout. Do not upload these files to a web service: the data is
confidential until ESI phase 4. A change made only in the app is overwritten by the next render, and the unit test fails on it until
it is carried into the model or the script.
