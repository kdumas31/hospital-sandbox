"""Exercise the replay API and the command-line report."""
from copy import deepcopy
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

sys.dont_write_bytecode = True
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from check import (BED_IDS, BLOOD, CS, IDS, conservation_fails, cs_normal_passes, events_of,
                   load, normal_passes, replay, shared_lab_matches, shared_resource_matches)
from record_experiments import check_record_experiments, RECORD_FIXTURES, RECORD_SCENARIOS
from rxoptima_exports import check_rxoptima_exports, RX_FIXTURES


CS_REASONS = {
    "INV-43": "controlled waste requires a distinct available authorized witness",
    "INV-44": "controlled transfer or dose disposition breaks custody conservation",
    "INV-45": "controlled count lacks a valid witness or differs from the custody ledger",
}

SHIFT_IDS = IDS[:42] + IDS[45:48]
SHIFT_REASONS = {
    "INV-02": "timestamp is not an in-window integer in file order",
    "INV-28": "event follows the final shift_change at t=1440",
    "INV-46": "handoff does not cover each outgoing nurse and pharmacist exactly once",
    "INV-47": "responsibility is missing, duplicated, or assigned to an ineligible actor",
    "INV-48": "action violates the crew window or the handoff and close sequence",
}
DAY_P, DAY_F, A, B = ("actor.prescriber.01", "actor.pharmacist.01", "actor.nurse.01", "actor.nurse.02")
NIGHT_P, NIGHT_F, C, D = ("actor.prescriber.02", "actor.pharmacist.02", "actor.nurse.03", "actor.nurse.04")


def shift_rejection(index, event_id, t, *labels):
    return dict(index=index, event_id=event_id, t=t, invariant_ids=list(labels),
                reason="; ".join(label + ": " + SHIFT_REASONS[label] for label in labels))


def check_legacy_crew(state):
    assert state.roster == {} and state.handoff_applied is False
    assert state.bed_owners == state.dose_owners == state.order_owners == {}


def cs_rejection(index, event_id, t, label):
    return dict(index=index, event_id=event_id, t=t, invariant_ids=[label],
                reason=label + ": " + CS_REASONS[label])


def write_events(path, events):
    path.write_text("".join(json.dumps(event, separators=(",", ":")) + "\n" for event in events))
    return path


def cli(path, *options):
    return subprocess.run([sys.executable, "-B", str(ROOT / "check.py"), str(path), *map(str, options)],
                          capture_output=True)


def check_locked_stock(state):
    assert state.resources == {} and state.shelf.keys() == state.drugs.keys()
    assert state.vault == state.vault_opening == {}


def check_report_ids(stdout, labels):
    lines = stdout.splitlines()
    assert [line.split()[0].decode() for line in lines if line.startswith(b"INV-")] == list(labels)
    assert lines[len(labels)].startswith(b"REJECTIONS ")


def check_fixtures(work):
    fixtures = ROOT / "fixtures"
    new_reports = "".join(f"{label} PASS\n" for label in IDS[39:42]).encode()
    staged = work / "fixture_runs"
    staged.mkdir()
    assert {path.name for path in fixtures.iterdir() if path.is_file()} == {
        f"{invariant}-opening.json" if invariant == "INV-23" else f"{invariant}.jsonl"
        for invariant in IDS
    } | {"INV-38-opening.json", "place_opening.json", "resource_opening.json", "cs_opening.json", "shift_opening.json"} | RECORD_FIXTURES | RX_FIXTURES
    for fixture, scenario in (("place_opening.json", "place_opening.json"),
                              ("INV-38-opening.json", "place_opening_illegal.json"),
                              ("resource_opening.json", "resource_opening.json"),
                              ("cs_opening.json", "cs_opening.json"), ("shift_opening.json", "shift_opening.json")):
        assert json.loads((fixtures / fixture).read_text()) == json.loads((ROOT / "scenarios" / scenario).read_text())
    for invariant in IDS:
        if invariant == "INV-23":
            # A bad opening must terminate before trying to read the event file.
            run = cli(work / "absent.jsonl", "--opening", fixtures / "INV-23-opening.json")
            assert run.returncode == 1 and run.stdout == b"INV-23 FAIL\n"
            assert run.stderr == b"" and not (work / "rejections.jsonl").exists()
            continue
        path = fixtures / f"{invariant}.jsonl"
        opening = {"INV-37": "place_opening.json", "INV-38": "INV-38-opening.json",
                   "INV-39": "place_opening.json", "INV-40": "resource_opening.json",
                   "INV-42": "resource_opening.json"}.get(invariant)
        if invariant in IDS[42:45]:
            opening = "cs_opening.json"
        elif invariant in IDS[45:48]:
            opening = "shift_opening.json"
        opening_path = fixtures / opening if opening else ROOT / "opening.json"
        formulary = ROOT / ("scenarios/cs_formulary.json" if invariant in IDS[42:45] else "formulary.json")
        result = replay(path, opening_path, formulary)
        plants = [(i, event) for i, event in enumerate(result.lines) if "expect_reject" in event]
        assert len(plants) == len(result.rejections) == 1, invariant
        (index, plant), = plants
        assert index == len(result.lines) - 1 and plant["expect_reject"] == invariant
        rejection, = result.rejections
        if invariant in IDS[:39]:
            check_locked_stock(result.state)
            assert not set(rejection["invariant_ids"]).intersection(IDS[39:]), invariant
        assert rejection["index"] == index and rejection["event_id"] == plant["event_id"], invariant
        assert invariant in rejection["invariant_ids"], invariant
        assert result.state.ledger == result.lines[:index], invariant
        copied = staged / path.name
        copied.write_bytes(path.read_bytes())
        run = cli(copied, "--opening", opening_path, "--formulary", formulary)
        assert run.returncode == 1 and run.stderr == b""
        if invariant in IDS[45:48]:
            check_shift_fixture(copied, opening_path, result, run, invariant)
        else:
            check_report_ids(run.stdout, IDS[:45] if invariant in IDS[42:45] else IDS[:42])
            check_legacy_crew(result.state)
        if invariant in IDS[:42]:
            assert result.state.vault == result.state.vault_opening == {}
        elif invariant in IDS[42:45]:
            assert index == 0 and rejection == cs_rejection(0, "evt.fx." + invariant[-2:], 0, invariant)
            assert result.state == load(opening_path, formulary)
            repair = plant.copy()
            del repair["expect_reject"]
            fixes = {"INV-43": dict(witness_actor_id="actor.nurse.02"), "INV-44": dict(qty=3),
                     "INV-45": dict(counted_qty=3)}
            repair.update(fixes[invariant])
            fixed = replay(write_events(copied, [repair]), opening_path, formulary)
            assert not fixed.rejections and fixed.state.ledger == [repair]
            vault, adc, moved = {"INV-43": (3, 0, {"waste_shelf": 1}), "INV-44": (0, 4, {"vault_to_adc": 3}),
                                 "INV-45": (3, 1, {})}[invariant]
            assert (fixed.state.vault[CS], fixed.state.shelf[CS], fixed.state.movements[CS]) == (vault, adc, moved)
            actors = [repair["actor_id"]] + ([repair["witness_actor_id"]] if "witness_actor_id" in repair else [])
            assert fixed.state.intervals == {actor: [(0, 5)] for actor in actors}
            check_cs_conservation(fixed.state)
        exact = {"INV-33": ["INV-33"], "INV-34": ["INV-34"], "INV-35": ["INV-20", "INV-35"]}
        exact.update({label: [label] for label in IDS[35:]})
        exact["INV-41"] = ["INV-29", "INV-41"]
        if invariant in exact:
            assert rejection["invariant_ids"] == exact[invariant], invariant
        else:
            assert not set(rejection["invariant_ids"]).intersection(IDS[32:]), invariant
        if invariant in IDS[35:39]:
            copied = work / path.name
            copied.write_bytes(path.read_bytes())
            options = ("--opening", fixtures / opening) if opening else ()
            run = cli(copied, *options)
            assert run.returncode == 1 and run.stderr == b""
            assert new_reports + b"REJECTIONS 1\n" in run.stdout


def smoke_and_scenarios(work):
    for source in sorted((ROOT / "scenarios").glob("*.jsonl")):
        if source.name in RECORD_SCENARIOS:
            continue
        if source.name != "rejections.jsonl":
            (work / source.name).write_bytes(source.read_bytes())
    smoke = work / "smoke.jsonl"
    first = cli(smoke)
    log = work / "rejections.jsonl"
    first_log = log.read_bytes()
    second = cli(smoke)
    assert first.returncode == second.returncode == 0
    assert first.stdout == second.stdout and first.stderr == second.stderr == b""
    assert first_log == log.read_bytes() == b""
    assert b"REJECTIONS 0\n" in first.stdout and b"SCENARIO" not in first.stdout
    assert replay(smoke).state == replay(smoke).state
    for name in ("normal", "stress", "illegal"):
        path = work / f"{name}.jsonl"
        run = cli(path)
        assert run.returncode == 0 and run.stderr == b"" and f"SCENARIO {name.upper()} PASS\n".encode() in run.stdout
        assert log.read_bytes() == b"".join(
            (json.dumps(row, separators=(",", ":")) + "\n").encode() for row in replay(path).rejections
        )
    normal = replay(work / "normal.jsonl").state
    stress = replay(work / "stress.jsonl").state
    # Compare every care event before Normal fills the slot that Stress misses.
    miss, = stress.misses.values()
    normal_dispense = next(e for e in events_of(normal, "dispense")
                           if (e["order_id"], e["slot_id"]) == (miss["order_id"], miss["slot_id"]))
    assert normal_dispense["drug_id"] == "drug.short"

    def shared_prefix(state):
        return [{k: v for k, v in e.items() if k != "event_id"} for e in state.ledger
                if e["event_type"] != "restock" and e["t"] < normal_dispense["t"]]

    assert shared_prefix(normal) == shared_prefix(stress)
    assert stress.opening["drug.short"] == sum(e["qty"] for e in events_of(stress, "dispense")
                                              if e["drug_id"] == "drug.short" and e["t"] < miss["t"])
    illegal = replay(work / "illegal.jsonl")
    pruned = write_events(work / "pruned.jsonl", [e for e in illegal.lines if "expect_reject" not in e])
    clean = replay(pruned)
    assert not clean.rejections and clean.state == illegal.state
    return replay(smoke).lines


def check_inv02_max_accepted_t(work, smoke):
    admit = dict(smoke[0], t=100)
    other = dict(admit, event_id="evt.other", patient_id="pt.other",
                 episode_id="episode.other", bed_id="bed.ms.02")
    path = work / "max-accepted-time.jsonl"
    result = replay(write_events(path, [
        admit, dict(other, t=10, event_id="evt.backward"), dict(other, t=20),
    ]))
    assert [(r["t"], r["invariant_ids"]) for r in result.rejections] == [
        (10, ["INV-02"]), (20, ["INV-02"]),
    ]
    assert result.state.ledger == [admit]
    assert result.state.peak == 1 and result.state.beds[other["bed_id"]] is None
    assert result.state.beds[admit["bed_id"]] == admit["episode_id"]

    later = dict(other, t=120)
    result = replay(write_events(path, [
        admit, dict(other, t=9999, event_id="evt.out-of-range"), later,
    ]))
    rejection, = result.rejections
    assert rejection["t"] == 9999 and rejection["invariant_ids"] == ["INV-02"]
    assert result.state.ledger == [admit, later]
    assert result.state.peak == 2 and result.state.beds[later["bed_id"]] == later["episode_id"]


def check_mutations(work, smoke):
    admit, order, verify, dispense, administer, observe, release, close, shift = smoke
    other = dict(admit, event_id="evt.other", patient_id="pt.other", episode_id="episode.other",
                 bed_id="bed.ms.02")
    short_order = dict(order, drug_id="drug.short", slots=order["slots"] + [{"slot_id": "slot.02", "due_t": 31}])
    short_dispense = dict(dispense, drug_id="drug.short")
    cases = (
        ("INV-04", [admit, dict(other, bed_id=admit["bed_id"])]),
        ("INV-14", [admit, short_order, verify, short_dispense,
                    dict(short_dispense, t=15, event_id="evt.overdraw", dose_id="dose.extra", slot_id="slot.02")]),
        ("INV-10", [admit, other, order, verify, dispense, dict(administer, patient_id=other["patient_id"])]),
        ("INV-19", smoke[:6] + [close]),
        ("INV-18", smoke[:5] + [dict(administer, t=30, event_id="evt.redose")]),
        ("INV-20", smoke[:4] + [dict(release, t=15)]),
    )
    for invariant, events in cases:
        path = write_events(work / "mutation.jsonl", events)
        result = replay(path)
        rejection, = result.rejections
        assert invariant in rejection["invariant_ids"] and rejection["event_id"] == events[-1]["event_id"]
        assert cli(path).returncode == 1

    # A malformed timestamp does not advance the applied-event cursor.
    malformed = dict(admit, event_id="evt.badtime", t=True)
    path = write_events(work / "bad-time.jsonl", [malformed, *smoke])
    result = replay(path)
    rejection, = result.rejections
    assert rejection["t"] is None and "INV-02" in rejection["invariant_ids"]
    assert result.state.ledger == smoke

    # Rejecting an admit at t=100 leaves t=0 available to the smoke events.
    rejected = dict(admit, t=100, event_id="evt.rejected", problem="")
    path = write_events(work / "file-time.jsonl", [rejected, *smoke])
    result = replay(path)
    rejection, = result.rejections
    assert rejection["invariant_ids"] == ["INV-06"]
    assert result.state.ledger == smoke

    # Restock omission and order changes cannot pass as the bundled counterfactual.
    normal = work / "normal.jsonl"
    stress = work / "stress.jsonl"
    stress_result = replay(stress)
    orders = events_of(stress_result.state, "order")
    modified = dict(orders[0], slots=[dict(orders[0]["slots"][0], due_t=31)])
    path = write_events(stress, [modified if e == orders[0] else e for e in stress_result.lines])
    assert not replay(path).rejections
    assert cli(path).returncode == 1
    assert cli(normal).returncode == 1
    write_events(stress, stress_result.lines)

    # JSON booleans and integers are distinct in otherwise legal arrivals.
    normal_lines = replay(normal).lines
    write_events(normal, [dict(e, baseline={"x": True}) if i == 0 else e
                          for i, e in enumerate(normal_lines)])
    write_events(stress, [dict(e, baseline={"x": 1}) if i == 0 else e
                          for i, e in enumerate(stress_result.lines)])
    assert not replay(normal).rejections and not replay(stress).rejections
    assert cli(normal).returncode == cli(stress).returncode == 1

    write_events(normal, normal_lines[:-1])
    write_events(stress, stress_result.lines)
    assert not replay(normal).rejections and cli(stress).returncode == 1
    normal.unlink()
    assert cli(stress).returncode == 1


