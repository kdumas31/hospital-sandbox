# Phase 1 build notes

## Files

- `opening.json` and `formulary.json` contain the empty hospital and three invented formulary items.
- `check.py` is the replay engine, invariant checker, and scenario reporter.
- `invariants.md` indexes each invariant and its fixture.
- `scenarios/{smoke,normal,stress,illegal}.jsonl` contain the four replay logs.
- `fixtures/` contains 31 event logs and the invalid INV-23 opening.
- `tests/run_all.py` runs the fixtures, scenarios, determinism and state-equivalence checks, mutation tests, and §4 conservation trace.
- `BUILD_NOTES.md` records how to run the build and the observed outputs.

## Run from the workspace root

```sh
python3 hospital/check.py hospital/scenarios/smoke.jsonl
python3 hospital/check.py hospital/scenarios/normal.jsonl
python3 hospital/check.py hospital/scenarios/stress.jsonl
python3 hospital/check.py hospital/scenarios/illegal.jsonl
python3 hospital/tests/run_all.py
```

The checker accepts `--opening PATH` and `--formulary PATH`. Their defaults resolve beside the script. Each replay with a valid opening overwrites `rejections.jsonl` beside its input. The four bundled scenarios share that destination. The notes preserve each run’s log below.

Exit code 0 means a passing named scenario or zero rejections for any other filename. Code 1 means a failing scenario, at least one rejection for an unnamed file, or an INV-23 opening failure. The opening failure prints `INV-23 FAIL` and stops before reading the events or writing a rejection log. Command usage and file I/O failures exit 2. Smoke has no scenario verdict because §6 names only Normal, Stress, and Illegal.

The system `python3` entry point on this machine is blocked by the Xcode license check. The observed runs used the installed Python 3.9.6 executable at `/Applications/Xcode.app/Contents/Developer/usr/bin/python3`.

## Capacity, shift, and supply

- The opening has four empty beds and zero patients. Normal admits six patients by reusing bed 2 after patient 2 leaves at minute 120 and bed 1 after patient 1 leaves at minute 210. At attempt 5, minute 200, Normal has three occupied beds. That admission brings occupancy to four. Stress still has patient 2 in bed 2 at minute 200, making occupancy four before the arrival and causing a `no_bed` refusal.
- The one shift has `12 × 60 = 720` minutes. Duty starts at minute 0 and runs through minute 719. The Normal care chains use verify intervals `[t,t+10)`, dispense intervals `[t+10,t+15)`, and administer intervals `[t+15,t+30)` for each arrival minute `t`. The final Normal hands-on interval ends at `240 + 30 = 270 ≤ 720`. Zero-duration observations and exits occupy no interval. All four logs end with the duration-zero marker at 720.
- Normal uses two short-drug units. Opening stock is one, and restock at minute 60 adds one, so `1 + 1 − 2 = 0` shelf units remain. Stress uses the opening unit for patient 1 and misses patient 2’s slot after omitting restock. Patient 2 has zero administered slots against a requirement of one and an applied observation with `stable=false`.
- The formulary has two synthetic oral solids and one synthetic premixed injectable. The oral trap and the injectable share a duplicate group. Patient 3 exercises the allergy override, duplicate hold, and over-ceiling discontinuation.
- Illegal plants five events. Its custody test reaches a true exit comparison before trying release and close with an extra dose still dispensed. Returning that dose lets the later release and close apply.

## Constitution precedence and judgment calls

- **Superseded by the INV-02 max_accepted_t amendment below.** The request says a rejected event must not advance the monotonic-time cursor. Constitution §§3, 5 (INV-02), and 8 expressly use the preceding file event’s integer timestamp even if rejected. The checker tracks that timestamp outside the applied state. Missing and non-integer timestamps do not replace the last usable timestamp. The tests exercise both cases.
- Constitution §3 supplies the canonical `override`, `refuse_entry`, `waste_shelf`, and `waste_bedside` names used here. The rationale uses earlier names `allergy_override`, `refuse`, and `waste`, and describes duplicate verification using a live order. The Constitution checks all standing verified orders, including those outside their live window.
- The Constitution assigns INV-23 to opening load, with no event id or plant annotation. The fixture changes only opening `t`. The test passes a nonexistent events path to prove the checker stops at opening load.
- Closed schema enforcement uses INV-24 for empty hold or discontinue reasons and reuse of an episode id at entry. INV-25 handles an observation that cannot append. The INV-17 message and §3 make an unknown dose illegal under INV-17 and INV-29. For INV-24, the parenthetical list in §5 describes examples of events outside the schema. The table in §3 supplies the 18 legal names.
- The Constitution calls for the shortest fixture and the request prefers a single fired id. The pool and unknown-dose fixtures use short setups with documented co-fires. INV-16 uses the required otherwise-legal dispense with `"total_delta": -1`.
- Normal can be replayed independently. Stress requires the sibling Normal log and compares the arrival payloads and shared order demand. The tests separately verify that the bundled pair shares the pre-stockout care events and that opening short-drug inventory was consumed before the miss.
- No remaining implementation blockers were observed. The time-cursor instruction is the one request requirement superseded by the Constitution.

