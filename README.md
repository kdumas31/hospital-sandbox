# Single-Hospital Sandbox

A small, **fully synthetic** hospital that runs on a computer and checks itself.

It replays 12-hour and 24-hour shifts of a made-up medical-surgical unit (4 beds, 1 prescriber,
1 pharmacist, 2 nurses, a handful of drugs) as a list of events: admit a patient, order a drug,
verify it, dispense it, give it, observe the patient, release the bed. After every event, a
checker asks: *is this still safe and consistent?* The rules it asks are called **invariants**.
If an event breaks one, it is rejected and the checker says which rule and why. Later phases add
labs, transfers, controlled substances, shift handoffs, stale MAR and missed-scan records, and a
read-only export for RxOptima tools.

It was built to test pharmacy workflow tools against a realistic, repeatable hospital, without
ever touching real data.

> **Synthetic data only. Not clinical advice.** Every patient, drug quantity, actor, bed and
> event here is invented. Nothing in this project is medical, pharmacy or clinical guidance, and
> it must not be used to make care decisions. It contains no real patient data and no data from
> any real health system.

## Phases

Eight phases, each built, verified and locked before the next:

- **1**: The core 12-hour shift: admit, order, verify, dispense, give, observe, discharge, with bed, dose, stock and schedule rules. (INV-01 to INV-32)
- **2A**: Lab tests: collection clocks, result timing, and no discharge with a result still pending. (INV-33 to INV-35)
- **2B**: Places: watch flags, wrong-place and out-of-service beds, and patient transfers. (INV-36 to INV-39)
- **2C**: Shared resources such as blood units: unit tracking, naming, and misses caused by stockouts. (INV-40 to INV-42)
- **3A**: 24-hour shifts: day-to-night handoff that covers every nurse and pharmacist and every open task. (INV-46 to INV-48)
- **3B**: Controlled substances: witnessed waste, vault-to-cabinet custody transfers, and count reconciliation. (INV-43 to INV-45)
- **3C**: Stale MAR views and missed barcode scans: what each person saw versus what really happened. (INV-49 to INV-51)
- **3D**: Read-only RxOptima export: data bundles for four pharmacy tools, checked for shape, freshness and traceability. (INV-52 to INV-54)

See the [scenario report](https://kdumas31.github.io/hospital-sandbox/report.html) and the [demo page](https://kdumas31.github.io/hospital-sandbox/).

## What is in it

| Piece | What it does |
|---|---|
| `hospital/check.py` | The replay engine and all invariant checks (INV-01 to INV-54). |
| `hospital/scenarios/` | Example shifts: normal, stress (a missed dose, a refused arrival), and deliberately illegal ones. |
| `hospital/fixtures/` | One tiny failing case per invariant, proving each rule can actually fire. |
| `hospital/tests/` | The full test suite (`run_all.py`) with mutation tests, determinism, and conservation checks. |
| `hospital/rxoptima_export.py` | Read-only export of an accepted run into data files for four RxOptima tools. |
| `hospital/record_view.py` | Builds a static HTML view of a run. |
| `hospital/invariants.md` | The plain list of every rule. |
| `CONSTITUTION.md`, `FIRST_PRINCIPLES_V2.md`, `FIRST_PRINCIPLES_V3.md` | The design rules the build was judged against. |
| `docs/index.html` | A one-page static demo, ready for GitHub Pages. |

## How to run it

You need Python 3.9 or newer. There is nothing to install.

```bash
cd hospital
python3 -B tests/run_all.py
```

A passing run ends with exit code 0 and prints lines like `FIXTURES 54/54 PASS`, followed by
scenario results for each phase.

To replay a single normal shift:

```bash
cd hospital
python3 -B check.py scenarios/normal.jsonl
```

Note: `check.py` writes any rejections to `scenarios/rejections.jsonl`, which the test suite
expects to stay empty. Only replay the *normal* and *stress* scenarios in place. Run the
illegal scenarios on a copy of the folder, or just use `tests/run_all.py`, which uses a scratch folder.

Optional: the exporter and its tests refuse to write into sibling RxOptima app folders. Those
folders are looked up under `~/Projects`; set `RXOPTIMA_PROJECTS_DIR` to change that. If they do
not exist on your machine, the guard simply has nothing to protect.

## The 54 invariants, in groups

Full text is in `hospital/invariants.md`.

- **Patients and beds** — one episode per patient, one patient per bed, entry fails closed when full, exit and bed-release rules, closing an episode (INV-01, 03–06, 19, 20, 31).
- **People and time** — time only moves forward, the right person is on duty for the right action, hands-on time cannot overlap, shift change and 24-hour crews with a formal handoff (INV-02, 07, 08, 28, 46–48).
- **Medication safety** — dispense needs a live verified order, administer gate, allergies, dose ceilings, therapeutic duplicates, order lifecycle, missed doses (INV-09–13, 17, 18, 26, 27).
- **Stock and custody** — shelf and bedside counts never go negative, quantities are conserved, restock schedule, stockouts, controlled-substance witness and custody counts (INV-14–16, 21, 40, 42–45).
- **Labs and places** — delayed lab results, collection clocks, pending results on exit, wrong place, out-of-service equipment, transfers (INV-25, 32–39).
- **Data hygiene** — unique ids, closed schemas, references resolve, quantity grammar, namespaces, opening purity (INV-22–24, 29, 30, 41).
- **Records and exports** — record views are pure, fault requests are valid, scans are complete, export files match the accepted run exactly (INV-49–54).

## Current verified status

- Fixtures: **54 / 54 pass** (one failing case per invariant).
- Scenarios for every phase: **all pass**; the normal and stress runs report 0 unexpected rejections.
- Phases built and verified: 1, 2A, 2B, 2C, 3A, 3B, 3C, 3D.
- Earlier locked fixtures and scenarios are checked byte-for-byte (SHA-256) when those files are present.

## How it was built

One person (a pharmacist) directed AI tools in clearly separated jobs, so no model graded its own homework:

1. **Brief first.** Write down who uses it and what they must see and decide, before any code.
2. **Spec.** A planner model writes a numbered spec for the phase.
3. **Builder.** Codex builds the phase from the spec, then runs the verify suite.
4. **Two independent reviewers.** Gemini and Claude each review read-only. Any "MUST fix" goes back to the builder, then both re-review until both approve.
5. **Lock.** Approved fixtures and scenarios are hashed and may not change in later phases.
6. **Final review.** Grok does a blunt full-project review against the original brief.

## Who built it

Kevin Dumas, PharmD (RxOptima).

## License

MIT License. See `LICENSE`. Copyright (c) 2026 Kevin Dumas.