def check_review_regressions(work, smoke):
    admit, order, verify, dispense, administer, observe, release, _, shift = smoke
    path = work / "review.jsonl"

    def check_one(events, *expected):
        result = replay(write_events(path, events))
        rejection, = result.rejections
        assert rejection["index"] == len(events) - 1
        assert rejection["invariant_ids"] == list(expected)
        assert result.state.ledger == events[:-1]

    hold = dict(verify, event_type="hold", duration_min=0, reason="review")
    discontinue = dict(hold, event_id="evt.discontinue", event_type="discontinue")
    for transition in (verify, hold):
        check_one([admit, order, transition, discontinue], "INV-07", "INV-26")
    assert not replay(write_events(path, [admit, order, discontinue])).rejections

    for transition in (verify, hold, discontinue):
        check_one([admit, order, dict(transition, patient_id="pt.other")], "INV-24")
    check_one([admit, dict(admit, event_id="evt.reuse", patient_id="pt.other",
                           bed_id="bed.ms.02")], "INV-01")
    check_one([dict(shift, t=719)], "INV-02")
    second_shift = dict(shift, event_id="evt.second")
    result = replay(write_events(path, [dict(shift, t=719), second_shift]))
    rejection, = result.rejections
    assert rejection["index"] == 0
    assert rejection["invariant_ids"] == ["INV-02"]
    assert result.state.shift_closed
    assert result.state.ledger == [second_shift]
    check_one([shift, second_shift], "INV-28")

    other = dict(admit, event_id="evt.other", patient_id="pt.other",
                 episode_id="episode.other", bed_id="bed.ms.02")
    miss = dict(event_id="evt.miss", event_type="miss", t=15, duration_min=0,
                actor_id=administer["actor_id"], order_id=order["order_id"],
                patient_id=other["patient_id"], episode_id=other["episode_id"],
                slot_id=dispense["slot_id"])
    check_one([admit, other, order, verify, miss], "INV-01")
    for invalid_id in ([], {}):
        check_one([admit, order, verify, dict(dispense, slot_id=invalid_id)], "INV-24", "INV-29")
    check_one(smoke[:4] + [dict(administer, dose=True)], "INV-10", "INV-24")

    # The latest applied observation at t=40 allows release after an unstable observation at t=20.
    unstable = dict(observe, stable=False, event_id="evt.unstable", observation_id="obs.unstable")
    events = [*smoke[:5], dict(unstable, t=20), dict(observe, t=40), dict(release, t=40)]
    result = replay(write_events(path, events))
    assert not result.rejections and result.state.ledger == events
    assert result.state.episodes[admit["episode_id"]]["state"] == "bed_released"
    check_one(smoke[:6] + [unstable, release], "INV-20")

    second_dispense = dict(dispense, t=15, event_id="evt.dispense.second",
                           slot_id="slot.02", dose_id="dose.002")
    second_admin = dict(administer, t=20, event_id="evt.admin.second",
                        slot_id="slot.02", dose_id="dose.002")
    prefix = [admit, dict(order, slots=order["slots"] + [{"slot_id": "slot.02", "due_t": 30}]),
              verify, dispense, second_dispense, dict(administer, t=20)]
    check_one(prefix + [second_admin], "INV-08")
    overlapping = prefix + [dict(second_admin, actor_id="actor.nurse.02")]
    result = replay(write_events(path, overlapping))
    assert not result.rejections and result.state.ledger == overlapping


def check_two_slot_exit(work, smoke):
    admit, order, verify, dispense, administer, observe, release, _, _ = smoke
    admit = dict(admit, exit_predicate=dict(admit["exit_predicate"], required_slot_count=2))
    second = dict(slot_id="slot.02", due_t=45)
    order = dict(order, slots=[*order["slots"], second])
    first_slot = [admit, order, verify, dispense, administer, observe]
    path = work / "two_slot_exit.jsonl"
    result = replay(write_events(path, first_slot + [release]))
    rejection, = result.rejections
    assert rejection["event_id"] == release["event_id"] and rejection["invariant_ids"] == ["INV-20"]
    assert result.state.ledger == first_slot and result.state.resolved(admit["episode_id"])

    binding = dict(slot_id=second["slot_id"], dose_id="dose.002")
    both_slots = first_slot + [dict(dispense, **binding, event_id="evt.dispense.second", t=30),
                               dict(administer, **binding, event_id="evt.admin.second", t=35),
                               dict(release, t=50)]
    result = replay(write_events(path, both_slots))
    assert not result.rejections and result.state.ledger == both_slots
    assert result.state.episodes[admit["episode_id"]]["state"] == "bed_released"


def check_cli_hardening(work, smoke):
    path = write_events(work / "surrogate.jsonl", [dict(smoke[0], event_id="\ud800"), *smoke])
    result = replay(path)
    rejection, = result.rejections
    assert rejection["event_id"] == "\ud800" and rejection["invariant_ids"] == ["INV-22"]
    assert result.state.ledger == smoke
    run = cli(path)
    assert run.returncode == 1 and run.stderr == b""
    assert b"INV-22 FAIL \\ud800\n" in run.stdout
    assert b"REJECTIONS 1\n" in run.stdout and run.stdout.endswith(b"REFUSALS 0\n")
    assert (work / "rejections.jsonl").read_bytes() == (
        json.dumps(rejection, separators=(",", ":")) + "\n").encode()

    for name in ("opening", "formulary"):
        original = (ROOT / f"{name}.json").read_bytes()
        for alias in ("same path", "symlink", "hardlink"):
            with tempfile.TemporaryDirectory(dir=work) as directory:
                folder = Path(directory)
                events = write_events(folder / "smoke.jsonl", smoke)
                log = folder / "rejections.jsonl"
                source = log if alias == "same path" else folder / f"{name}.json"
                source.write_bytes(original)
                if alias == "symlink":
                    log.symlink_to(source)
                if alias == "hardlink":
                    os.link(source, log)
                run = cli(events, f"--{name}", source)
                assert run.returncode == 2 and run.stdout == b"", (name, alias, run)
                assert b"the input would overwrite the rejection log" in run.stderr
                assert source.read_bytes() == log.read_bytes() == original

    for sibling in ("resource_opening_stress.json", "resource_stress.jsonl"):
        for link in ("symlink", "hardlink"):
            with tempfile.TemporaryDirectory(dir=work) as directory:
                folder = Path(directory)
                for name in ("resource_normal.jsonl", "resource_stress.jsonl",
                             "resource_opening.json", "resource_opening_stress.json"):
                    (folder / name).write_bytes((ROOT / "scenarios" / name).read_bytes())
                events = folder / "resource_normal.jsonl"
                source, log = folder / sibling, folder / "rejections.jsonl"
                original = source.read_bytes()
                if link == "symlink":
                    log.symlink_to(source)
                else:
                    os.link(source, log)
                run = cli(events, "--opening", folder / "resource_opening.json")
                assert run.returncode == 2 and run.stdout == b""
                assert b"the input would overwrite the rejection log" in run.stderr
                assert source.read_bytes() == log.read_bytes() == original


def check_conservation(work, smoke):
    admit, order, verify, dispense, administer, _, _, _, _ = smoke
    restock = dict(event_id="evt.stock", event_type="restock", t=0, duration_min=0,
                   actor_id=verify["actor_id"], drug_id=order["drug_id"], qty=4)
    opening = json.loads((ROOT / "opening.json").read_text())
    next(row for row in opening["shelf"] if row["drug_id"] == order["drug_id"])["qty"] = 10
    opening["restock_schedule"] = [{k: restock[k] for k in ("t", "drug_id", "qty")}]
    opening_path = work / "opening.json"
    opening_path.write_text(json.dumps(opening))
    order = dict(order, slots=[{"slot_id": f"slot.{i}", "due_t": 50} for i in range(6)])
    dispenses = [dict(dispense, slot_id=f"slot.{i}", dose_id=f"dose.{i}", event_id=f"evt.dispense.{i}",
                      t=10 + 5*i) for i in range(6)]
    administrations = [dict(administer, slot_id=f"slot.{i}", dose_id=f"dose.{i}",
                            event_id=f"evt.administer.{i}", t=40 + 15*i) for i in range(4)]
    fields = "drug_id patient_id episode_id bed_id qty".split()
    custody = {k: dispense[k] for k in fields}
    waste = dict(custody, event_id="evt.waste", event_type="waste_bedside", t=100,
                 dose_id="dose.4", actor_id=administer["actor_id"], duration_min=5)
    returned = dict(custody, event_id="evt.return", event_type="return", t=105,
                    dose_id="dose.5", actor_id=verify["actor_id"], duration_min=5)
    shelf_waste = dict(restock, event_id="evt.shelf.waste", event_type="waste_shelf", t=110,
                       qty=2, duration_min=5)
    applied = [admit, order, verify]
    path = work / "trace.jsonl"
    steps = [([restock], 14, 0), (dispenses, 8, 6), (administrations, 8, 2),
             ([waste], 8, 1), ([returned], 9, 0), ([shelf_waste], 7, 0)]
    for events, shelf, bedside in steps:
        applied.extend(events)
        result = replay(write_events(path, applied), opening_path)
        assert not result.rejections
        drug = order["drug_id"]
        assert (result.state.shelf[drug], result.state.bedside(drug)) == (shelf, bedside)
    assert result.state.doses["dose.0"]["late"] is False
    assert result.state.doses["dose.1"]["late"] is True


def check_phase1_compatibility(work):
    new_reports = "".join(f"{label} PASS\n" for label in IDS[32:42]).encode()
    # Hash the ordered Phase 1 stdout and rejection-log bytes captured before Phase 2A.
    groups = (
        (sorted(work / f"{name}.jsonl" for name in ("normal", "stress", "illegal", "smoke")),
         "7d7c2635e3a5744e781cc5fdbb40e0075ea0bdb32adadb7e4da63cc770732b48"),
        ([ROOT / "fixtures" / f"{invariant}.jsonl" for invariant in IDS[:32] if invariant != "INV-23"],
         "4595ce0bc3e0c369009ab4c6565ad5604e35ade4416e84afbe2c093a2e9fc93e"),
    )
    for sources, expected in groups:
        digest = hashlib.sha256()
        for source in sources:
            path = work / source.name
            if source != path:
                path.write_bytes(source.read_bytes())
            run = cli(path)
            check_report_ids(run.stdout, IDS[:42])
            assert run.stderr == b"" and new_reports + b"REJECTIONS " in run.stdout, path
            digest.update(run.stdout.replace(new_reports, b"") + (work / "rejections.jsonl").read_bytes())
            result = replay(path)
            check_locked_stock(result.state)
            rejected = {row["index"] for row in result.rejections}
            assert all(not set(row["invariant_ids"]).intersection(IDS[32:]) for row in result.rejections)
            assert result.state.ledger == [event for i, event in enumerate(result.lines) if i not in rejected]
        assert digest.hexdigest() == expected


def check_lab_scenarios(work):
    log = work / "rejections.jsonl"
    for name, count, peak, refusals, rejections in (
        ("lab_normal", 5, 4, "0", 0),
        ("lab_delay", 4, 4, "1 pt.005=no_bed", 0),
        ("lab_illegal", 1, 1, "0", 7),
    ):
        path = work / f"{name}.jsonl"
        first = cli(path)
        first_log = log.read_bytes()
        second = cli(path)
        assert first.returncode == second.returncode == 0, (name, first.stdout, first.stderr)
        assert first.stdout == second.stdout and first.stderr == second.stderr == b""
        assert first_log == log.read_bytes() and len(first_log.splitlines()) == rejections
        tail = (
            f"REJECTIONS {rejections}\nSCENARIO {name.upper()} PASS\n"
            f"PEAK OCCUPIED BEDS {peak}\n"
            "FINAL BEDS bed.ms.01=empty bed.ms.02=empty bed.ms.03=empty bed.ms.04=empty\n"
            f"EPISODES open=0 bed_released=0 closed={count}\n"
            "STOCK drug.premix shelf=1 bedside=0\nSTOCK drug.short shelf=1 bedside=0\n"
            f"STOCK drug.trap shelf={6 - count} bedside=0\nMISSES 0\nREFUSALS {refusals}\n"
        )
        assert first.stdout.endswith(tail.encode())
        result = replay(path)
        assert [json.loads(line) for line in first_log.splitlines()] == result.rejections
        state = result.state
        for drug, opening in state.opening.items():
            moved = state.movements[drug]
            assert moved == ({"dispense": count, "administer": count} if drug == "drug.trap" else {})
            shelf, bedside = state.shelf[drug], state.bedside(drug)
            supply = opening + moved["restock"]
            assert min(shelf, bedside) >= 0
            assert shelf == supply - moved["dispense"] + moved["return"] - moved["waste_shelf"]
            assert bedside == moved["dispense"] - moved["administer"] - moved["waste_bedside"] - moved["return"]
            assert shelf + bedside == supply - moved["administer"] - moved["waste_shelf"] - moved["waste_bedside"]
        if name == "lab_illegal":
            pruned = write_events(work / "lab_pruned.jsonl",
                                  [event for event in result.lines if "expect_reject" not in event])
            clean = replay(pruned)
            assert not clean.rejections and clean.state == state

    normal, delay = work / "lab_normal.jsonl", work / "lab_delay.jsonl"
    normal_bytes = normal.read_bytes()
    normal_state = replay(normal).state
    delay_bytes = delay.read_bytes()

    def fails(path):
        run = cli(path)
        assert run.returncode == 1 and run.stderr == b""
        assert f"REJECTIONS 0\nSCENARIO {path.stem.upper()} FAIL\n".encode() in run.stdout

    normal.unlink()
    fails(delay)
    normal.write_bytes(normal_bytes)
    delayed_events = replay(delay).lines
    next(e for e in delayed_events if e["event_id"] == "evt.005")["t"] = 101
    write_events(delay, sorted(delayed_events, key=lambda e: e["t"]))
    fails(delay)
    assert cli(normal).returncode == 0
    delay.write_bytes(delay_bytes)
    delayed_events = replay(delay).lines
    order = next(event for event in delayed_events if event["event_type"] == "order")
    order["slots"][0]["due_t"] += 1
    write_events(delay, delayed_events)
    fails(normal)
    fails(delay)
    delay.write_bytes(delay_bytes)
    delayed_events = replay(delay).lines
    next(event for event in delayed_events if event.get("observation_id") == "obs.001")["known_t"] = 30
    write_events(delay, delayed_events)
    changed = replay(delay)
    assert not changed.rejections and not shared_lab_matches(normal_state, changed.state)
    fails(normal)
    fails(delay)
    delay.unlink()
    assert cli(normal).returncode == 0
    delay.write_bytes(delay_bytes)


def check_lab_visibility(work):
    fixture = replay(ROOT / "fixtures" / "INV-35.jsonl").lines
    prefix, template = fixture[:5], fixture[5]
    release = {k: v for k, v in fixture[6].items() if k != "expect_reject"}
    close = {k: v for k, v in release.items() if k != "bed_id"}
    close["event_type"] = "close_episode"
    episode_id, bed_id = release["episode_id"], release["bed_id"]
    observe = {k: v for k, v in template.items() if k not in ("collection_t", "known_t")}

    def lab(t, known, stable=True, identifier="001"):
        return dict(observe, t=t, collection_t=t, known_t=known, stable=stable,
                    event_id=f"evt.obs.{identifier}", observation_id=f"obs.{identifier}")

    def run(events, ids=None, status="open", setup=prefix):
        result = replay(write_events(work / "visibility.jsonl", setup + events))
        assert [row["invariant_ids"] for row in result.rejections] == ([] if ids is None else [ids]), events
        state = result.state
        check_locked_stock(state)
        assert state.episodes[episode_id]["state"] == status
        assert state.beds[bed_id] == (episode_id if status == "open" else None)
        return state

    pending = lab(30, 40)
    hidden = run([pending])
    assert hidden.observations["obs.001"]["known_t"] == 40 and hidden.ledger[-1] == pending
    assert not hidden.exit_met(hidden.episodes[episode_id], 39)
    assert hidden.exit_met(hidden.episodes[episode_id], 40)
    early = run([pending, dict(release, t=39)], ["INV-20", "INV-35"])
    assert early.observations == hidden.observations
    run([pending, dict(release, t=40)], status="bed_released")
    run([pending, close], ["INV-19", "INV-35"])
    run([pending, dict(release, t=True)], ["INV-02", "INV-24"])
    later = lab(50, 50, False, "later")
    # At the backward candidate time only the earlier stable observation was visible.
    run([pending, later, dict(release, t=45)], ["INV-02"])
    no_observation = run([])
    assert run([release], ["INV-20"]) == no_observation

    recovered = dict(observe, observation_id="obs.bad", event_id="evt.retry")
    bad = dict(recovered, collection_t=30, event_id="evt.bad")
    assert not run([bad], ["INV-33"]).observations
    repeat_id = dict(recovered, event_id=bad["event_id"])
    result = replay(write_events(work / "visibility.jsonl", prefix + [bad, repeat_id, recovered]))
    assert [(r["index"], r["invariant_ids"]) for r in result.rejections] == [
        (len(prefix), ["INV-33"]), (len(prefix) + 1, ["INV-22"])]
    assert result.state.ledger == prefix + [recovered]
    assert result.state.observations.keys() == {recovered["observation_id"]}
    retried = run([bad, recovered, release], ["INV-33"], "bed_released")
    assert retried.observations["obs.bad"]["known_t"] == 30
    assert run([bad, dict(recovered, t=29)], ["INV-33"]).observations["obs.bad"]["known_t"] == 29
    for event in (observe, lab(30, 30)):
        state = run([event, release], status="bed_released")
        episode = state.episodes[episode_id]
        assert state.exit_met(episode, 30) and not state.exit_met(episode, 29)
        assert state.ledger[-2] == event
    for first, second, t, ids in (
        (lab(30, 40, False), lab(31, 40, True, "002"), 40, None),
        (lab(30, 40, True), lab(31, 40, False, "002"), 40, ["INV-20"]),
        (lab(30, 50, False), lab(31, 40, True, "002"), 50, ["INV-20"]),
        (lab(30, 40, False), lab(31, 50, True, "002"), 45, ["INV-20", "INV-35"]),
        (lab(30, 40, False), lab(31, 50, True, "002"), 50, None),
        (lab(30, 30, True), lab(31, 50, False, "002"), 40, None),
    ):
        run([first, second, dict(release, t=t)], ids, "open" if ids else "bed_released")
    run([dict(prefix[3], collection_t=10, known_t=10)], ["INV-24"], setup=prefix[:3])
    run([lab(30, -1)], ["INV-33", "INV-34"])
    for known in (True, None, "40", 720, 721):
        run([lab(30, known)], ["INV-33"])
    run([lab(30, 30.0)], ["INV-24", "INV-33"])
    run([lab(30, 719), dict(release, t=719)], status="bed_released")
    run([dict(pending, actor_id="actor.pharmacist.01")], ["INV-07"])