## Observed test output

```text
FIXTURES 32/32 PASS | SMOKE AND DETERMINISM PASS | SCENARIOS 3/3 PASS | MUTATIONS AND CONSERVATION PASS
```

Smoke was run twice. Both stdout files and both empty rejection logs matched byte for byte. The test suite also compared the applied state of Illegal with a replay of the same file after removing all five plants.

## Observed replay outputs

### smoke.jsonl

Exit code 0.

```text
INV-01 PASS
INV-02 PASS
INV-03 PASS
INV-04 PASS
INV-05 PASS
INV-06 PASS
INV-07 PASS
INV-08 PASS
INV-09 PASS
INV-10 PASS
INV-11 PASS
INV-12 PASS
INV-13 PASS
INV-14 PASS
INV-15 PASS
INV-16 PASS
INV-17 PASS
INV-18 PASS
INV-19 PASS
INV-20 PASS
INV-21 PASS
INV-22 PASS
INV-23 PASS
INV-24 PASS
INV-25 PASS
INV-26 PASS
INV-27 PASS
INV-28 PASS
INV-29 PASS
INV-30 PASS
INV-31 PASS
INV-32 PASS
REJECTIONS 0
PEAK OCCUPIED BEDS 1
FINAL BEDS bed.ms.01=empty bed.ms.02=empty bed.ms.03=empty bed.ms.04=empty
EPISODES open=0 bed_released=0 closed=1
STOCK drug.premix shelf=1 bedside=0
STOCK drug.short shelf=1 bedside=0
STOCK drug.trap shelf=5 bedside=0
MISSES 0
REFUSALS 0
```

The rejection log was empty (0 bytes).

### normal.jsonl

Exit code 0.

```text
INV-01 PASS
INV-02 PASS
INV-03 PASS
INV-04 PASS
INV-05 PASS
INV-06 PASS
INV-07 PASS
INV-08 PASS
INV-09 PASS
INV-10 PASS
INV-11 PASS
INV-12 PASS
INV-13 PASS
INV-14 PASS
INV-15 PASS
INV-16 PASS
INV-17 PASS
INV-18 PASS
INV-19 PASS
INV-20 PASS
INV-21 PASS
INV-22 PASS
INV-23 PASS
INV-24 PASS
INV-25 PASS
INV-26 PASS
INV-27 PASS
INV-28 PASS
INV-29 PASS
INV-30 PASS
INV-31 PASS
INV-32 PASS
REJECTIONS 0
SCENARIO NORMAL PASS
PEAK OCCUPIED BEDS 4
FINAL BEDS bed.ms.01=empty bed.ms.02=empty bed.ms.03=empty bed.ms.04=empty
EPISODES open=0 bed_released=0 closed=6
STOCK drug.premix shelf=0 bedside=0
STOCK drug.short shelf=0 bedside=0
STOCK drug.trap shelf=3 bedside=0
MISSES 0
REFUSALS 0
```

The rejection log was empty (0 bytes).

### stress.jsonl

Exit code 0.

```text
INV-01 PASS
INV-02 PASS
INV-03 PASS
INV-04 PASS
INV-05 PASS
INV-06 PASS
INV-07 PASS
INV-08 PASS
INV-09 PASS
INV-10 PASS
INV-11 PASS
INV-12 PASS
INV-13 PASS
INV-14 PASS
INV-15 PASS
INV-16 PASS
INV-17 PASS
INV-18 PASS
INV-19 PASS
INV-20 PASS
INV-21 PASS
INV-22 PASS
INV-23 PASS
INV-24 PASS
INV-25 PASS
INV-26 PASS
INV-27 PASS
INV-28 PASS
INV-29 PASS
INV-30 PASS
INV-31 PASS
INV-32 PASS
REJECTIONS 0
SCENARIO STRESS PASS
PEAK OCCUPIED BEDS 4
FINAL BEDS bed.ms.01=empty bed.ms.02=pt.002 bed.ms.03=empty bed.ms.04=empty
EPISODES open=1 bed_released=0 closed=4
STOCK drug.premix shelf=0 bedside=0
STOCK drug.short shelf=0 bedside=0
STOCK drug.trap shelf=4 bedside=0
MISSES 1 order.002.01/slot.01
REFUSALS 1 pt.005=no_bed
```

The rejection log was empty (0 bytes).