def check_phase2a_compatibility(work):
    new_reports = "".join(f"{label} PASS\n" for label in IDS[35:42]).encode()
    digest = hashlib.sha256()
    fixtures = [ROOT / "fixtures" / f"{label}.jsonl" for label in IDS[32:35]]
    for source in sorted(work.glob("lab_*.jsonl")) + fixtures:
        # The lab tests also write a pruned copy and a visibility test trace.
        if source.parent == work and not (ROOT / "scenarios" / source.name).is_file():
            continue
        path = work / source.name
        if path != source:
            path.write_bytes(source.read_bytes())
        run = cli(path)
        check_report_ids(run.stdout, IDS[:42])
        assert run.stderr == b"" and new_reports + b"REJECTIONS " in run.stdout
        digest.update(run.stdout.replace(new_reports, b"") + (work / "rejections.jsonl").read_bytes())
        result = replay(path)
        check_locked_stock(result.state)
        rejected = {row["index"] for row in result.rejections}
        assert all(not set(row["invariant_ids"]).intersection(IDS[35:]) for row in result.rejections)
        assert result.state.ledger == [e for i, e in enumerate(result.lines) if i not in rejected]
    assert digest.hexdigest() == "b1de71bcaa17eeb5c0d2710fbe75a1662443484b934362baf42c0793fe083706"


def check_place_conservation(state):
    occupied = {bed: episode for bed, episode in state.beds.items() if episode is not None}
    open_episodes = {key: ep["bed_id"] for key, ep in state.episodes.items() if ep["state"] == "open"}
    assert len(occupied) == len(open_episodes)
    assert all(open_episodes[episode] == bed and state.in_service[bed] for bed, episode in occupied.items())
    assert len({ep["patient_id"] for ep in state.episodes.values()}) == len(state.episodes)
    for drug, opening in state.opening.items():
        moved = state.movements[drug]
        shelf, bedside = state.shelf[drug], state.bedside(drug)
        supply = opening + moved["restock"]
        assert min(shelf, bedside) >= 0
        assert shelf == supply - moved["dispense"] + moved["return"] - moved["waste_shelf"]
        assert bedside == moved["dispense"] - moved["administer"] - moved["waste_bedside"] - moved["return"]
        assert shelf + bedside == supply - moved["administer"] - moved["waste_shelf"] - moved["waste_bedside"]


def check_place_scenarios(work):
    sources = ROOT / "scenarios"
    paths = {name: work / f"place_{name}.jsonl" for name in ("normal", "stress", "illegal")}
    openings = {name: work / f"place_opening{suffix}.json"
                for name, suffix in (("normal", ""), ("stress", "_stress"), ("illegal", "_illegal"))}
    for path in openings.values():
        path.write_bytes((sources / path.name).read_bytes())
    log = work / "rejections.jsonl"
    for name, count, refusals, rejections in (
        ("normal", 3, "0", 0), ("stress", 2, "1 pt.001=no_bed", 0), ("illegal", 1, "0", 4),
    ):
        path, opening = paths[name], openings[name]
        first = cli(path, "--opening", opening)
        first_log = log.read_bytes()
        second = cli(path, "--opening", opening)
        assert first.returncode == second.returncode == 0, (name, first.stdout, first.stderr)
        assert first.stdout == second.stdout and first.stderr == second.stderr == b""
        assert first_log == log.read_bytes() and len(first_log.splitlines()) == rejections
        beds = BED_IDS + (("bed.icu.01", "bed.icu.02") if name == "illegal" else ("bed.icu.01",))
        tail = (
            f"REJECTIONS {rejections}\nSCENARIO PLACE_{name.upper()} PASS\n"
            f"PEAK OCCUPIED BEDS {count}\n"
            + "FINAL BEDS " + " ".join(f"{bed}=empty" for bed in beds) + "\n"
            f"EPISODES open=0 bed_released=0 closed={count}\n"
            "STOCK drug.premix shelf=1 bedside=0\nSTOCK drug.short shelf=1 bedside=0\n"
            f"STOCK drug.trap shelf={6 - count} bedside=0\nMISSES 0\nREFUSALS {refusals}\n"
        )
        assert first.stdout.endswith(tail.encode())
        result = replay(path, opening)
        state = result.state
        check_locked_stock(state)
        check_report_ids(first.stdout, IDS[:42])
        assert b"INV-40 PASS\nINV-41 PASS\nINV-42 PASS\nREJECTIONS " in first.stdout
        assert all(not set(row["invariant_ids"]).intersection(IDS[39:]) for row in result.rejections)
        assert tuple(state.beds) == beds
        assert [json.loads(line) for line in first_log.splitlines()] == result.rejections
        assert state.ledger == [e for e in result.lines if "expect_reject" not in e]
        for drug, totals in state.movements.items():
            assert totals == ({"dispense": count, "administer": count} if drug == "drug.trap" else {})
        for length in range(1, len(state.ledger) + 1):
            trace = replay(write_events(work / "place_trace.jsonl", state.ledger[:length]), opening)
            assert not trace.rejections
            check_place_conservation(trace.state)
            if name == "stress":
                assert trace.state.beds["bed.icu.01"] is None
        if name == "illegal":
            assert [(row["index"], row["event_id"], row["t"], row["invariant_ids"], row["reason"])
                    for row in result.rejections] == [
                (0, "evt.place.flag", 0, ["INV-36"], "INV-36: watch flag is not a boolean"),
                (1, "evt.place.wrong", 0, ["INV-37"], "INV-37: bed place_type does not match the required watch"),
                (2, "evt.place.down", 0, ["INV-38"], "INV-38: admit names a bed that is out of service"),
                (5, "evt.place.stay", 0, ["INV-39"],
                 "INV-39: transfer admit is not an open med-surg episode moving to icu after an unstable observation"),
            ]
            pruned = write_events(work / "place_pruned.jsonl",
                                  [e for e in result.lines if "expect_reject" not in e])
            clean = replay(pruned, opening)
            assert not clean.rejections and clean.state == state
            assert (state.shelf["drug.trap"], state.bedside("drug.trap")) == (5, 0)

    normal, stress = paths["normal"], paths["stress"]
    normal_bytes, stress_bytes = normal.read_bytes(), stress.read_bytes()

    def fails(name, opening=None, rejections=0):
        run = cli(paths[name], "--opening", opening or openings[name])
        assert run.returncode == 1 and run.stderr == b""
        assert f"REJECTIONS {rejections}\nSCENARIO PLACE_{name.upper()} FAIL\n".encode() in run.stdout

    normal.unlink()
    fails("stress")
    normal.write_bytes(normal_bytes)
    sibling_opening = openings["stress"]
    opening_bytes = sibling_opening.read_bytes()
    sibling_opening.unlink()
    fails("normal")
    sibling_opening.write_text("{}")
    fails("normal")
    sibling_opening.write_bytes(opening_bytes)
    changed = replay(stress, openings["stress"]).lines
    next(e for e in changed if e["event_type"] == "order")["slots"][0]["due_t"] += 1
    write_events(stress, changed)
    fails("normal")
    fails("stress")
    stress.write_bytes(stress_bytes)
    changed = [e for e in replay(normal, openings["normal"]).lines if e["event_id"] != "evt.023"]
    next(e for e in changed if e["event_id"] == "evt.025")["bed_id"] = "bed.ms.02"
    write_events(normal, changed)
    fails("normal")
    fails("stress")
    normal.write_bytes(normal_bytes)
    fails("stress", openings["normal"], rejections=1)
    result = replay(stress, openings["normal"])
    refusal, = result.rejections
    assert refusal["index"] == 0 and refusal["invariant_ids"] == ["INV-06"]
    assert result.state.patients.keys() == {"pt.002", "pt.003"}
    assert any(row["event_id"] == "evt.001" and "INV-29" in row["invariant_ids"]
               for row in replay(normal).rejections)

    return openings


def check_place_openings(work, openings):
    opening = json.loads(openings["normal"].read_text())
    v1 = json.loads((ROOT / "opening.json").read_text())
    assert {key: value for key, value in opening.items() if key != "beds"} == {
        key: value for key, value in v1.items() if key != "beds"
    }
    stress = deepcopy(opening)
    stress["beds"][-1]["in_service"] = False
    assert stress == json.loads(openings["stress"].read_text())
    assert dict(stress, beds=stress["beds"] + [dict(opening["beds"][-1], bed_id="bed.icu.02")]) == (
        json.loads(openings["illegal"].read_text())
    )
    occupied, fifth_med_surg, numeric_flag, med_surg_flag = (deepcopy(opening) for _ in range(4))
    occupied["beds"][-1].update(occupancy="occupied", occupant_patient_id="pt.001",
                                occupant_episode_id="episode.001")
    fifth_med_surg["beds"][-1] = dict(v1["beds"][0], bed_id="bed.ms.05")
    numeric_flag["beds"][-1]["in_service"] = 1
    med_surg_flag["beds"][0]["in_service"] = True
    invalid = [occupied, fifth_med_surg, numeric_flag, med_surg_flag,
               dict(opening, beds=opening["beds"] + opening["beds"][-1:])]
    for bed in ("bed.icu.00", "bed.icu.1", "bed.icu.100", "bed.ICU.01", "bed.icu.01\n"):
        invalid.append(dict(opening, beds=opening["beds"][:-1] + [dict(opening["beds"][-1], bed_id=bed)]))
    log = work / "rejections.jsonl"
    log.unlink()
    for bad in invalid:
        path = work / "bad_place_opening.json"
        path.write_text(json.dumps(bad))
        run = cli(work / "absent.jsonl", "--opening", path)
        assert run.returncode == 1 and run.stdout == b"INV-23 FAIL\n" and run.stderr == b""
        assert not log.exists()
    reversed_roster = json.loads(openings["illegal"].read_text())
    reversed_roster["beds"][-1]["in_service"] = True
    reversed_roster["beds"].reverse()
    path = work / "reversed_place_opening.json"
    path.write_text(json.dumps(reversed_roster))
    result = replay(work / "place_illegal.jsonl", path)
    assert tuple(result.state.beds) == (*BED_IDS, "bed.icu.01", "bed.icu.02")
    assert result.state.in_service["bed.icu.02"] is True


def check_place_routing(work, openings):
    path = work / "place_routing.jsonl"
    default = ROOT / "opening.json"
    fixtures = ROOT / "fixtures"
    p, transfer = replay(fixtures / "INV-39.jsonl", openings["normal"]).lines
    transfer.pop("expect_reject")
    transfer["event_id"] = "evt.transfer"
    flag, = replay(fixtures / "INV-36.jsonl").lines
    flag.pop("expect_reject")
    normal = replay(work / "place_normal.jsonl", openings["normal"]).lines
    stress = replay(work / "place_stress.jsonl", openings["stress"]).lines
    observe = dict(normal[11], t=0, stable=False, value=False, event_id="evt.observe")
    q = [p, observe]
    pending = [p, dict(observe, collection_t=0, known_t=10)]
    direct = dict(p, bed_id="bed.icu.01", baseline={"unstable": True})
    second = dict(p, event_id="evt.second", patient_id="pt.002", episode_id="episode.002")

    def route(prefix, event, ids=(), opening="normal"):
        roster = openings.get(opening, default)
        result = replay(write_events(path, [*prefix, event]), roster)
        check_locked_stock(result.state)
        assert [row["invariant_ids"] for row in result.rejections] == ([list(ids)] if ids else []), (
            event, result.rejections
        )
        if ids:
            assert result.rejections[0]["index"] == len(prefix)
            assert result.state == replay(write_events(path, prefix), roster).state
        return result.state

    state = route([], direct)
    assert state.beds["bed.icu.01"] == "episode.001" and state.peak == 1
    route([], dict(direct, bed_id="bed.ms.01"), ("INV-37",))
    route([], dict(direct, baseline={"unstable": False}), ("INV-37",))
    route([], flag, ("INV-36",), "default")
    route([], dict(flag, bed_id="bed.icu.01"), ("INV-36",))
    route([], dict(flag, baseline={"unstable": 0}), ("INV-36",), "default")
    route([], dict(flag, baseline={"unstable": None}), ("INV-24",), "default")
    route([], dict(flag, baseline={"unstable": 1.0}), ("INV-24",), "default")
    route([], dict(p, place_type="bed"), ("INV-24",))
    refusal = dict(flag, event_type="refuse_entry", problem="", reason="no_need")
    route([], refusal, ("INV-36",), "default")
    route([], dict(refusal, reason="no_bed", problem=p["problem"]), ("INV-06", "INV-36"), "default")
    state = route(q, transfer)
    assert state.beds["bed.ms.01"] is None and state.beds["bed.icu.01"] == "episode.001"
    assert len(state.episodes) == 1 and state.episodes["episode.001"]["entry_t"] == 0
    route([p], transfer, ("INV-39",))
    route([p, dict(observe, stable=True)], transfer, ("INV-39",))
    route(q, dict(transfer, bed_id="bed.ms.02"), ("INV-39",))
    route(pending, transfer, ("INV-39",))
    assert route(pending, dict(transfer, t=10)).beds["bed.icu.01"] == "episode.001"
    pending_stable = dict(observe, event_id="evt.pending", observation_id="obs.pending",
                          stable=True, collection_t=0, known_t=10)
    assert route([*q, pending_stable], transfer).beds["bed.icu.01"] == "episode.001"
    route([], direct, ("INV-05", "INV-38"), "stress")
    route([], dict(direct, bed_id="bed.ms.01"), ("INV-05", "INV-37"), "stress")
    state = route([], stress[0], opening="stress")
    assert not state.patients and state.beds["bed.icu.01"] is None
    route([], dict(stress[0], bed_id="bed.ms.01"), ("INV-37",), "stress")
    occupied_icu = dict(second, baseline=direct["baseline"], bed_id=direct["bed_id"])
    route([direct], occupied_icu, ("INV-04", "INV-05"))
    route([*q, occupied_icu], transfer, ("INV-04", "INV-05"))
    route(q, transfer, ("INV-05", "INV-38"), "stress")
    route(q, transfer, ("INV-38",), "illegal")
    state = route([*q, transfer], second)
    assert state.beds["bed.ms.01"] == "episode.002" and state.beds["bed.icu.01"] == "episode.001"
    assert state.peak == 2

    drug_course = [p, normal[1], normal[2], dict(normal[5], bed_id="bed.ms.01")]
    prefix = [*drug_course, dict(observe, t=15), dict(transfer, t=15)]
    administer = dict(normal[8], bed_id="bed.ms.01")
    state = route(prefix, administer, ("INV-10", "INV-32"))
    assert state.doses["dose.001"]["state"] == "dispensed" and state.beds["bed.icu.01"] == "episode.001"
    state = route(prefix, dict(administer, bed_id="bed.icu.01"))
    assert state.doses["dose.001"]["state"] == "administered" and state.doses["dose.001"]["late"] is False
    route(q, dict(transfer, bed_id="bed.icu.99"), ("INV-29",))
    duplicate = replay(fixtures / "INV-03.jsonl").lines[-1]
    result = replay(write_events(path, [p, duplicate]), default)
    rejection, = result.rejections
    assert "INV-03" in rejection["invariant_ids"] and not set(IDS[35:]).intersection(rejection["invariant_ids"])
    assert result.state == replay(write_events(path, [p]), default).state
    route(q, dict(transfer, baseline={"unstable": True}), ("INV-01", "INV-39"))

    five = [dict(p, event_id=f"evt.{n:03}", patient_id=f"pt.{n:03}", episode_id=f"episode.{n:03}",
                 bed_id=bed, baseline={"unstable": True} if n == 5 else {})
            for n, bed in enumerate((*BED_IDS, "bed.icu.01"), 1)]
    state = route(five[:-1], five[-1])
    assert state.peak == 5 and all(state.beds.values())
    route([direct, observe], dict(transfer, bed_id="bed.ms.02", baseline=direct["baseline"]),
          ("INV-05", "INV-39"))
    released = [*drug_course, administer, normal[11], dict(normal[12], bed_id="bed.ms.01")]
    state = route(released, dict(transfer, t=30), ("INV-39",))
    assert state.episodes["episode.001"]["state"] == "bed_released" and state.beds["bed.icu.01"] is None


def check_resource_scenarios(work):
    sources = ROOT / "scenarios"
    paths = {name: work / f"resource_{name}.jsonl" for name in ("normal", "stress", "illegal")}
    openings = {name: work / f"resource_opening{suffix}.json"
                for name, suffix in (("normal", ""), ("stress", "_stress"), ("illegal", "_illegal"))}
    for path in openings.values():
        path.write_bytes((sources / path.name).read_bytes())

    log = work / "rejections.jsonl"
    base = json.loads((ROOT / "opening.json").read_text())
    for name, qty in (("normal", 2), ("stress", 0), ("illegal", 1)):
        actual = json.loads(openings[name].read_text())
        assert actual == dict(base, resources=[dict(resource_id=BLOOD, dose_unit="unit", route="iv")],
                              shelf=base["shelf"] + [dict(drug_id=BLOOD, qty=qty)])
    illegal_rejections = [
        dict(index=1, event_id="evt.res.ns", t=0, invariant_ids=["INV-29", "INV-41"],
             reason="INV-29: the event names an id that applied state does not contain; "
                    "INV-41: resource id is not the catalog packed red cell unit"),
        dict(index=3, event_id="evt.res.unit", t=0, invariant_ids=["INV-40"],
             reason="INV-40: resource verify is not one packed red cell unit"),
        dict(index=6, event_id="evt.res.miss", t=10, invariant_ids=["INV-42"],
             reason="INV-42: resource miss while a packed red cell unit is on the shelf"),
    ]
    for name, count, peak, closed, trap, blood, misses, refusals, blood_trace in (
        ("normal", 41, 4, 5, 4, 1, "0", "0", [(2, 0, 2, 2), (1, 1, 2, 2), (1, 0, 1, 1)]),
        ("stress", 31, 4, 3, 3, 0, "1 order.001.01/slot.01", "1 pt.005=no_bed", [(0, 0, 0, 0)]),
        ("illegal", 10, 1, 1, 0, 0, "0", "0", [(1, 0, 1, 1), (0, 1, 1, 1), (0, 0, 0, 0)]),
    ):
        path, opening = paths[name], openings[name]
        first = cli(path, "--opening", opening)
        first_log = log.read_bytes()
        second = cli(path, "--opening", opening)
        assert first.returncode == second.returncode == 0, (name, first.stdout, first.stderr)
        assert first.stdout == second.stdout and first.stderr == second.stderr == b""
        expected = illegal_rejections if name == "illegal" else []
        assert first_log == log.read_bytes() == b"".join(
            (json.dumps(row, separators=(",", ":")) + "\n").encode() for row in expected)
        occupied = name == "stress"
        tail = (
            f"REJECTIONS {len(expected)}\nSCENARIO RESOURCE_{name.upper()} PASS\n"
            f"PEAK OCCUPIED BEDS {peak}\n"
            f"FINAL BEDS bed.ms.01={'pt.001' if occupied else 'empty'} "
            "bed.ms.02=empty bed.ms.03=empty bed.ms.04=empty\n"
            f"EPISODES open={int(occupied)} bed_released=0 closed={closed}\n"
            "STOCK drug.premix shelf=1 bedside=0\nSTOCK drug.short shelf=1 bedside=0\n"
            f"STOCK drug.trap shelf={6 - trap} bedside=0\nSTOCK blood.prbc shelf={blood} bedside=0\n"
            f"MISSES {misses}\nREFUSALS {refusals}\n"
        )
        assert first.stdout.endswith(tail.encode())
        result = replay(path, opening)
        state = result.state
        assert result.rejections == expected and len(state.ledger) == count
        assert tuple(state.beds) == BED_IDS and state.resources.keys() == {BLOOD}
        assert state.vault_opening == state.vault == {}
        check_report_ids(first.stdout, IDS[:42])
        assert state.ledger == [e for e in result.lines if "expect_reject" not in e]
        assert state.schedule == {(60, "drug.short", 1): 1}
        uses = {BLOOD: int(name != "stress"), "drug.trap": trap}
        for stock, moved in state.movements.items():
            assert moved == ({"dispense": uses[stock], "administer": uses[stock]} if uses.get(stock) else {})

        trace = load(opening, ROOT / "formulary.json")
        snapshots = []
        peak_so_far = 0
        for event in [None, *state.ledger]:
            if event is not None:
                trace.apply(event)
                peak_so_far = max(peak_so_far, sum(episode is not None for episode in trace.beds.values()))
            check_place_conservation(trace)
            assert trace.peak == peak_so_far
            moved = trace.movements[BLOOD]
            shelf, bedside = trace.shelf[BLOOD], trace.bedside(BLOOD)
            rhs = trace.opening[BLOOD] + moved["restock"] - moved["administer"] - moved["waste_shelf"] - moved["waste_bedside"]
            if event is None or event.get("drug_id") == BLOOD and event["event_type"] in {"dispense", "administer"}:
                snapshots.append((shelf, bedside, shelf + bedside, rhs))
            if name == "stress":
                assert (shelf, bedside, rhs) == (0, 0, 0)
        assert snapshots == blood_trace and trace == state
        if name == "illegal":
            pruned = replay(write_events(work / "resource_pruned.jsonl", state.ledger), opening)
            assert not pruned.rejections and pruned.state == state

    normal, stress = paths["normal"], paths["stress"]
    normal_bytes, stress_bytes = normal.read_bytes(), stress.read_bytes()
    assert normal_bytes.splitlines(keepends=True)[:9] == stress_bytes.splitlines(keepends=True)[:9]

    def verdict_run(name, opening=None, passed=False, rejections=None):
        run = cli(paths[name], "--opening", opening or openings[name])
        assert run.returncode == int(not passed) and run.stderr == b""
        status = "PASS" if passed else "FAIL"
        assert f"SCENARIO RESOURCE_{name.upper()} {status}\n".encode() in run.stdout
        if rejections is not None:
            assert f"REJECTIONS {rejections}\n".encode() in run.stdout

    normal.unlink()
    verdict_run("stress", rejections=0)
    normal.write_bytes(normal_bytes)
    changed = replay(normal, openings["normal"]).lines
    assert [e["event_id"] for e in changed[15:17]] == ["evt.016", "evt.017"]
    changed[15], changed[16] = changed[16], changed[15]
    write_events(normal, changed)
    verdict_run("normal", rejections=0)
    normal.write_bytes(normal_bytes)
    changed = replay(stress, openings["stress"]).lines
    next(e for e in changed if e["event_type"] == "order")["slots"][0]["due_t"] += 1
    write_events(stress, changed)
    for name in ("normal", "stress"):
        verdict_run(name, rejections=0)
    stress.write_bytes(stress_bytes)

    baseline = replay(normal, openings["normal"]).state
    changed = replay(stress, openings["stress"]).lines
    next(e for e in changed if e.get("observation_id") == "obs.001")["value"] = 1
    result = replay(write_events(stress, changed), openings["stress"])
    assert not result.rejections and not shared_resource_matches(baseline, result.state)
    verdict_run("stress", rejections=0)
    verdict_run("normal", rejections=0)
    stress.write_bytes(stress_bytes)

    verdict_run("stress", openings["normal"], rejections=1)
    result = replay(stress, openings["normal"])
    assert result.rejections == [dict(illegal_rejections[2], index=9, event_id="evt.010")]
    state = result.state
    assert not state.misses and state.shelf[BLOOD] == 2
    refusal, = events_of(state, "refuse_entry")
    assert (refusal["patient_id"], refusal["reason"]) == ("pt.005", "no_bed")
    assert state.episodes["episode.001"]["state"] == "open"

    verdict_run("normal", openings["stress"])
    result = replay(normal, openings["stress"])
    assert result.rejections[0] == dict(
        index=9, event_id="evt.010", t=10, invariant_ids=["INV-14", "INV-16"],
        reason="INV-14: shelf would become negative; "
               "INV-16: quantity identity would break or quantity is set by documentation")
    assert result.rejections[1]["index"] == 10 and result.rejections[1]["event_id"] == "evt.011"
    assert result.rejections[1]["invariant_ids"] == ["INV-10", "INV-15", "INV-16", "INV-17", "INV-29"]
    assert "dose.001" not in result.state.doses
    assert replay(normal).rejections[0]["invariant_ids"] == ["INV-29", "INV-41"]

    stress.unlink()
    verdict_run("normal", passed=True, rejections=0)
    changed = replay(normal, openings["normal"]).lines
    next(e for e in changed if e.get("observation_id") == "obs.001")["value"] = 1
    write_events(normal, changed)
    verdict_run("normal", rejections=0)
    normal.write_bytes(normal_bytes)
    stress.write_bytes(stress_bytes)
    sibling_opening = openings["stress"]
    opening_bytes = sibling_opening.read_bytes()
    sibling_opening.unlink()
    verdict_run("normal", rejections=0)
    sibling_opening.write_text("{}")
    verdict_run("normal", rejections=0)
    sibling_opening.write_bytes(opening_bytes)
    return openings


def check_normal_with_resource(work, opening):
    folder = work / "normal_with_resource"
    folder.mkdir()
    path = folder / "normal.jsonl"
    path.write_bytes((ROOT / "scenarios" / path.name).read_bytes())
    original = replay(path).lines
    events = deepcopy(original)
    hold = next(e for e in events if e["event_type"] == "hold")
    order = next(e for e in events if e["event_type"] == "order" and e["order_id"] == hold["order_id"])
    # Replace the held duplicate so the resource order cannot satisfy the formulary exercise.
    order.update(drug_id=BLOOD, dose=1, dose_unit="unit", route="iv")
    write_events(path, events)
    result = replay(path, opening)
    assert not result.rejections and result.state.orders[order["order_id"]]["state"] == "held"
    assert normal_passes(result.state) is False
    run = cli(path, "--opening", opening)
    assert run.returncode == 1 and run.stderr == b""
    assert b"REJECTIONS 0\nSCENARIO NORMAL FAIL\n" in run.stdout

    events = original
    for event in events:
        if event.get("drug_id") == "drug.short":
            event["drug_id"] = BLOOD
            if "route" in event:
                event["route"] = "iv"
            if "dose_unit" in event:
                event["dose_unit"] = "unit"
    stocked = json.loads(opening.read_text())
    next(row for row in stocked["shelf"] if row["drug_id"] == BLOOD)["qty"] = 1
    stocked["restock_schedule"][0]["drug_id"] = BLOOD
    blood_opening = folder / "opening.json"
    blood_opening.write_text(json.dumps(stocked))
    result = replay(write_events(path, events), blood_opening)
    assert not result.rejections
    assert result.state.movements[BLOOD] == {"restock": 1, "dispense": 2, "administer": 2}
    assert not normal_passes(result.state)


def check_duplicate_discontinue(work):
    events = replay(work / "normal.jsonl").lines
    hold = next(e for e in events if e["event_type"] == "hold" and e["order_id"] == "order.003.02")
    discontinue = dict(hold, event_type="discontinue", actor_id="actor.prescriber.01")
    events.extend([dict(discontinue, t=155, event_id="evt.stop.first", order_id="order.003.01"),
                   dict(discontinue, t=156, event_id="evt.stop.held")])
    path = write_events(work / "duplicate_discontinue.jsonl", sorted(events, key=lambda e: e["t"]))
    result = replay(path)
    assert not result.rejections and normal_passes(result.state)


def check_resource_openings(work, openings):
    base = json.loads((ROOT / "opening.json").read_text())
    catalogued = json.loads(openings["normal"].read_text())
    catalog = catalogued["resources"]
    shelf = catalogued["shelf"]
    both = dict(base, shelf=shelf)
    triple = dict(t=20, drug_id=BLOOD, qty=1)
    schedule = base["restock_schedule"] + [triple]
    bad_opening = work / "bad_resource_opening.json"
    bad_formulary = work / "bad_resource_formulary.json"
    log = work / "rejections.jsonl"
    log.unlink(missing_ok=True)

    def fails(candidate, *options):
        bad_opening.write_text(json.dumps(candidate))
        run = cli(work / "absent.jsonl", "--opening", bad_opening, *options)
        assert run.returncode == 1 and run.stderr == b"" and run.stdout == b"INV-23 FAIL\n", candidate
        assert not log.exists()

    for value in ([], [{"resource_id": BLOOD, "dose_unit": "unit"}],
                  [dict(catalog[0], dose_ceiling=1)], [dict(catalog[0], resource_id="blood.ffp")],
                  [dict(catalog[0], resource_id="drug.trap")], catalog * 2,
                  [dict(catalog[0], in_service=True)], catalog[0]):
        fails(dict(catalogued, resources=value))
    fails(dict(catalogued, shelf=base["shelf"]))
    fails(both)
    fails(dict(catalogued, shelf=base["shelf"] + [dict(drug_id=BLOOD, qty=-1)]))
    fails(dict(catalogued, shelf=base["shelf"] + [dict(drug_id=BLOOD, qty=1.0)]))
    fails(dict(base, catalog=catalog))
    fails(dict(base, restock_schedule=schedule))
    formulary = json.loads((ROOT / "formulary.json").read_text())
    bad_formulary.write_text(json.dumps(formulary + [dict(formulary[0], drug_id=BLOOD)]))
    fails(dict(base, shelf=base["shelf"] + [dict(drug_id=BLOOD, qty=1)]), "--formulary", bad_formulary)

    scheduled = work / "scheduled_resource_opening.json"
    scheduled.write_text(json.dumps(dict(catalogued, restock_schedule=schedule)))
    events = write_events(work / "resource_restock.jsonl", [
        dict(triple, event_id="evt.restock", event_type="restock",
             actor_id="actor.pharmacist.01", duration_min=0),
    ])
    applied = replay(events, scheduled)
    assert not applied.rejections and applied.state.shelf[BLOOD] == 3
    assert applied.state.movements[BLOOD] == {"restock": 1}
    assert applied.state.schedule[(20, BLOOD, 1)] == 0
    rejected = replay(events, openings["normal"])
    assert [row["invariant_ids"] for row in rejected.rejections] == [["INV-21"]]
    assert rejected.state.shelf[BLOOD] == 2