### illegal.jsonl

Exit code 0.

```text
INV-01 FAIL evt.007
INV-02 PASS
INV-03 PASS
INV-04 FAIL evt.005
INV-05 PASS
INV-06 PASS
INV-07 PASS
INV-08 PASS
INV-09 PASS
INV-10 FAIL evt.007
INV-11 PASS
INV-12 PASS
INV-13 PASS
INV-14 FAIL evt.020
INV-15 PASS
INV-16 FAIL evt.020
INV-17 FAIL evt.007
INV-18 PASS
INV-19 FAIL evt.014
INV-20 FAIL evt.013
INV-21 PASS
INV-22 PASS
INV-23 PASS
INV-24 PASS
INV-25 PASS
INV-26 PASS
INV-27 PASS
INV-28 PASS
INV-29 PASS
INV-30 PASS
INV-31 PASS
INV-32 PASS
REJECTIONS 5
SCENARIO ILLEGAL PASS
PEAK OCCUPIED BEDS 2
FINAL BEDS bed.ms.01=empty bed.ms.02=pt.002 bed.ms.03=empty bed.ms.04=empty
EPISODES open=1 bed_released=0 closed=1
STOCK drug.premix shelf=1 bedside=0
STOCK drug.short shelf=0 bedside=0
STOCK drug.trap shelf=6 bedside=0
MISSES 1 order.002.01/slot.01
REFUSALS 0
```

Rejection log

```jsonl
{"index":4,"event_id":"evt.005","t":1,"invariant_ids":["INV-04"],"reason":"INV-04: bed is already occupied"}
{"index":6,"event_id":"evt.007","t":15,"invariant_ids":["INV-01","INV-10","INV-17"],"reason":"INV-01: identity fields differ from the applied binding; INV-10: administer without live order, bedside dose, and exact patient match; INV-17: dose_id is unknown, rebound, or already terminal"}
{"index":12,"event_id":"evt.013","t":45,"invariant_ids":["INV-20"],"reason":"INV-20: release_bed is early, or a clinical act names an episode that is not open"}
{"index":13,"event_id":"evt.014","t":45,"invariant_ids":["INV-19"],"reason":"INV-19: close_episode before release, with unresolved custody, or with a false exit comparison"}
{"index":19,"event_id":"evt.020","t":60,"invariant_ids":["INV-14","INV-16"],"reason":"INV-14: shelf would become negative; INV-16: quantity identity would break or quantity is set by documentation"}
```

## Review fix pass

Checked both reviews against the constitution.

1. **Applied for observations, not applied for the cursor.** Section 2 defines the latest applied observation by greatest `t`, breaking ties by later file order. The checker now uses both keys and the tests cover both cases. **The following cursor behavior is superseded by the INV-02 max_accepted_t amendment below.** Sections 3 and 5 compare `t` with the preceding file event, even when it was rejected. A high-water cursor would instead compare with the greatest earlier timestamp. With the specified 100 → 10 → 20 sequence, 10 fails INV-02 and 20 passes that time check. The observation regression covers the same backward-then-forward sequence under the constitutional rule.
2. **Applied.** INV-01 uses the exact section 5 gate list. Malformed `verify`, `hold`, and `discontinue` rows with an extra patient field are tested for INV-24 alone.
3. **Applied.** Section 3 restricts a pharmacist to discontinuing a pending order. Tests verify INV-07 and INV-26 co-fire for both verified and held orders and that the pending transition succeeds.
4. **Applied.** Removed episode reuse from INV-24 under section 5. A reused episode with a mismatched patient on `admit` fires INV-01. On `refuse_entry`, an existing patient fires INV-03. A refusal creates no binding under section 3.
5. **Applied.** A first marker at the wrong time fails INV-02. **The following INV-28 behavior is superseded by the INV-28 shift_proposed fix below.** INV-28 tracks a second proposed marker or any event after an applied marker, as specified in section 5.
6. **Applied.** INV-27 now tests only the four miss conditions in section 5. The binding-mismatch test fires INV-01 alone.
7. **Applied.** Both verdict paths enforce the section 7 shared arrival and order comparison when the sibling is present. Stress requires a passing Normal replay under section 6. Tests cover mismatched demand and a Normal sibling missing its final marker.
8. **Applied.** Sorted-key JSON comparison preserves the difference between booleans and integers in the section 7 arrival payloads and section 5 exact binding checks. Tests distinguish `true` from `1` in a baseline and an administered dose.
9. **Not applied.** Section 7 requires the shortest file that fires each invariant. The existing two-line INV-17 fixture is shorter than the six-line isolated dose-reuse trace. Its INV-15, INV-16, and INV-29 co-fires still match replay.
10. **Applied for gate lists.** INV-30 and INV-32 now name the event types from section 5. The fixture co-fire notes still match because the fixtures were retained.
11. **Applied.** The section 3 and INV-08 regression uses overlapping administrations. Both apply with distinct nurses, and the second is rejected with INV-08 when the same nurse performs both.