def check_resource_custody(work, openings, place_opening):
    normal, stress, single = (openings[name] for name in ("normal", "stress", "illegal"))
    fixtures = ROOT / "fixtures"
    admit, order, verify, miss = replay(fixtures / "INV-42.jsonl", normal).lines
    miss = {key: value for key, value in miss.items() if key != "expect_reject"}
    events = replay(work / "resource_normal.jsonl", normal).state.ledger
    dispense = next(e for e in events if e["event_type"] == "dispense")
    administer = next(e for e in events if e["event_type"] == "administer")
    observe, release, close = [next(e for e in events if e["event_type"] == kind)
                               for kind in ("observe", "release_bed", "close_episode")]
    path = work / "resource_custody.jsonl"
    verified = [admit, order, verify]

    def run(lines, opening=normal):
        result = replay(write_events(path, lines), opening)
        assert not result.rejections, result.rejections
        check_place_conservation(result.state)
        return result.state

    def rejects(prefix, event, ids, opening=normal, exact=True):
        before = run(prefix, opening)
        result = replay(write_events(path, prefix + [event]), opening)
        rejection, = result.rejections
        assert rejection["index"] == len(prefix)
        if exact:
            assert rejection["invariant_ids"] == ids, rejection
        else:
            assert set(ids).issubset(rejection["invariant_ids"]), rejection
        assert result.state == before
        return result.state

    used = verified + [dispense, administer]
    state = run(used + [observe, release, close])
    assert state.shelf[BLOOD] == 1 and state.bedside(BLOOD) == 0
    assert state.doses["dose.001"]["state"] == "administered"
    assert state.doses["dose.001"]["late"] is False
    assert state.episodes["episode.001"]["state"] == "closed"
    _, bad_order, bad_verify = replay(fixtures / "INV-40.jsonl", normal).lines
    state = rejects([admit, bad_order], bad_verify, ["INV-40"])
    assert state.orders[order["order_id"]]["state"] == "pending_verify"
    rejects([admit, bad_order], dict(bad_verify, duration_min=0), ["INV-08", "INV-40"])
    for unit in ("tablet", "unit"):
        rejects([admit, dict(order, dose_unit=unit, route="oral")], verify, ["INV-40"])
    state = rejects([admit, dict(order, dose=1, dose_unit="tablet", route="iv")], verify, ["INV-40"])
    assert state.orders[order["order_id"]]["state"] == "pending_verify"
    run([dict(admit, allergen_keys=["allergen.trap"]), order, verify])

    trap = dict(order, drug_id="drug.trap", dose_unit="tablet", route="oral")
    rejects([admit, dict(trap, dose=5)], verify, ["INV-12"])
    second_order = dict(order, event_id="evt.second", order_id="order.001.02", t=10, start_min=10)
    second_verify = dict(verify, event_id="evt.second.verify", order_id="order.001.02", t=10)
    verified_trap = [admit, trap, verify]
    premix = dict(second_order, drug_id="drug.premix", dose_unit="vial", route="iv")
    rejects(verified_trap + [premix], second_verify, ["INV-13"])
    run(verified + [second_order, second_verify])
    run(verified + [dict(second_order, drug_id="drug.trap", dose_unit="tablet", route="oral"), second_verify])
    run(verified_trap + [second_order, second_verify])

    namespace = replay(fixtures / "INV-41.jsonl").lines[-1]
    rejects([admit], namespace, ["INV-29", "INV-41"], ROOT / "opening.json")
    rejects([admit], dict(order, drug_id="blood.ffp"), ["INV-29", "INV-41"])
    rejects([admit], dict(order, drug_id="blood.ffp", dose=0), ["INV-26", "INV-29", "INV-41"])
    run([admit, order])
    rejects([admit], dict(order, resource_id=BLOOD), ["INV-24"])
    state = rejects(verified, dispense, ["INV-14", "INV-16"], stress)
    assert not state.doses and state.shelf[BLOOD] == 0
    rejects(verified, dict(dispense, drug_id="drug.trap"), ["INV-01", "INV-09"])

    movement = {key: value for key, value in dispense.items() if key not in {"order_id", "slot_id"}}
    returned = dict(movement, event_id="evt.return", event_type="return", t=15)
    bedside = verified + [dispense]
    state = run(bedside + [returned])
    assert state.shelf[BLOOD] == 2 and state.doses["dose.001"]["state"] == "returned"
    state = run(bedside + [returned, dict(dispense, event_id="evt.new", dose_id="dose.002", t=20)])
    assert state.doses["dose.002"]["state"] == "dispensed"
    rejects(bedside + [returned], dict(miss, t=20), ["INV-42"])

    waste = dict(event_id="evt.waste", event_type="waste_shelf", t=0, duration_min=5,
                 actor_id="actor.pharmacist.01", drug_id=BLOOD, qty=2)
    with tempfile.TemporaryDirectory(dir=work) as directory:
        illegal = write_events(Path(directory) / "illegal.jsonl", [dict(waste, qty=1)])
        report = cli(illegal, "--opening", normal)
        assert report.returncode == 1 and report.stderr == b""
        assert b"REJECTIONS 0\nSCENARIO ILLEGAL FAIL\n" in report.stdout
    state = run([admit, waste])
    assert state.shelf[BLOOD] == 0
    rejects([admit, waste, order, dict(verify, t=5)], dict(dispense, t=15), ["INV-14", "INV-16"])
    wasted = dict(movement, event_id="evt.waste", event_type="waste_bedside",
                  actor_id="actor.nurse.01", t=15)
    state = rejects(bedside + [wasted, observe], release, ["INV-20"])
    assert state.doses["dose.001"]["state"] == "wasted" and state.bedside(BLOOD) == 0
    state = rejects(used, returned, ["INV-15", "INV-16", "INV-17"])
    assert state.shelf[BLOOD] == 1
    state = rejects(verified, dict(dispense, total_delta=-1), ["INV-16"], exact=False)
    assert not state.doses

    state = rejects(verified, miss, ["INV-42"])
    assert state.shelf[BLOOD] == 2 and not state.misses
    rejects([admit, order], miss, ["INV-27", "INV-42"])
    result = replay(fixtures / "INV-42.jsonl", stress)
    assert not result.rejections and len(result.state.misses) == 1 and result.state.shelf[BLOOD] == 0
    state = run(verified + [dict(waste, t=10), miss])
    assert state.shelf[BLOOD] == 0 and len(state.misses) == 1
    state = run(bedside + [dict(miss, t=15)], single)
    assert state.shelf[BLOOD] == 0 and state.doses["dose.001"]["state"] == "dispensed"
    assert len(state.misses) == 1
    state = run(verified_trap + [miss])
    assert state.shelf["drug.trap"] == 6 and len(state.misses) == 1
    watch, = replay(fixtures / "INV-36.jsonl").lines
    rejects([], watch, ["INV-36"])

    combined = work / "combined_resource_opening.json"
    opening = json.loads(place_opening.read_text())
    opening["resources"] = [dict(resource_id=BLOOD, dose_unit="unit", route="iv")]
    opening["shelf"].append(dict(drug_id=BLOOD, qty=1))
    combined.write_text(json.dumps(opening))
    icu_admit = dict(admit, event_id="evt.icu", patient_id="pt.002", episode_id="episode.002",
                     bed_id="bed.icu.01", baseline={"unstable": True})
    state = run(verified + [icu_admit], combined)
    assert len(state.beds) == 5 and state.beds["bed.ms.01"] == "episode.001"
    assert state.beds["bed.icu.01"] == "episode.002"
    assert state.orders[order["order_id"]]["state"] == "verified"


def check_cs_conservation(state):
    """Reconcile stock and each dose independently with the applied source rows."""
    moved = state.movements[CS]
    for kind in ("vault_to_adc", "dispense", "return", "waste_shelf"):
        assert moved[kind] == sum(e["qty"] for e in events_of(state, kind) if e["drug_id"] == CS)
    vault, adc = state.vault[CS], state.shelf[CS]
    assert state.vault_opening[CS] == vault + moved["vault_to_adc"]
    assert state.opening[CS] + moved["vault_to_adc"] + moved["return"] == adc + moved["dispense"] + moved["waste_shelf"]
    assert all(type(n) is int and n >= 0 for n in (vault, adc, *moved.values()))
    consumed = 2 * moved["waste_shelf"]
    on_hand = 2 * (vault + adc)
    for key, dose in state.doses.items():
        if dose["drug_id"] != CS:
            continue
        rows = [e for e in state.ledger if e.get("dose_id") == key]
        assert rows[0]["event_type"] == "dispense" and dose["dispensed_mg"] == 2
        given = sum(e["dose"] for e in rows if e["event_type"] == "administer")
        wasted = sum(e["amount_mg"] for e in rows if e["event_type"] == "waste_bedside")
        returned = sum(e["amount_mg"] for e in rows if e["event_type"] == "return")
        custody = dose["still_in_custody_mg"]
        assert (given, wasted, returned) == (dose["administered_mg"], dose["wasted_mg"], dose["returned_mg"])
        assert all(type(dose[k]) is int and dose[k] >= 0 for k in
                   ("dispensed_mg", "administered_mg", "wasted_mg", "returned_mg", "still_in_custody_mg"))
        assert 2 == given + wasted + returned + custody
        assert (custody > 0) == (dose["state"] == "dispensed")
        consumed += given + wasted
        on_hand += custody
    assert 2 * (state.vault_opening[CS] + state.opening[CS]) == consumed + on_hand
    assert not conservation_fails(state, {}, None)


def check_cs_trace(state, opening, formulary, stress):
    trace = load(opening, formulary)
    intervals = {}
    # Each snapshot is vault vials, ADC vials, and D/A/W/R/C in mg.
    snapshots = []
    for event in [None, *state.ledger]:
        if event:
            if event["event_type"] == "cs_count":
                stock = trace.vault if event["location"] == "vault" else trace.shelf
                assert event["counted_qty"] == stock[CS]
            trace.apply(event)
            if event["duration_min"]:
                interval = (event["t"], event["t"] + event["duration_min"])
                for key in ("actor_id", "witness_actor_id"):
                    if key in event:
                        booked = intervals.setdefault(event[key], [])
                        assert not booked or booked[-1][1] <= interval[0]
                        booked.append(interval)
        check_cs_conservation(trace)
        assert trace.intervals == intervals
        assert {ep: bed for bed, ep in trace.beds.items() if ep} == {
            ep: row["bed_id"] for ep, row in trace.episodes.items() if row["state"] == "open"}
        dose = trace.doses.get("dose.001", {})
        snapshots.append((trace.vault[CS], trace.shelf[CS], *(dose.get(k, 0) for k in (
            "dispensed_mg", "administered_mg", "wasted_mg", "returned_mg", "still_in_custody_mg"))))
    full = (2, 0, 0, 0, 2)
    partial = (2, 1, 0, 0, 1)
    closed = (2, 1, 1, 0, 0)
    initial = (0,) * 5
    if stress:
        expected = ([(3, 0, *initial)] * 4 + [(2, 1, *initial)] * 2 + [(2, 0, *full)]
                    + [(2, 0, *partial)] * 2 + [(2, 0, *closed)] * 7)
    else:
        expected = [(3, 1, *initial)] * 4 + [(3, 0, *full), (3, 0, *partial)] + [(3, 0, *closed)] * 7
    assert snapshots == expected and trace == state


def check_cs_scenarios(work):
    sources = ROOT / "scenarios"
    for source in sources.glob("cs_*"):
        (work / source.name).write_bytes(source.read_bytes())
    formulary = work / "cs_formulary.json"
    paths = {name: work / f"cs_{name}.jsonl" for name in ("normal", "stress", "illegal")}
    openings = {name: work / ("cs_opening" + ("" if name == "normal" else "_" + name) + ".json")
                for name in paths}
    base = json.loads((ROOT / "opening.json").read_bytes())
    for name, path in openings.items():
        assert json.loads(path.read_bytes()) == dict(base, vault=[dict(drug_id=CS, qty=3)],
            shelf=base["shelf"] + [dict(drug_id=CS, qty=0 if name == "stress" else 1)])
    rows = json.loads(formulary.read_bytes())
    assert rows[:-1] == json.loads((ROOT / "formulary.json").read_bytes())
    assert rows[-1] == dict(drug_id="drug.hydromorphone", dose_unit="mg", dose_ceiling=2, route="iv",
                            allergen_keys=[], duplicate_group="group.hydromorphone", controlled=True, schedule="CII")
    expected = [cs_rejection(index, "evt.cs." + suffix, t, label) for index, suffix, t, label in (
        (5, "self", 380, "INV-43"), (6, "unsigned", 380, "INV-43"), (7, "unknown", 380, "INV-43"),
        (8, "excess", 380, "INV-44"), (13, "short", 400, "INV-45"))]
    states = {}
    log = work / "rejections.jsonl"
    for name, path in paths.items():
        options = ("--opening", openings[name], "--formulary", formulary)
        records = expected if name == "illegal" else []
        runs = []
        for _ in range(2):
            run = cli(path, *options)
            assert run.returncode == 0 and run.stderr == b"", (name, run.stdout, run.stderr)
            check_report_ids(run.stdout, IDS[:45])
            assert f"REJECTIONS {len(records)}\nSCENARIO CS_{name.upper()} PASS\n".encode() in run.stdout
            assert b"STOCK drug.hydromorphone shelf=0 bedside=0\n" in run.stdout
            result = replay(path, openings[name], formulary)
            assert result.rejections == records
            raw = log.read_bytes()
            assert raw == b"".join((json.dumps(row, separators=(",", ":")) + "\n").encode() for row in records)
            runs.append((run.stdout, raw, result.state))
        assert runs[0] == runs[1]
        states[name] = result.state
        assert len(result.state.ledger) == (15 if name == "stress" else 12)
        check_cs_trace(result.state, openings[name], formulary, name == "stress")
        assert path.read_bytes().splitlines(True)[:3] == paths["normal"].read_bytes().splitlines(True)[:3]
    planted = replay(paths["illegal"], openings["illegal"], formulary)
    pruned = write_events(work / "pruned_cs.jsonl", [e for e in planted.lines if "expect_reject" not in e])
    clean = replay(pruned, openings["illegal"], formulary)
    assert not clean.rejections and clean.state == states["illegal"] == states["normal"]

    normal, stress = states["normal"], states["stress"]
    for state, transfers, counts, start, wait in ((normal, 0, (1, 1), 380, 0), (stress, 1, (2, 2), 383, 3)):
        assert len(events_of(state, "vault_to_adc")) == state.movements[CS]["vault_to_adc"] == transfers
        observed = [e["location"] for e in events_of(state, "cs_count")]
        assert (observed.count("vault"), observed.count("adc")) == counts
        give, = events_of(state, "administer")
        waste, = events_of(state, "waste_bedside")
        assert waste["t"] == start and start - give["t"] - give["duration_min"] == wait
    assert (378, 383) in stress.intervals["actor.pharmacist.01"]
    assert (378, 383) in stress.intervals["actor.nurse.02"]
    # Preserve the complete rejection records but change the evidence or its annotation.
    original = paths["illegal"].read_bytes()
    for changes in (dict(witness_actor_id="actor.nurse.98"), dict(expect_reject="INV-44")):
        altered = list(planted.lines)
        altered[7] = dict(altered[7], **changes)
        write_events(paths["illegal"], altered)
        run = cli(paths["illegal"], "--opening", openings["illegal"], "--formulary", formulary)
        assert run.returncode == 1 and run.stderr == b"" and b"SCENARIO CS_ILLEGAL FAIL\n" in run.stdout
        assert [json.loads(row) for row in log.read_bytes().splitlines()] == expected
    paths["illegal"].write_bytes(original)
    return paths, openings, formulary


def check_cs_siblings(work, paths, openings, formulary):
    def verdict(name, passes, opening=None):
        run = cli(paths[name], "--opening", opening or openings[name], "--formulary", formulary)
        assert run.returncode == int(not passes) and run.stderr == b""
        assert f"SCENARIO CS_{name.upper()} {'PASS' if passes else 'FAIL'}\n".encode() in run.stdout
        return [json.loads(row) for row in (work / "rejections.jsonl").read_bytes().splitlines()]

    for name, other, suffix, ids in (
            ("normal", "stress", "issue", ["INV-14", "INV-16", "INV-44"]),
            ("stress", "normal", "post", ["INV-45"])):
        first = verdict(name, False, openings[other])[0]
        assert first["event_id"] == "evt.cs." + suffix and first["invariant_ids"] == ids
    for missing, name, passes in (("normal", "stress", False), ("stress", "normal", True)):
        content = paths[missing].read_bytes()
        paths[missing].unlink()
        assert verdict(name, passes) == []
        paths[missing].write_bytes(content)
    opening = openings["stress"]
    content = opening.read_bytes()
    opening.unlink()
    assert verdict("normal", False) == []
    opening.write_text("{}")
    assert verdict("normal", False) == []
    opening.write_bytes(content)
    content = paths["stress"].read_bytes()
    lines = [json.loads(row) for row in content.splitlines()]
    lines[1]["slots"][0]["due_t"] = 366
    write_events(paths["stress"], lines)
    assert verdict("normal", False) == verdict("stress", False) == []
    paths["stress"].write_bytes(content)
    assert verdict("normal", True) == verdict("stress", True) == []

    for source in (openings["stress"], paths["stress"]):
        log = work / "rejections.jsonl"
        log.unlink(missing_ok=True)
        content = source.read_bytes()
        os.link(source, log)
        run = cli(paths["normal"], "--opening", openings["normal"], "--formulary", formulary)
        assert run.returncode == 2 and run.stdout == b"" and b"would overwrite the rejection log" in run.stderr
        assert source.read_bytes() == log.read_bytes() == content
        log.unlink()


def check_cs_mutations(work, paths, openings, formulary):
    path = work / "custody_trace.jsonl"
    normal = replay(paths["normal"], openings["normal"], formulary).lines
    stress = replay(paths["stress"], openings["stress"], formulary).lines
    admit, order, verify, issue, give, waste, obs, release, close, vault, adc, shift = normal
    f, n1, n2, p = verify["actor_id"], give["actor_id"], waste["witness_actor_id"], admit["actor_id"]
    issued, given = normal[:4], normal[:5]
    move = stress[3]
    shelf = dict(move, event_type="waste_shelf", t=0, witness_actor_id=n2)
    returned = dict(waste, event_id="evt.return", event_type="return", actor_id=f, amount_mg=2)
    del returned["witness_actor_id"]
    miss = dict(event_id="evt.miss", t=395, event_type="miss", actor_id=n1, duration_min=0,
                order_id=order["order_id"], slot_id=issue["slot_id"], patient_id=admit["patient_id"],
                episode_id=admit["episode_id"])

    def run(rows, profile="normal", expected=()):
        result = replay(write_events(path, rows), openings[profile], formulary)
        assert [r["invariant_ids"] for r in result.rejections] == list(expected), (rows[-1:], result.rejections)
        check_cs_conservation(result.state)
        return result.state

    def reject(prefix, event, ids, profile="normal"):
        before = run(prefix, profile)
        after = run(prefix + [event], profile, [ids])
        assert after == before, event
        return after

    def without(event, key):
        return {k: v for k, v in event.items() if k != key}

    unsigned = without(waste, "witness_actor_id")
    residual = reject(given, unsigned, ["INV-43"])
    assert residual.doses["dose.001"]["still_in_custody_mg"] == 1 and n2 not in residual.intervals
    assert residual.intervals[n1] == [(365, 380)]
    for field, key in (("vault", CS), ("shelf", CS), ("movement", "dispense"), ("dose", "still_in_custody_mg")):
        inconsistent = deepcopy(residual)
        balances = {"vault": inconsistent.vault, "shelf": inconsistent.shelf,
                    "movement": inconsistent.movements[CS], "dose": inconsistent.doses["dose.001"]}
        balances[field][key] += 1
        assert conservation_fails(inconsistent, {}, None)
        assert conservation_fails(inconsistent, waste, "waste_bedside")
    diagnostic = cli(path, "--opening", openings["normal"], "--formulary", formulary)
    assert diagnostic.returncode == 1 and b"INV-43 FAIL evt.cs.waste\n" in diagnostic.stdout
    assert diagnostic.stderr == b"" and b"SCENARIO" not in diagnostic.stdout
    reject(given, dict(waste, witness_actor_id=p), ["INV-43"])
    reject([], dict(shelf, witness_actor_id=p), ["INV-43"])
    reject(stress[:8], dict(waste, t=380), ["INV-43"], "stress")
    assert run(stress[:9], "stress").doses["dose.001"]["still_in_custody_mg"] == 0
    assert reject(stress[:-2], dict(adc, counted_qty=1), ["INV-45"], "stress").shelf[CS] == 0
    missing = stress[:3] + stress[4:6]
    before = reject(missing[:3], missing[3], ["INV-45"], "stress")
    after = run(missing, "stress", [["INV-45"], ["INV-14", "INV-16", "INV-44"]])
    assert after == before and not after.doses and after.shelf[CS] == 0 and after.vault[CS] == 3
    assert after.intervals == {f: [(330, 340)]}
    reject(stress[:3], dict(move, qty=4), ["INV-44"], "stress")
    unopened = reject(issued, dict(give, close_dose=True), ["INV-44"])
    assert unopened.doses["dose.001"]["still_in_custody_mg"] == 2
    assert unopened.doses["dose.001"]["administered_mg"] == 0
    reject(given, dict(waste, close_dose=False), ["INV-44"])
    reject(given, dict(give, t=380, event_id="evt.again", close_dose=True), ["INV-18", "INV-44"])
    reject(given, miss, ["INV-27"])
    reject(given, dict(issue, t=380, dose_id="dose.new", event_id="evt.retry"), ["INV-14", "INV-16", "INV-18", "INV-44"])
    occupied = reject(given + [obs], release, ["INV-20"])
    episode = occupied.episodes["episode.001"]
    assert occupied.exit_met(episode) and not occupied.resolved("episode.001") and occupied.beds["bed.ms.01"] == "episode.001"
    reject(given + [obs], close, ["INV-19"])
    carry = run(given + [shift])
    assert carry.shift_closed and carry.doses["dose.001"]["still_in_custody_mg"] == 1 and not cs_normal_passes(carry)

    ordinary = without(dict(shelf, drug_id="drug.trap"), "witness_actor_id")
    assert run([ordinary]).shelf["drug.trap"] == 5
    legacy = replay(path)
    assert not legacy.rejections and legacy.state.shelf["drug.trap"] == 5
    for event in (dict(ordinary, witness_actor_id=n2), move, vault):
        old = replay(write_events(path, [event]))
        assert [r["invariant_ids"] for r in old.rejections] == [["INV-24"]]
    reject([], dict(ordinary, witness_actor_id=n2), ["INV-24"])
    count = dict(adc, t=0)
    zero = run([count], "stress")
    assert zero.intervals == {f: [(0, 5)], n2: [(0, 5)]}
    assert zero.shelf[CS] == 0 and zero.vault[CS] == 3 and not zero.movements[CS]

    # An intact return seals the whole vial back into the ADC and releases the slot for a fresh issue.
    back = run(issued + [returned])
    assert back.doses["dose.001"]["returned_mg"] == 2 and back.doses["dose.001"]["state"] == "returned"
    assert back.shelf[CS] == 1 and back.vault[CS] == 3
    destroyed = run(issued + [returned, dict(shelf, t=385), obs])
    assert destroyed.shelf[CS] == 0 and not destroyed.exit_met(destroyed.episodes["episode.001"])
    again = dict(issue, event_id="evt.reissue", dose_id="dose.new", t=385)
    reissued = run(issued + [returned, again])
    assert reissued.movements[CS] == {"return": 1, "dispense": 2} and reissued.bedside(CS) == 1
    reject(given, dict(returned, amount_mg=1), ["INV-44"])
    reject(issued, dict(returned, amount_mg=1, close_dose=False), ["INV-44"])
    wasted = run(issued + [dict(waste, amount_mg=2), obs])
    assert wasted.doses["dose.001"]["state"] == "wasted" and not wasted.exit_met(wasted.episodes["episode.001"])
    full = run([admit, dict(order, dose=2), verify, issue, dict(give, dose=2, close_dose=True), obs])
    assert full.exit_met(full.episodes["episode.001"]) and full.bedside(CS) == 0
    assert full.doses["dose.001"]["administered_mg"] == 2
    partial_waste = dict(waste, t=365, close_dose=False)
    exhausted = run(issued + [partial_waste, dict(give, t=370, close_dose=True)])
    assert exhausted.bedside(CS) == 0 and exhausted.doses["dose.001"]["late"] is True
    reject(given, dict(unsigned, amount_mg=2), ["INV-43", "INV-44"])
    reject([], without(dict(shelf, qty=2), "witness_actor_id"), ["INV-14", "INV-16", "INV-43"])
    reject(normal[:6], dict(waste, t=385, event_id="evt.closed"), ["INV-15", "INV-17", "INV-44"])
    for event, number in ((move, "INV-44"), (vault, "INV-45")):
        reject([], dict(event, drug_id="drug.trap"), [number])
        reject([], dict(event, drug_id="drug.unknown"), ["INV-29", number])
        reject([], dict(event, drug_id=[]), ["INV-24", "INV-29", number])
    reject([], dict(move, t=60, duration_min=0, event_type="restock"), ["INV-21"])
    reject(given, dict(unsigned, drug_id="drug.trap"), ["INV-01", "INV-15", "INV-16", "INV-17", "INV-43"])
    # Recognized CS syntax is checked even when a well-formed dose id cannot resolve.
    unknown = dict(waste, dose_id="dose.unknown")
    reject(given, unknown, ["INV-17", "INV-29"])
    for event in (without(unknown, "amount_mg"), dict(unknown, amount_mg=True), without(unknown, "close_dose"),
                  dict(unknown, close_dose=1)):
        reject(given, event, ["INV-17", "INV-29", "INV-44"])
    reject(issued, without(dict(give, dose_id="dose.unknown"), "close_dose"), ["INV-10", "INV-17", "INV-29", "INV-44"])
    reject(issued, dict(returned, dose_id="dose.unknown", amount_mg=3), ["INV-17", "INV-29"])
    reject(issued, dict(returned, dose_id=[], amount_mg=-1), ["INV-17", "INV-24", "INV-29", "INV-44"])
    for event in (without(move, "qty"), dict(move, qty=False), dict(move, qty=-1)):
        reject([], event, ["INV-44"])
    for event in (without(waste, "amount_mg"), dict(waste, amount_mg=0), dict(waste, close_dose=1)):
        reject(given, event, ["INV-44"])
    reject(given, dict(waste, amount_mg=1.0), ["INV-24", "INV-44"])
    reject(issued, dict(give, dose=False), ["INV-10", "INV-24", "INV-44"])
    reject(issued, dict(give, dose=2, close_dose=True), ["INV-10"])
    for loc, qty in (("adc", 1), ("vault", 3)):
        for variance in (-1, 1):
            reject([], dict(vault, location=loc, counted_qty=qty+variance), ["INV-45"])
    for event in (without(vault, "location"), dict(vault, location=[]), dict(vault, location="bed"),
                  without(vault, "counted_qty"), dict(vault, counted_qty=False), dict(vault, counted_qty=-1),
                  without(vault, "witness_actor_id"), dict(vault, witness_actor_id=f),
                  dict(vault, witness_actor_id=p)):
        reject([], event, ["INV-45"])
    for witness in ("actor.nurse.99", "bad id", [], None):
        reject([], dict(vault, witness_actor_id=witness), ["INV-45"])
        reject(given, dict(waste, witness_actor_id=witness), ["INV-43"])
    reject([], dict(vault, actor_id=p), ["INV-07"])
    reject([], dict(vault, t=717), ["INV-08", "INV-45"])
    reject([], dict(shelf, t=717), ["INV-08", "INV-43"])
    reject([], dict(vault, t=None), ["INV-02", "INV-24"])
    reject([], dict(vault, t=717, duration_min=1), ["INV-08", "INV-45"])
    booked = dict(vault, t=0)
    # F and N2 are already occupied. N1 is still free in either participant role.
    reject([booked], dict(vault, t=1, event_id="evt.next", witness_actor_id=n1), ["INV-08"])
    reject([booked], dict(vault, t=1, event_id="evt.next", actor_id=n1), ["INV-45"])
    reject([booked], dict(vault, t=1, event_id="evt.next"), ["INV-08", "INV-45"])
    swapped = dict(vault, t=5, event_id="evt.next", actor_id=n2, witness_actor_id=f)
    assert len(run([booked, swapped]).ledger) == 2
    reject([dict(booked, actor_id=n1, witness_actor_id=f)], dict(ordinary, t=1), ["INV-08"])
    bad = dict(booked, counted_qty=2)
    retry = dict(booked, event_id="evt.retry")
    assert run([bad, retry], expected=[["INV-45"]]) == run([retry])
    assert run([bad, booked], expected=[["INV-45"], ["INV-22"]]) == run([])


def check_cs_openings(work, paths, openings, formulary):
    opening = json.loads(openings["normal"].read_bytes())
    rows = json.loads(formulary.read_bytes())
    base = json.loads((ROOT / "opening.json").read_bytes())
    candidate, companion = work / "input_a", work / "input_b"
    log = work / "rejections.jsonl"
    log.unlink(missing_ok=True)
    log.write_bytes(b"preserve existing output\n")

    def fails(data, drugs=rows):
        candidate.write_text(json.dumps(data))
        companion.write_text(json.dumps(drugs))
        assert load(candidate, companion) is None
        run = cli(work / "absent.jsonl", "--opening", candidate, "--formulary", companion)
        assert (run.returncode, run.stdout, run.stderr) == (1, b"INV-23 FAIL\n", b""), (data, drugs)
        assert log.read_bytes() == b"preserve existing output\n"

    fails(base)
    fails(opening, rows[:-1])
    unpaired = opening.copy()
    del unpaired["vault"]
    fails(unpaired)
    fails(dict(opening, vault=[dict(drug_id="drug.trap", qty=3)]))
    fails(dict(opening, vault=[dict(drug_id="drug.unknown", qty=3)]))
    for key in ("vault", "shelf"):
        original = opening[key]
        for altered in (original[:-1], original + original[-1:], original[-1],
                        original[:-1] + [dict(original[-1], extra=True)]):
            fails(dict(opening, **{key: altered}))
        for qty in (-1, True, 1.0):
            fails(dict(opening, **{key: original[:-1] + [dict(original[-1], qty=qty)]}))
    for change in (dict(controlled=False), dict(controlled=1), dict(controlled="true"), dict(schedule="CIII"),
                   dict(extra=1), dict(drug_id="drug.trap"), dict(dose_ceiling=True)):
        fails(opening, rows[:-1] + [dict(rows[-1], **change)])
    fails(opening, rows + rows[-1:])
    fails(dict(opening, restock_schedule=opening["restock_schedule"] + [dict(t=350, drug_id=CS, qty=1)]))

    # The same spelling on an ordinary six-field row carries no controlled status.
    unmarked = rows[-1].copy()
    del unmarked["controlled"], unmarked["schedule"]
    fails(opening, rows[:-1] + [unmarked])
    candidate.write_text(json.dumps(unpaired))
    companion.write_text(json.dumps(rows[:-1] + [unmarked]))
    assert load(candidate, companion).vault == {}
    shelf = dict(event_id="evt.ordinary", t=0, event_type="waste_shelf", drug_id=CS,
                 actor_id="actor.pharmacist.01", duration_min=5, qty=1)
    assert not replay(write_events(work / "unmarked.jsonl", [shelf]), candidate, companion).rejections

    place = json.loads((ROOT / "scenarios/place_opening.json").read_bytes())
    resource = json.loads((ROOT / "scenarios/resource_opening.json").read_bytes())
    combined = dict(opening, beds=place["beds"], resources=resource["resources"],
                    shelf=opening["shelf"] + [next(row for row in resource["shelf"] if row["drug_id"] == BLOOD)])
    candidate.write_text(json.dumps(combined))
    companion.write_text(json.dumps(rows))
    state = load(candidate, companion)
    assert state.resources.keys() == {BLOOD} and state.vault == {CS: 3} and state.place_of["bed.icu.01"] == "icu"
    normal = replay(paths["normal"], candidate, companion)
    assert not normal.rejections
    admit, _, _, _, _, waste, obs = normal.lines[:7]
    unstable = dict(obs, t=380, stable=False, observation_id="obs.unstable", event_id="evt.unstable")
    transfer = dict(admit, t=380, event_id="evt.transfer", bed_id="bed.icu.01")
    prefix = normal.lines[:5] + [unstable, transfer]
    baseline = replay(write_events(work / "before.jsonl", prefix), candidate, companion)
    assert baseline.state.doses["dose.001"]["still_in_custody_mg"] == 1
    wrong_bed = replay(write_events(work / "bad_bed.jsonl", prefix + [waste]), candidate, companion)
    assert [r["invariant_ids"] for r in wrong_bed.rejections] == [["INV-32"]] and wrong_bed.state == baseline.state
    moved = replay(write_events(work / "moved.jsonl", prefix + [dict(waste, bed_id="bed.icu.01")]), candidate, companion)
    assert not moved.rejections and moved.state.bedside(CS) == 0 and moved.state.beds["bed.icu.01"] == "episode.001"
    check_cs_conservation(moved.state)