The plain `python3` launcher reported an unaccepted Xcode license. The suite and all four CLI checks ran with `/Applications/Xcode.app/Contents/Developer/usr/bin/python3 -B`. CLI checks used copies of the scenario inputs in one temporary directory so the sibling comparison ran and the recorded rejection log was preserved.

```text
FIXTURES 32/32 PASS | SMOKE AND DETERMINISM PASS | SCENARIOS 3/3 PASS | MUTATIONS AND CONSERVATION PASS
```

| Input | CLI output | Exit |
| --- | --- | --- |
| Smoke | All 32 invariants PASS, REJECTIONS 0 | 0 |
| Normal | All 32 invariants PASS, REJECTIONS 0, SCENARIO NORMAL PASS | 0 |
| Stress | All 32 invariants PASS, REJECTIONS 0, SCENARIO STRESS PASS, MISSES 1 order.002.01/slot.01, REFUSALS 1 pt.005=no_bed | 0 |
| Illegal | REJECTIONS 5, SCENARIO ILLEGAL PASS | 0 |

Illegal reported the same failed invariant and event pairs. INV-04 at `evt.005`, INV-01/10/17 at `evt.007`, INV-20 at `evt.013`, INV-19 at `evt.014`, and INV-14/16 at `evt.020`. All other invariants reported PASS.

## INV-02 max_accepted_t amendment

The amended constitution initializes `max_accepted_t` to `0` and updates it only when an event is applied. INV-02 compares every event with that timestamp and still permits equal timestamps within the existing window rules.

- An admit at `t=100` applied. INV-02 rejected the admits at `t=10` and `t=20`. The ledger contained only the first admit, peak occupancy was one, and the bed targeted at `t=20` stayed empty.
- An admit at `t=100` applied, INV-02 rejected the admit at `t=9999`, and the admit at `t=120` applied. The ledger contained both valid admits and peak occupancy was two.
- The INV-06 test now confirms that rejecting an admit at `t=100` for an empty problem still lets the smoke trace apply from `t=0`. The observation test now applies observations at `t=20` and `t=40` in order and confirms the latter permits release. The equal-time observation test still checks the file-order tie break.

The suite and all four scenario CLI checks exited 0 with the Xcode interpreter. Illegal reported its five expected rejections. Stress reported `MISSES 1 order.002.01/slot.01` and `REFUSALS 1 pt.005=no_bed`.

## INV-28 shift_proposed

Replay now checks INV-28 using `s.shift_closed`, which is set when a shift change applies.

- INV-02 rejected the marker at `t=719`. The valid marker at `t=720` applied and closed the shift.
- After a marker applied at `t=720`, INV-28 rejected a second marker at `t=720`. The ledger contained only the first marker.

Both regressions and all 32 fixtures passed with the Xcode interpreter.

## Phase 2A

Applied `observe` events store collection and known minutes on their observation records. Exits read observations visible at the candidate minute, with the latest known minute winning and later ledger order breaking ties. INV-33 checks pairing, integer type, and window. INV-34 checks collection time against the event and known times. INV-35 diagnoses an exit that would pass only if it counted a pending result. The new fixtures isolate these checks, with the specified INV-20 co-fire on INV-35.

Both care scenarios passed with zero rejections, zero misses, and peak occupancy of four. In `lab_normal`, episode 001 released at minute 30, all five arrivals were admitted and closed, and five doses were dispensed and administered. In `lab_delay`, episode 001 released at minute 120, holding its bed for 90 more minutes. At minute 100, all four beds were occupied and `pt.005` was refused with `no_bed`. Four episodes closed and four doses were dispensed and administered. Final `drug.trap` shelf and bedside were 1/0 and 2/0, respectively.

`lab_illegal` passed with seven rejections. `evt.lab.half`, `evt.lab.bool`, and `evt.lab.window` fired INV-33. `evt.lab.order` and `evt.lab.clock` fired INV-34. `evt.lab.float` fired INV-24 and INV-33. `evt.lab.early` fired INV-20 and INV-35. The legal continuation released and closed the episode at minute 40, and final `drug.trap` shelf and bedside were 5/0.

Where Phase 1 compatibility and visibility could overlap for a backward-time exit, §2.1 governs the candidate's integer timestamp and §3.1 limits the v1 reduction to valid file order. The Phase 1 fixture and scenario reports and rejection logs matched their captured bytes after removing the three new PASS lines. The sibling checks follow §7.2 and §7.3 directly, with delayed replay using the single-file baseline helper.