def fixture_completion(state):
    markers = []
    if not state.handoff_applied:
        transfers = []
        for sender, receiver in ((A, D), (B, C), (DAY_F, NIGHT_F)):
            arrays = {kind: sorted(key for key, owner in owners.items() if owner == sender)
                      for kind, owners in state.owner_maps()}
            transfers.append(dict(from_actor_id=sender, to_actor_id=receiver, **arrays))
        markers.append(dict(event_id="evt.finish.exchange", t=720, event_type="shift_handoff",
                            actor_id=NIGHT_P, duration_min=0, transfers=transfers))
    if not state.shift_closed:
        markers.append(dict(event_id="evt.finish.close", t=1440, event_type="shift_change",
                            actor_id=NIGHT_P, duration_min=0))
    return markers


def check_shift_fixture(path, opening, result, run, label):
    index, t = {"INV-46": (0, 720), "INV-47": (1, 720), "INV-48": (1, 1439)}[label]
    event_id = "evt.fx." + label[-2:]
    record = shift_rejection(index, event_id, t, label)
    assert result.rejections == [record]
    check_report_ids(run.stdout, SHIFT_IDS)
    prefix = result.lines[:-1]
    clean = replay(write_events(path, prefix), opening)
    assert clean.rejections == [] and result.state == clean.state
    expected = f"{label} FAIL {event_id}" + (",EOF" if label == "INV-48" else "")
    assert expected.encode() in run.stdout.splitlines()
    if label != "INV-48":
        assert b"INV-48 FAIL EOF" in run.stdout.splitlines()

    repair = deepcopy(result.lines[-1])
    del repair["expect_reject"]
    if label == "INV-46":
        repair["transfers"].insert(1, dict(from_actor_id=B, to_actor_id=C, beds=[], doses=[], orders=[]))
    elif label == "INV-47":
        assert clean.state.bed_owners == {"bed.ms.01": A}
        repair["transfers"][0]["beds"] = ["bed.ms.01"]
    else:
        assert clean.state.handoff_applied and not clean.state.shift_closed
        repair["t"] = 1440
    fixed = replay(write_events(path, prefix + [repair]), opening)
    assert not fixed.rejections and fixed.state.ledger == prefix + [repair]
    assert fixed.state.handoff_applied and fixed.state.shift_closed == (label == "INV-48")
    assert fixed.state.intervals == {} and fixed.state.dose_owners == fixed.state.order_owners == {}
    assert fixed.state.bed_owners == ({"bed.ms.01": D} if label == "INV-47" else {})
    assert fixed.state.beds == clean.state.beds and fixed.state.episodes == clean.state.episodes
    assert fixed.state.shelf == clean.state.shelf == fixed.state.opening
    for source in (result, fixed):
        write_events(path, source.lines + fixture_completion(source.state))
        run = cli(path, "--opening", opening)
        assert run.returncode == int(bool(source.rejections)) and run.stderr == b""
        check_report_ids(run.stdout, SHIFT_IDS)
        failures = [line for line in run.stdout.splitlines() if b" FAIL" in line]
        assert failures == ([f"{label} FAIL {event_id}".encode()] if source.rejections else [])
        assert replay(path, opening).rejections == source.rejections


def check_shift_trace(state, opening, stress):
    trace = load(opening, ROOT / "formulary.json")
    intervals = {}
    short, trap = "drug.short", "drug.trap"
    given = set()
    for event in [None, *state.ledger]:
        if event:
            kind, t, actor = event["event_type"], event["t"], event["actor_id"]
            if kind == "shift_handoff":
                assert trace.bed_owners == {"bed.ms.01": A} and not trace.order_owners
                doses = ["dose.short", "dose.trap"] if stress else ["dose.trap"]
                assert trace.dose_owners == dict.fromkeys(doses, DAY_F)
                assert trace.shelf == {short: 0, trap: 5, "drug.premix": 1}
                assert (trace.bedside(short), trace.bedside(trap)) == (int(stress), 1)
                assert sum(len(row[k]) for row in event["transfers"] for k in ("beds", "doses", "orders")) == 2 + stress
            if kind == "release_bed":
                assert trace.exit_met(trace.episodes["episode.001"], t)
                assert trace.latest_visible("pt.001", t)["observation_id"] == "obs.001"
            trace.apply(event)
            if event["duration_min"]:
                interval = (t, t + event["duration_min"])
                _, start, end = trace.roster[actor]
                assert start <= interval[0] < interval[1] <= end
                booked = intervals.setdefault(actor, [])
                assert not booked or booked[-1][1] <= t
                booked.append(interval)
            if kind == "administer":
                given.add((event["order_id"], event["slot_id"]))
                assert trace.doses[event["dose_id"]]["late"] == (stress and event["drug_id"] == short)
        assert trace.intervals == intervals
        assert trace.handoff_applied == bool(events_of(trace, "shift_handoff"))
        assert trace.shift_closed == bool(events_of(trace, "shift_change"))
        assert not conservation_fails(trace, {}, None)
        drug_moves = events_of(trace, "restock", "dispense", "administer")
        for drug in trace.opening:
            moves = [e["event_type"] for e in drug_moves if e["drug_id"] == drug]
            assert trace.shelf[drug] == trace.opening[drug] + moves.count("restock") - moves.count("dispense")
            assert trace.bedside(drug) == moves.count("dispense") - moves.count("administer")
        pharmacist = NIGHT_F if trace.handoff_applied else DAY_F
        assert trace.order_owners == {k: pharmacist for k, o in trace.orders.items() if o["state"] == "pending_verify"}
        assert trace.dose_owners == {k: pharmacist for k, d in trace.doses.items() if d["state"] == "dispensed"}
        assert trace.bed_owners == {k: D if trace.handoff_applied else A for k, ep in trace.beds.items() if ep}
        for bed in trace.bed_owners:
            episode = trace.episodes[trace.beds[bed]]
            assert (bed, episode["bed_id"], episode["patient_id"]) == ("bed.ms.01", bed, "pt.001")
        for dose in trace.doses.values():
            order = trace.orders[dose["order_id"]]
            assert (dose["patient_id"], dose["episode_id"], dose["drug_id"]) == ("pt.001", "episode.001", order["drug_id"])
        assert given == {(d["order_id"], d["slot_id"]) for d in trace.doses.values() if d["state"] == "administered"}
        visible = trace.latest_visible("pt.001", event["t"] if event else 0)
        assert bool(visible and visible["stable"]) == bool(events_of(trace, "observe"))
    assert trace == state and trace.handoff_applied and trace.shift_closed
    assert given == {("order.short", "slot.01"), ("order.trap", "slot.01")}
    assert trace.peak == 1 and trace.episodes["episode.001"]["state"] == "closed"
    assert trace.beds == dict.fromkeys(BED_IDS) and not trace.misses
    assert intervals[DAY_F] == [(650, 660), (660, 670), (710, 715) if stress else (680, 685), (715, 720)]
    assert intervals[D] == ([(720, 735), (740, 755)] if stress else [(740, 755)])
    assert len(events_of(trace, "administer")) == 2 and len(intervals[D]) == (2 if stress else 1)
    assert sum(end - start for start, end in intervals[D]) == (30 if stress else 15)
    give, = [e for e in events_of(trace, "administer") if e["drug_id"] == short]
    assert give["t"] - trace.orders["order.short"]["slots"][0]["due_t"] == (25 if stress else 0)


def check_shift_scenarios(work):
    sources = ROOT / "scenarios"
    for source in sources.glob("shift_*"):
        (work / source.name).write_bytes(source.read_bytes())
    paths = {name: work / f"shift_{name}.jsonl" for name in ("normal", "stress", "illegal")}
    openings = {name: work / ("shift_opening" + ("" if name == "normal" else "_" + name) + ".json")
                for name in paths}
    base = json.loads((ROOT / "opening.json").read_bytes())
    base["shift"]["end"] = 1440
    base["shelf"][0]["qty"] = 0
    base["night_actors"] = [dict(actor_id=actor, role=role, shift_start=720, shift_end=1440)
                            for actor, role in ((NIGHT_P, "prescriber"), (NIGHT_F, "pharmacist"), (C, "nurse"), (D, "nurse"))]
    for name, path in openings.items():
        base["restock_schedule"][0]["t"] = 710 if name == "stress" else 680
        assert json.loads(path.read_bytes()) == base
    expected = [shift_rejection(i, "evt.shift." + suffix, t, *labels) for i, suffix, t, labels in (
        (9, "orphan", 720, ["INV-47"]), (10, "off", 720, ["INV-47"]), (11, "double", 720, ["INV-47"]),
        (13, "day", 730, ["INV-48"]), (18, "early", 1439, ["INV-48"]), (20, "after", 1441, ["INV-02", "INV-28"]))]
    results = {}
    for name, path in paths.items():
        assert path.read_bytes().splitlines(True)[:5] == paths["normal"].read_bytes().splitlines(True)[:5]
        records = expected if name == "illegal" else []
        runs = []
        for _ in range(2):
            run = cli(path, "--opening", openings[name], "--formulary", ROOT / "formulary.json")
            assert (run.returncode, run.stderr) == (0, b""), (name, run.stdout, run.stderr)
            check_report_ids(run.stdout, SHIFT_IDS)
            for line, label in zip(run.stdout.splitlines(), SHIFT_IDS):
                failed = [r["event_id"] for r in records if label in r["invariant_ids"]]
                status = "FAIL " + ",".join(failed) if failed else "PASS"
                assert line == f"{label} {status}".encode()
            tail = (f"REJECTIONS {len(records)}\nSCENARIO SHIFT_{name.upper()} PASS\nPEAK OCCUPIED BEDS 1\n"
                    + "FINAL BEDS " + " ".join(bed + "=empty" for bed in BED_IDS) + "\n"
                    + "EPISODES open=0 bed_released=0 closed=1\nSTOCK drug.premix shelf=1 bedside=0\n"
                    + "STOCK drug.short shelf=0 bedside=0\nSTOCK drug.trap shelf=5 bedside=0\nMISSES 0\nREFUSALS 0\n")
            assert run.stdout.endswith(tail.encode())
            result = replay(path, openings[name])
            raw = (work / "rejections.jsonl").read_bytes()
            assert raw == b"".join((json.dumps(r, separators=(",", ":")) + "\n").encode() for r in records)
            assert result.rejections == records and len(result.state.ledger) == 15
            runs.append((run.stdout, raw, result.state))
        assert runs[0] == runs[1]
        check_shift_trace(result.state, openings[name], name == "stress")
        results[name] = result
    illegal = results["illegal"]
    pruned = write_events(work / "pruned_shift.jsonl", [e for e in illegal.lines if "expect_reject" not in e])
    clean = replay(pruned, openings["illegal"])
    assert not clean.rejections and clean.state == illegal.state == results["normal"].state
    return paths, openings, results


def shift_probe(path, opening, prefix, proposal, ids, retry=None):
    baseline = replay(write_events(path, prefix), opening)
    assert not baseline.rejections
    proposal = dict(proposal, event_id="evt.probe")
    result = replay(write_events(path, prefix + [proposal]), opening)
    assert [(r["index"], r["event_id"], r["invariant_ids"]) for r in result.rejections] == [
        (len(prefix), "evt.probe", ids)], result.rejections
    assert result.state == baseline.state
    if retry:
        repaired = dict(retry, event_id="evt.repair")
        retried = replay(write_events(path, prefix + [proposal, repaired]), opening)
        assert retried.rejections == result.rejections and retried.state.ledger == prefix + [repaired]


def check_shift_mutations(work, normal, opening):
    path = work / "probe.jsonl"
    handoff, give, obs = normal[9:12]
    end = normal[-1]
    manifest = handoff["transfers"]

    def probe(count, proposal, ids, retry=None):
        shift_probe(path, opening, normal[:count], proposal, ids, retry)

    for i, field, value, ids in (
            (0, "beds", [], ["INV-47"]), (2, "doses", [], ["INV-47"]),
            (0, "to_actor_id", B, ["INV-47"]), (0, "to_actor_id", NIGHT_F, ["INV-47"]),
            (0, "to_actor_id", "unknown", ["INV-47"]), (1, "to_actor_id", DAY_F, ["INV-47"]),
            (2, "doses", ["dose.trap"] * 2, ["INV-47"]), (2, "doses", ["dose.short", "dose.trap"], ["INV-47"]),
            (0, "to_actor_id", {}, ["INV-24"]), (1, "orders", None, ["INV-24"])):
        transfers = deepcopy(manifest)
        if value is None:
            del transfers[i][field]
        else:
            transfers[i][field] = value
        probe(9, dict(handoff, transfers=transfers), ids, handoff)
    misplaced = deepcopy(manifest)
    misplaced[1]["beds"], misplaced[0]["beds"] = misplaced[0]["beds"], []
    for transfers, ids in ((misplaced, ["INV-47"]), (manifest[::2], ["INV-46"]),
                           (manifest[1:], ["INV-46", "INV-47"]), (manifest + manifest[1:2], ["INV-46"])):
        probe(9, dict(handoff, transfers=transfers), ids)
    probe(9, dict(handoff, actor_id=NIGHT_F), ["INV-07"])
    probe(9, dict(handoff, actor_id="missing"), ["INV-07"])
    probe(9, dict(handoff, actor_id=DAY_P), ["INV-48"])
    probe(9, dict(handoff, shelf=1, extra=True), ["INV-16", "INV-24"])
    bad_plan = dict(handoff, event_id="evt.parse", transfers=manifest[1:])
    for original, replacement, ids in (('"beds":[]', '"beds":[],"beds":[]', ["INV-24"]),
                                       ('"duration_min":0', '"duration_min":0.0', ["INV-08", "INV-24"])):
        write_events(path, normal[:9])
        raw = json.dumps(bad_plan, separators=(",", ":"))
        assert original in raw
        with path.open("a") as stream:
            stream.write(raw.replace(original, replacement, 1) + "\n")
        result = replay(path, opening)
        assert [r["invariant_ids"] for r in result.rejections] == [ids]
        assert result.state.ledger == normal[:9] and not result.state.handoff_applied
    probe(9, dict(obs, actor_id=NIGHT_P, t=720), ["INV-48"], handoff)
    probe(9, dict(handoff, t=5000), ["INV-02"], handoff)
    probe(9, dict(handoff, t=719), ["INV-48"], handoff)
    probe(9, dict(end, t=720), ["INV-48"], handoff)
    probe(10, handoff, ["INV-47", "INV-48"])
    probe(8, dict(normal[8], t=716), ["INV-08"])
    shelf = dict(event_type="waste_shelf", actor_id=DAY_F, duration_min=5, qty=1, drug_id="drug.trap", t=720)
    probe(10, shelf, ["INV-08", "INV-48"])
    probe(10, dict(give, actor_id=C), ["INV-47"], give)
    probe(10, dict(obs, actor_id=C), ["INV-47"])
    probe(14, dict(end, t=1439), ["INV-48"], end)
    probe(15, end, ["INV-28"])
    after = dict(normal[0], event_type="refuse_entry", patient_id="pt.after", episode_id="episode.after",
                 t=1441, actor_id=NIGHT_P, reason="no_need", problem="")
    probe(15, after, ["INV-02", "INV-28"])
    bad = dict(handoff, transfers=manifest[1:], event_id="evt.consumed")
    evidence = normal[:9] + [bad, dict(handoff, event_id="evt.consumed"), handoff]
    result = replay(write_events(path, evidence), opening)
    assert [r["invariant_ids"] for r in result.rejections] == [["INV-46", "INV-47"], ["INV-22"]]
    assert result.state.ledger == normal[:10]
    legacy = replay(write_events(path, [handoff]))
    assert legacy.rejections[0]["invariant_ids"] == ["INV-02", "INV-07", "INV-24"]


def check_shift_pending(work, normal, opening):
    path = work / "pending.jsonl"
    data = json.loads(opening.read_bytes())
    data["restock_schedule"][0]["t"] = 1439
    opening = work / "late_opening.json"
    opening.write_text(json.dumps(data))
    admit = normal[0]
    order = dict(normal[1], slots=[dict(slot_id="slot.01", due_t=1439)])
    obs = dict(normal[11], t=710, actor_id=A, collection_t=710, known_t=1439)
    prefix = [admit, order, obs]
    before = replay(write_events(path, prefix), opening)
    assert not before.rejections and before.state.order_owners == {"order.short": DAY_F}
    handoff = fixture_completion(before.state)[0]
    missing = deepcopy(handoff)
    missing["transfers"][2]["orders"] = []
    shift_probe(path, opening, prefix, missing, ["INV-47"], handoff)
    prefix.append(handoff)
    exchanged = replay(write_events(path, prefix), opening)
    assert not exchanged.rejections and exchanged.state.order_owners == {"order.short": NIGHT_F}
    verify = dict(normal[3], actor_id=NIGHT_F, t=720)
    for decision in (verify, dict(verify, event_type="hold", reason="review", duration_min=0),
                     dict(verify, event_type="discontinue", reason="finished", duration_min=0)):
        result = replay(write_events(path, prefix + [decision]), opening)
        assert not result.rejections and not result.state.order_owners
    supply = dict(normal[5], t=1439, actor_id=NIGHT_F)
    result = replay(write_events(path, prefix + [verify, supply, normal[-1]]), opening)
    assert not result.rejections and result.state.shift_closed and result.state.shelf["drug.short"] == 1
    assert result.state.latest_visible("pt.001", 1438) is None
    assert result.state.latest_visible("pt.001", 1439)["observation_id"] == "obs.001"
    for value, ids in ((1440, ["INV-26"]), (True, ["INV-24", "INV-26"])):
        shift_probe(path, opening, [admit], dict(order, slots=[dict(slot_id="slot.01", due_t=value)]), ids)
    for value, ids in ((1441, ["INV-26"]), (True, ["INV-24", "INV-26"])):
        shift_probe(path, opening, [admit], dict(order, stop_min=value), ids)
    for value in (1440, True):
        shift_probe(path, opening, [admit], dict(obs, known_t=value), ["INV-33"])


def check_shift_extensions(work, normal, opening):
    path = work / "extension.jsonl"
    data = json.loads(opening.read_bytes())
    resource = json.loads((ROOT / "scenarios/resource_opening.json").read_bytes())
    data["resources"] = resource["resources"]
    data["shelf"].append(next(row for row in resource["shelf"] if row["drug_id"] == BLOOD))
    data["beds"] = json.loads((ROOT / "scenarios/place_opening.json").read_bytes())["beds"][::-1]
    for key, extra in (("actors", "z.day"), ("night_actors", "z.night")):
        data[key].append(dict(data[key][-1], actor_id=extra))
        data[key].reverse()
    opening = work / "extended_shift.json"
    opening.write_text(json.dumps(data))

    def accepted(rows):
        result = replay(write_events(path, rows), opening)
        assert not result.rejections, result.rejections
        return result.state

    ward, icu = "bed.ms.02", "bed.icu.01"
    admit = dict(normal[0], bed_id=ward, exit_predicate=dict(normal[0]["exit_predicate"], required_slot_count=1))
    order = dict(normal[2], drug_id=BLOOD, route="iv", dose_unit="unit")
    issue = dict(normal[8], drug_id=BLOOD, bed_id=ward)
    prefix = [admit, order, normal[4], issue]
    before = accepted(prefix)
    assert before.bed_owners == {ward: "z.day"} and before.dose_owners == {"dose.trap": DAY_F}
    unstable = dict(normal[11], t=716, actor_id="z.day", stable=False, observation_id="obs.unstable", event_id="evt.unstable")
    transfer = dict(admit, t=717, bed_id=icu, event_id="evt.transfer")
    prefix.extend([unstable, transfer])
    moved = accepted(prefix)
    assert moved.bed_owners == {icu: "z.day"} and moved.beds[ward] is None
    assert moved.dose_owners == before.dose_owners and moved.doses == before.doses
    handoff = fixture_completion(moved)[0]
    handoff["transfers"].append(dict(from_actor_id="z.day", to_actor_id=D, beds=[icu], doses=[], orders=[]))
    prefix.append(handoff)
    night = accepted(prefix)
    assert night.bed_owners == {icu: D} and night.dose_owners == {"dose.trap": NIGHT_F} and night.doses == before.doses
    give = dict(normal[10], t=720, bed_id=icu, route="iv", drug_id=BLOOD)
    shift_probe(path, opening, prefix, dict(give, bed_id=ward), ["INV-10", "INV-32"], give)
    move = {k: v for k, v in give.items() if k not in ("slot_id", "order_id", "dose", "route")}
    for kind, actor in (("return", NIGHT_F), ("waste_bedside", D)):
        disposition = dict(move, event_type=kind, duration_min=5, actor_id=actor)
        state = accepted(prefix + [disposition])
        assert not state.dose_owners and state.bedside(BLOOD) == 0
        if kind == "waste_bedside":
            shift_probe(path, opening, prefix, dict(disposition, actor_id=C), ["INV-47"])
    miss = dict(event_type="miss", duration_min=0, t=720, actor_id=C, order_id="order.trap", slot_id="slot.01",
                episode_id="episode.001", patient_id="pt.001")
    shift_probe(path, opening, prefix, miss, ["INV-42", "INV-47"])
    prefix.extend([give, dict(normal[11], t=735), dict(normal[12], t=736, bed_id=icu), dict(normal[13], t=736)])
    closed = accepted(prefix)
    assert not closed.bed_owners and not closed.dose_owners and closed.episodes["episode.001"]["state"] == "closed"
    reuse = dict(admit, t=737, actor_id=NIGHT_P, patient_id="pt.002", episode_id="ep.002", event_id="evt.reuse",
                 bed_id=icu, baseline={"unstable": True})
    arrival = dict(reuse, bed_id=ward, baseline={}, patient_id="pt.003", episode_id="ep.003", event_id="evt.arrive")
    new_order = dict(order, t=738, actor_id=NIGHT_P, start_min=738, order_id="order.new", event_id="evt.order.new",
                     patient_id="pt.003", episode_id="ep.003")
    prefix.extend([reuse, arrival, new_order])
    state = accepted(prefix)
    assert state.bed_owners == {icu: C, ward: "z.night"} and state.order_owners == {"order.new": NIGHT_F}
    night_issue = dict(issue, event_id="evt.new.issue", t=750, actor_id=NIGHT_F, dose_id="dose.new",
                       patient_id="pt.003", episode_id="ep.003", order_id="order.new")
    prefix.extend([dict(normal[4], event_id="evt.new.verify", actor_id=NIGHT_F, t=740, order_id="order.new"), night_issue])
    assert accepted(prefix).dose_owners == {"dose.new": NIGHT_F}


def check_shift_openings(work, opening):
    data = json.loads(opening.read_bytes())
    candidate = work / "candidate.json"
    log = work / "rejections.jsonl"
    log.write_bytes(b"existing output\n")
    formulary = ROOT / "formulary.json"

    def stop(raw, drugs=formulary):
        candidate.write_text(raw)
        assert load(candidate, drugs) is None
        run = cli(work / "absent.jsonl", "--opening", candidate, "--formulary", drugs)
        assert (run.returncode, run.stdout, run.stderr) == (1, b"INV-23 FAIL\n", b"")
        assert log.read_bytes() == b"existing output\n"

    for key in ("actors", "night_actors"):
        rows = data[key]
        for invalid in (None, {}, [], rows[1:], rows[:1] + rows[2:], rows[:-1], rows + rows[-1:],
                        rows + [dict(rows[0], actor_id="second.prescriber")]):
            stop(json.dumps(dict(data, **{key: invalid})))
        for change in (dict(shift_start=1), dict(shift_end=719),
                       dict(shift_start=rows[0]["shift_end"], shift_end=rows[0]["shift_start"]),
                       dict(shift_start=False), dict(shift_end=720.0), dict(shift_end="1440"),
                       dict(actor_id="invalid id"), dict(role={}), dict(extra=0)):
            stop(json.dumps(dict(data, **{key: [dict(rows[0], **change)] + rows[1:]})))
    stop(json.dumps(dict(data, night_actors=[dict(data["night_actors"][0], actor_id=DAY_P)] + data["night_actors"][1:])))
    stop(json.dumps({k: v for k, v in data.items() if k != "night_actors"}))
    for change in (dict(shift=dict(start=False, end=1440)), dict(shift=dict(start=0, end=1440.0)),
                   dict(extra=True), dict(vault=[]), dict(vault=[dict(drug_id=CS, qty=3)])):
        stop(json.dumps(dict(data, **change)))
    for minute in (-1, 1440, True):
        stop(json.dumps(dict(data, restock_schedule=[dict(data["restock_schedule"][0], t=minute)])))
    stop(json.dumps(data).replace('"shift_start": 720', '"shift_start": 720, "shift_start": 720', 1))
    marked = ROOT / "scenarios/cs_formulary.json"
    cs_stock = dict(data, shelf=data["shelf"] + [dict(drug_id=CS, qty=1)])
    stop(json.dumps(cs_stock), marked)
    stop(json.dumps(dict(cs_stock, vault=[dict(drug_id=CS, qty=3)])), marked)

    sources = ROOT / "scenarios"
    for path in sorted(sources.glob("*opening*.json")) + [ROOT / "opening.json"]:
        if path.name.startswith("shift_"):
            continue
        state = load(path, sources / "cs_formulary.json" if path.name.startswith("cs_") else formulary)
        check_legacy_crew(state)
    for stem in ("smoke", "normal", "stress", "illegal", "lab_normal", "lab_delay", "lab_illegal"):
        check_legacy_crew(replay(sources / (stem + ".jsonl")).state)
    for family in ("place", "resource", "cs"):
        for name in ("normal", "stress", "illegal"):
            path = sources / f"{family}_{name}.jsonl"
            initial = sources / (family + "_opening" + ("" if name == "normal" else "_" + name) + ".json")
            check_legacy_crew(replay(path, initial, sources / "cs_formulary.json" if family == "cs" else formulary).state)


def check_shift_siblings(work, paths, openings, results):
    log = work / "rejections.jsonl"

    def verdict(name, passes, opening=None):
        run = cli(paths[name], "--opening", opening or openings[name])
        assert run.returncode == int(not passes) and run.stderr == b"", (name, run.stdout, run.stderr)
        assert f"SCENARIO SHIFT_{name.upper()} {'PASS' if passes else 'FAIL'}\n".encode() in run.stdout
        return [json.loads(row) for row in log.read_bytes().splitlines()]

    for name, other in (("normal", "stress"), ("stress", "normal")):
        records = verdict(name, False, openings[other])
        assert records[0]["index"] == 5 and records[0]["event_id"] == "evt.shift.supply"
        assert records[0]["invariant_ids"] == ["INV-21"] and records[1]["invariant_ids"] == ["INV-14", "INV-16"]
        sibling = paths[other]
        original = sibling.read_bytes()
        sibling.unlink()
        assert verdict(name, name == "normal") == []
        sibling.symlink_to(work / "absent.jsonl")
        assert verdict(name, False) == []
        sibling.unlink()
        sibling.mkdir()
        assert verdict(name, False) == []
        sibling.rmdir()
        sibling.write_bytes(original)

        initial = openings[other]
        content = initial.read_bytes()
        initial.unlink()
        assert verdict(name, False) == []
        initial.write_text("{}")
        assert verdict(name, False) == []
        initial.write_bytes(content)
        for source in (sibling, initial):
            log.unlink()
            os.link(source, log)
            before = source.read_bytes()
            run = cli(paths[name], "--opening", openings[name])
            assert run.returncode == 2 and run.stdout == b"" and b"would overwrite the rejection log" in run.stderr
            assert source.read_bytes() == log.read_bytes() == before
            log.unlink()
            assert verdict(name, True) == []

    for name in ("normal", "stress"):
        altered = deepcopy(results[name].lines)
        altered[1]["slots"][0]["due_t"] = 696
        write_events(paths[name], altered)
        assert verdict("normal", False) == verdict("stress", False) == []
    for name in ("normal", "stress"):
        write_events(paths[name], results[name].lines)
    illegal = results["illegal"]
    for idx, change in ((9, dict(expect_reject="INV-46")), (13, dict(name="different"))):
        altered = illegal.lines.copy()
        altered[idx] = dict(altered[idx], **change)
        write_events(paths["illegal"], altered)
        assert verdict("illegal", False) == illegal.rejections
    write_events(paths["illegal"], illegal.lines)


def check_shift_eof(work, normal, opening):
    path = work / "prefix.jsonl"
    log = work / "rejections.jsonl"
    for target in (path, work / "shift_normal.jsonl"):
        for count in (0, 9, 14):
            rows = normal[:count]
            result = replay(write_events(target, rows), opening)
            assert not result.rejections and result.state.ledger == rows
            assert result.state.handoff_applied == (count == 14) and not result.state.shift_closed
            run = cli(target, "--opening", opening)
            assert run.returncode == 1 and run.stderr == b"" and log.read_bytes() == b""
            assert b"INV-48 FAIL EOF\nREJECTIONS 0\n" in run.stdout
            if target != path:
                assert b"SCENARIO SHIFT_NORMAL FAIL\n" in run.stdout
        write_events(target, normal)
    early = dict(normal[-1], event_id="evt.early", t=1439)
    for markers, labels in (([early], "evt.early,EOF"), ([early, normal[-1]], "evt.early")):
        result = replay(write_events(path, normal[:-1] + markers), opening)
        assert result.rejections == [shift_rejection(14, "evt.early", 1439, "INV-48")]
        assert result.state.shift_closed == (len(markers) == 2)
        run = cli(path, "--opening", opening)
        assert run.returncode == 1 and run.stderr == b""
        assert f"INV-48 FAIL {labels}\nREJECTIONS 1\n".encode() in run.stdout
    write_events(path, normal)
    run = cli(path, "--opening", opening)
    assert run.returncode == 0 and run.stderr == b"" and b"SCENARIO" not in run.stdout
    write_events(path, normal[:1])
    run = cli(path)
    assert run.returncode == 0 and run.stderr == b"" and b"EOF" not in run.stdout and log.read_bytes() == b""


def main():
    assert (ROOT / "scenarios" / "rejections.jsonl").read_bytes() == b""
    with tempfile.TemporaryDirectory(dir=ROOT / "tests") as directory:
        work = Path(directory)
        check_fixtures(work)
        smoke = smoke_and_scenarios(work)
        check_phase1_compatibility(work)
        check_inv02_max_accepted_t(work, smoke)
        check_duplicate_discontinue(work)
        check_mutations(work, smoke)
        check_review_regressions(work, smoke)
        check_two_slot_exit(work, smoke)
        check_cli_hardening(work, smoke)
        check_conservation(work, smoke)
        check_lab_scenarios(work)
        check_lab_visibility(work)
        check_phase2a_compatibility(work)
        openings = check_place_scenarios(work)
        check_place_openings(work, openings)
        check_place_routing(work, openings)
        resources = check_resource_scenarios(work)
        check_normal_with_resource(work, resources["normal"])
        check_resource_openings(work, resources)
        check_resource_custody(work, resources, openings["normal"])
        paths, cs_openings, formulary = check_cs_scenarios(work)
        check_cs_siblings(work, paths, cs_openings, formulary)
        check_cs_mutations(work, paths, cs_openings, formulary)
        check_cs_openings(work, paths, cs_openings, formulary)
        paths, openings, results = check_shift_scenarios(work)
        normal, opening = results["normal"].lines, openings["normal"]
        check_shift_mutations(work, normal, opening)
        check_shift_pending(work, normal, opening)
        check_shift_extensions(work, normal, opening)
        check_shift_openings(work, opening)
        check_shift_siblings(work, paths, openings, results)
        check_shift_eof(work, normal, opening)
        check_record_experiments(work)
        check_rxoptima_exports(work)
        assert (ROOT / "scenarios" / "rejections.jsonl").read_bytes() == b""
    print("FIXTURES 42/42 PASS | SMOKE AND DETERMINISM PASS | SCENARIOS 3/3 PASS | LAB SCENARIOS 3/3 PASS | "
          "PLACE SCENARIOS 3/3 PASS | RESOURCE SCENARIOS 3/3 PASS | MUTATIONS AND CONSERVATION PASS | INV-02 MAX_ACCEPTED_T REGRESSIONS PASS | "
          "INV-28 REGRESSIONS PASS | LAB VISIBILITY REGRESSIONS PASS | PLACE ROUTING REGRESSIONS PASS | RESOURCE CUSTODY REGRESSIONS PASS")

    print("FIXTURES 45/45 PASS | CS SCENARIOS 3/3 PASS")
    print("FIXTURES 48/48 PASS | SHIFT SCENARIOS 3/3 PASS")
    print("FIXTURES 51/51 PASS | RECORD SCENARIOS 3/3 PASS")
    print("FIXTURES 54/54 PASS | RXOPTIMA SCENARIOS 3/3 PASS")


if __name__ == "__main__":
    main()
