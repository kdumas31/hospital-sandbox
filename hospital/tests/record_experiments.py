"""Contracts for the scan-fed record experiment and its isolated clinical replay."""

from copy import deepcopy
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

import check
import record_view as record


ROOT = check.ROOT
SCENARIOS = ROOT / "scenarios"
FIXTURES = ROOT / "fixtures"
RECORD_FIXTURES = {"INV-49.jsonl", "INV-50.jsonl", "INV-51.jsonl", "record_faults_empty.json", "record_faults_51.json"}
RECORD_SCENARIOS = {"record_normal.jsonl", "record_stress.jsonl", "record_illegal.jsonl"}
A, B, F, P = "actor.nurse.01", "actor.nurse.02", "actor.pharmacist.01", "actor.prescriber.01"
DUPLICATE = ["INV-10", "INV-15", "INV-16", "INV-17", "INV-18"]
REASONS = {
    "INV-49": "observed record differs from its permitted projection or targets ground truth",
    "INV-50": "record configuration or request has invalid shape, scope, or reference",
    "INV-51": "accepted medication act lacks its matching scan at reconciliation",
}
PIN = "8efd6830878090dc0b3e699c9a5a686553ebb815848db41683a6cc242293611c"


def data(obj):
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode()


def encoded(rows):
    return b"".join(map(data, rows))


def ledger_bytes(state):
    return b"".join((json.dumps(r, separators=(",", ":"), sort_keys=True, ensure_ascii=True) + "\n").encode("ascii")
                    for r in state.ledger)


def load_rows(path):
    return [json.loads(raw) for raw in BytesIO(path.read_bytes())]


def req(op, eid, t, actor=B, **payload):
    return dict(op=op, event_id=eid, actor_id=actor, t=t, **payload)


def rejected(index, eid, t, label):
    return dict(index=index, event_id=eid, t=t, invariant_ids=[label], reason=label + ": " + REASONS[label])


def gap(eid="evt.011", actor=B, dose="dose.002", t=45):
    return dict(source_id=eid, actor_id=actor, dose_id=dose, t=t, detected_t=min(719, t + 5), invariant_ids=["INV-51"])


def same_truth(left, right):
    assert left == right
    assert ledger_bytes(left) == ledger_bytes(right)


class Case:
    def __init__(self, work):
        self.work = work
        self.events = work / "experiment.jsonl"
        self.faults = work / "faults.json"
        self.clinical = work / "clinical.jsonl"

    def run(self, rows, config, **kwargs):
        stream = rows if isinstance(rows, bytes) else encoded(rows)
        self.events.write_bytes(stream)
        self.faults.write_bytes(data(config))
        result = record.run_experiment(self.events, self.faults, **kwargs)
        clinical, sources = [], []
        for i, raw in enumerate(BytesIO(stream)):
            obj, _ = check.parse(raw)
            if not (isinstance(obj, dict) and "op" in obj and "event_type" not in obj):
                clinical.append(raw)
                sources.append(i)
        self.clinical.write_bytes(b"".join(clinical))
        direct = check.replay(self.clinical)
        same_truth(result.truth.state, direct.state)
        assert result.truth.rejections == direct.rejections and result.source_map == sources
        return result


def cli(events, faults, out, script=ROOT / "record_view.py"):
    return subprocess.run([sys.executable, "-B", str(script), str(events), "--faults", str(faults), "--out", str(out)],
                          capture_output=True)


def twice(work, events, faults, result, code, named=False):
    report = encoded(result.rejections)
    stdout = data(result.metrics) + f"REJECTIONS {len(result.rejections)}\n".encode()
    if named:
        stdout += f"SCENARIO {events.stem.upper()} {'PASS' if code == 0 else 'FAIL'}\n".encode()
    for _ in range(2):
        with tempfile.TemporaryDirectory(dir=work) as directory:
            out = Path(directory)
            run = cli(events, faults, out)
            assert (run.returncode, run.stdout, run.stderr) == (code, stdout, b""), (events, run)
            assert list(out.iterdir()) == [out / "rejections.jsonl"]
            assert (out / "rejections.jsonl").read_bytes() == report


def clipped(config, accepted):
    ids = {r["event_id"] for r in accepted}
    return dict(profile=config["profile"], scans=[s for s in config["scans"] if s["event_id"] in ids],
                faults=[f for f in config["faults"] if "event_id" not in f or f["event_id"] in ids])


def check_prefixes(case, rows, config):
    clinical = [r for r in rows if "event_type" in r]
    baselines = []
    for n in range(len(clinical) + 1):
        case.clinical.write_bytes(encoded(clinical[:n]))
        baselines.append(check.replay(case.clinical).state)
    for faults in [[], *([f] for f in config["faults"]), config["faults"]]:
        active = dict(config, faults=faults)
        traces = {}
        apply = check.State.apply

        def observe(state, event):
            apply(state, event)
            traces.setdefault(id(state), []).append(deepcopy(state))

        with patch.object(check.State, "apply", observe):
            full = case.run(rows, active)
        trace = traces.get(id(full.truth.state), [])
        assert len(trace) == len(baselines) - 1
        for n, baseline in enumerate(baselines):
            if n:
                same_truth(trace[n - 1], baseline)
            part = case.run(clinical[:n], clipped(active, baseline.ledger))
            same_truth(part.truth.state, baseline)
        same_truth(full.truth.state, baselines[-1])


def check_fixtures(case):
    for n in (49, 50, 51):
        label = f"INV-{n}"
        path = FIXTURES / (label + ".jsonl")
        config = json.loads((FIXTURES / ("record_faults_51.json" if n == 51 else "record_faults_empty.json")).read_bytes())
        rows = load_rows(path)
        is_scan = n == 51
        index = 5 if is_scan else 0
        plant = rows[index]
        assert [i for i, r in enumerate(rows) if "expect_reject" in r] == [len(rows) - 1] == [index]
        assert plant["expect_reject"] == label
        check_prefixes(case, rows, config)
        failed = case.run(rows, config)
        assert failed.rejections == [rejected(index, f"rec.fx.{n}", 20 if is_scan else 0, label)]
        assert failed.truth.state.ledger == rows[:index] and not failed.accepted_requests
        assert not failed.publications and not failed.proposals and not failed.views
        assert failed.findings == ([gap("evt.005", A, "dose.001", 15)] if is_scan else [])
        assert list(failed.receipts) == (["evt.004"] if is_scan else [])
        twice(case.work, case.events, case.faults, failed, 1)
        del plant["expect_reject"]
        if n == 49:
            plant["rows"] = []
        elif n == 50:
            plant["fault"]["actor_id"] = B
        else:
            config["faults"] = []
        fixed = case.run(rows, config)
        same_truth(fixed.truth.state, failed.truth.state)
        assert fixed.accepted_requests == [plant] and not fixed.rejections and not fixed.findings
        assert list(fixed.receipts) == (["evt.004", "evt.005"] if is_scan else [])
        assert not fixed.config["faults"]
        if is_scan:
            assert fixed.truth.state.doses["dose.001"]["state"] == "administered"
        twice(case.work, case.events, case.faults, fixed, 0)


def check_scenarios(case):
    columns = {}
    for name, expected in (("normal", (0, 0, None, 0, None, None)),
                           ("stress", (2, 1, 30, 1, 50, 5)), ("illegal", (1, 0, 50, 1, 50, 5))):
        path = SCENARIOS / f"record_{name}.jsonl"
        faults = SCENARIOS / f"record_faults_{name}.json"
        rows, config = load_rows(path), json.loads(faults.read_bytes())
        check_prefixes(case, rows, config)
        result = record.run_experiment(path, faults)
        columns[name] = result
        state = result.truth.state
        assert sha256(ledger_bytes(state)).hexdigest() == PIN
        assert len(state.ledger) == 11 and not result.truth.rejections and result.request_minute == 70
        assert list(result.metrics.items()) == list(zip(
            ("hidden_events", "near_misses", "detection_t", "scan_findings", "first_scan_t", "scan_latency",
             "ground_invariant_ids"), (*expected, DUPLICATE if name == "stress" else [])))
        assert [v["hidden_ids"] for v in result.views] == [
            ["evt.005"] if name == "stress" else [], [] if name == "normal" else ["evt.011"]]
        for v, n in zip(result.views, (5, 7)):
            visible = [r for r in state.ledger[:n] if r["event_id"] not in v["hidden_ids"]]
            assert v["rows"] == visible and v["visible_ids"] == [r["event_id"] for r in visible]
        assert result.findings == ([] if name == "normal" else [gap()])
        assert result.receipts == {r["event_id"]: r for r in config["scans"]
                                   if r["event_id"] != "evt.011" or name == "normal"}
        assert len(result.rejections) == {"normal": 0, "stress": 1, "illegal": 6}[name]
        assert state.intervals == {F: [(0, 10), (10, 15), (35, 40)], A: [(15, 30)], B: [(45, 60)]}
        assert [(d["slot_id"], d["late"], d["state"]) for d in state.doses.values()] == [
            ("slot.01", False, "administered"), ("slot.02", False, "administered")]
        assert state.episodes["episode.001"]["state"] == "closed" and state.shift_closed
        assert state.beds == dict.fromkeys(check.BED_IDS)
        twice(case.work, path, faults, result, 0, named=True)
    normal, stress, illegal = (columns[k] for k in ("normal", "stress", "illegal"))
    for other in (illegal, stress):
        same_truth(normal.truth.state, other.truth.state)
    assert normal.raw == stress.raw
    ledger = normal.truth.state.ledger
    for n, shelf, bed in ((0, 6, 0), (3, 6, 0), (4, 5, 1), (5, 5, 0), (6, 4, 1), (7, 4, 0), (11, 4, 0)):
        case.clinical.write_bytes(encoded(ledger[:n]))
        state = check.replay(case.clinical).state
        assert state.shelf == {"drug.short": 1, "drug.premix": 1, "drug.trap": shelf}
        assert [state.bedside(drug) for drug in ("drug.short", "drug.premix", "drug.trap")] == [0, 0, bed]
    proposal = dict(ledger[4], event_id="rec.decide.proposal", t=30, actor_id=B)
    case.clinical.write_bytes(encoded(ledger[:5] + [proposal]))
    direct = check.replay(case.clinical)
    failure, = direct.rejections
    assert failure["invariant_ids"] == DUPLICATE and stress.rejections == [failure]
    assert stress.proposals == [dict(index=5, proposal=proposal, allowed=False,
                                     invariant_ids=DUPLICATE, reason=failure["reason"])]
    case.clinical.write_bytes(encoded(ledger[:5] + [proposal] + ledger[5:]))
    assert sha256(ledger_bytes(check.replay(case.clinical).state)).hexdigest() == PIN
    return normal, stress, illegal


def check_visibility(case, normal, stress):
    rows, config = normal.lines, stress.config
    lag, miss = config["faults"]
    for faults, counts in (([], (0, 0, 0)), ([lag], (1, 1, 0)), ([miss], (1, 0, 1)), ([miss, lag], (2, 1, 1))):
        r = case.run(rows[:6] + [req("sample", "rec.a", 30, A)] + rows[6:], dict(config, faults=faults))
        assert tuple(r.metrics[k] for k in ("hidden_events", "near_misses", "scan_findings")) == counts
        assert r.views[1]["rows"] == normal.truth.state.ledger[:5]
    ordered = case.run(rows, dict(config, scans=config["scans"][::-1], faults=config["faults"][::-1]))
    for attr in ("views", "proposals", "metrics", "receipts", "findings"):
        assert getattr(stress, attr) == getattr(ordered, attr)
    samples = [req("sample", "rec.34", 34), req("sample", "rec.35", 35), req("sample", "rec.a", 35, A)]
    for fault in (lag, dict(kind="omit_mar", actor_id=B, event_id="evt.005")):
        r = case.run(rows[:6] + samples + rows[6:], dict(config, faults=[fault]))
        assert [v["hidden_ids"] for v in r.views[:4]] == [
            ["evt.005"], ["evt.005"], [] if fault == lag else ["evt.005"], []]
        assert r.views[2 if fault == lag else 3]["rows"] == rows[:5]
        assert [p["invariant_ids"] for p in r.proposals] == [DUPLICATE]
    r = case.run(rows, dict(config, faults=[dict(miss, actor_id=F, event_id="evt.004")]))
    assert not r.proposals and r.findings == [gap("evt.004", F, "dose.001", 10)]
    assert all(v["hidden_ids"] == ["evt.004"] for v in r.views)
    r = case.run(rows[:4], dict(config, scans=[], faults=[]))
    assert not r.views and not r.rejections and r.findings == [gap("evt.004", F, "dose.001", 10)]
    end = dict(rows[3], t=715)
    r = case.run(rows[:3] + [end], dict(config, scans=[], faults=[]))
    assert r.findings == [gap("evt.004", F, "dose.001", 715)]
    stop = dict(event_id="evt.stop", event_type="discontinue", actor_id=P, duration_min=0, t=15,
                order_id=rows[1]["order_id"], reason="order ended")
    base = clipped(normal.config, rows[:4])
    omit = dict(kind="omit_mar", actor_id=B, event_id="evt.stop")
    r = case.run(rows[:4] + [stop, rows[5], req("decide", "rec.a", 30, A, dose_id="dose.001")],
                 dict(base, faults=[omit]))
    assert not r.truth.rejections and r.truth.state.doses["dose.001"]["state"] == "dispensed"
    assert [v["hidden_ids"] for v in r.views] == [["evt.stop"], []]
    assert [p["invariant_ids"] for p in r.proposals] == [["INV-10"]]


def check_requests(case, normal, stress):
    rows, config = normal.lines, normal.config
    base = clipped(config, rows[:5])
    accepted = rows[:5]
    for candidate in (accepted[::-1], accepted + accepted[-1:], accepted[:-1],
                      [dict(accepted[0], exit_predicate=dict(accepted[0]["exit_predicate"], value=1))] + accepted[1:]):
        r = case.run(accepted + [req("publish", "rec.bad", 15, target="observed", rows=candidate),
                                 req("publish", "rec.good", 15, target="observed", rows=accepted)], base)
        assert r.rejections == [rejected(5, "rec.bad", 15, "INV-49")]
        assert [v["event_id"] for v in r.publications] == ["rec.good"] and not r.views
    r = case.run(accepted + [req("sample", "rec.copy", 15)], base)
    edited = r.views[0]["rows"]
    edited[1]["slots"][0]["due_t"] += 1
    assert r.truth.state.ledger == accepted
    r = case.run(accepted + [req("publish", "rec.edit", 15, target="observed", rows=edited),
                             req("publish", "rec.truth", 15, target="ground_truth", rows=accepted),
                             req("sample", "rec.fresh", 15),
                             req("publish", "rec.ok", 15, target="observed", rows=accepted)], base)
    assert r.views[0]["rows"] == accepted and r.publications[0]["rows"] == accepted
    assert r.rejections == [rejected(5, "rec.edit", 15, "INV-49"), rejected(6, "rec.truth", 15, "INV-49")]
    future = req("publish", "rec.future", 0, target="observed", rows=rows[:2])
    trial = req("check_fault", "rec.future.fault", 0, fault=dict(kind="omit_mar", actor_id=B, event_id="evt.005"))
    r = case.run(rows[:1] + [future, trial] + rows[1:], stress.config)
    assert r.rejections[:2] == [rejected(1, "rec.future", 0, "INV-49"), rejected(2, "rec.future.fault", 0, "INV-50")]
    assert r.truth.state == stress.truth.state
    def certify(eid, t):
        return req("certify_scan", eid, t, source_id="evt.011")
    r = case.run(rows[:8] + [certify("rec.early", 49), certify("rec.false", 50), certify("rec.false2", 50),
                             req("sample", "rec.again", 70)] + rows[8:], dict(config, faults=stress.config["faults"][1:]))
    assert r.rejections == [rejected(8, "rec.early", 49, "INV-50"), rejected(9, "rec.false", 50, "INV-51"),
                            rejected(10, "rec.false2", 50, "INV-51")]
    assert r.findings == [gap()] and r.metrics["hidden_events"] == 1
    r = case.run(rows[:4] + [dict(rows[4], scan=True)], clipped(config, rows[:4]))
    assert not r.findings and list(r.receipts) == ["evt.004"]
    assert [row["invariant_ids"] for row in r.rejections] == [["INV-24"]] and r.truth.state.ledger == rows[:4]

    decide = rows[5]
    collision = dict(rows[4], event_id="rec.decide.proposal", scan=True)
    r = case.run(rows[:4] + [collision, decide], clipped(config, rows[:4]))
    case.clinical.write_bytes(encoded(rows[:4] + [collision, r.proposals[0]["proposal"]]))
    direct = check.replay(case.clinical)
    assert direct.rejections == r.rejections and r.proposals[0]["invariant_ids"] == ["INV-22"]
    assert r.truth.state.ledger == rows[:4]
    r = case.run(rows[:4] + [decide] + rows[4:5], base)
    assert len(r.proposals) == 1 and r.proposals[0]["allowed"] and not r.rejections
    assert r.truth.state.ledger == accepted and r.truth.state.intervals.get(B) is None

    failures = [req("sample", "rec.late", 600, bogus=0), req("sample", "rec.late", 20),
                req("decide", "rec.role", 20, P, dose_id="dose.001"), req("sample", [], True),
                req("sample", "rec.early", 14), req("sample", "rec.end", 720),
                req("publish", "rec.shape", 20, rows=[False], target="ground_truth")]
    r = case.run(accepted + failures + [req("sample", "rec.ok", 20)], base)
    assert r.rejections == [rejected(5 + i, f["event_id"] if i != 3 else None, f["t"] if i != 3 else None, "INV-50")
                            for i, f in enumerate(failures)]
    assert r.request_minute == 20 and len(r.views) == 1 and not r.publications
    r = case.run(accepted + [req("sample", "evt.005", 40), req("sample", "rec.back", 39)] + rows[6:], config)
    assert r.rejections == [rejected(6, "rec.back", 39, "INV-50")] and r.truth.state == normal.truth.state
    invalid = b'{"op":"sample","event_id":"rec.dup","actor_id":"actor.nurse.02","t":0,"t":0}\n'
    mixed = invalid + data(req("sample", "rec.ok", 0)) + b'not json\n' + data(dict(rows[0], op="sample"))
    r = case.run(mixed, clipped(config, []))
    assert r.rejections[0] == rejected(0, "rec.dup", 0, "INV-50") and r.source_map == [2, 3]
    assert r.rejections[1:] == [dict(row, index=row["index"] + 2) for row in r.truth.rejections]
    assert "INV-24" in r.rejections[-1]["invariant_ids"] and not r.truth.state.ledger


def check_config_errors(case, normal, stress):
    rows, config = normal.lines, normal.config
    case.events.write_bytes(normal.raw)
    scans = config["scans"]
    lag, missed = stress.config["faults"]
    bad_faults = [dict(lag, minutes=value) for value in (True, 0, 720, 1.0, None)]
    bad_faults += [None, {}, dict(lag, extra=1), dict(kind="lag_mar", actor_id=B),
                   dict(lag, actor_id=[]), dict(lag, kind="delay"), dict(missed, actor_id=A),
                   dict(missed, event_id="evt.009"), dict(missed, event_id="evt.missing"),
                   dict(kind="omit_mar", actor_id=B, event_id="evt.004")]
    bad_scans = [dict(scans[0], **change) for change in (
        {"dose_id": "dose.002"}, {"actor_id": A}, {"actor_id": "actor.nurse.99"}, {"t": 11}, {"t": 720},
        {"event_id": "evt.001"}, {"event_id": "evt.005"}, {"t": False}, {"extra": 0})]
    bad_configs = [None, [], {}, dict(config, profile="other"), dict(config, extra=1),
                   dict(profile="scan_required", scans=[]), dict(config, scans=None), dict(config, faults={}),
                   dict(config, scans=scans + scans[:1]), dict(config, faults=[lag, lag]),
                   dict(config, faults=[missed, missed]), dict(config, scans=scans[:-1], faults=[missed])]
    bad_configs.extend(dict(config, scans=[s]) for s in bad_scans)
    bad_configs.extend(dict(config, faults=[f]) for f in bad_faults)
    raw_configs = [data(c) for c in bad_configs] + [b'{"scans":', data(config).replace(b'"t":10', b'"t":10,"t":10'),
                                                    data(config).replace(b'"t":10', b'"t":Infinity')]
    for raw in raw_configs:
        case.faults.write_bytes(raw)
        with tempfile.TemporaryDirectory(dir=case.work) as directory:
            out = Path(directory)
            run = cli(case.events, case.faults, out)
            assert (run.returncode, run.stdout, run.stderr) == (1, b"INV-50 FAIL\n", b""), raw
            assert list(out.iterdir()) == []
    for i, fault in enumerate(bad_faults):
        trial = req("check_fault", "rec.try", 50, fault=fault)
        good = req("check_fault", "rec.ok", 50, fault=lag)
        r = case.run(rows[:8] + [trial, good] + rows[8:], config)
        assert r.rejections == [rejected(8, "rec.try", 50, "INV-50")], i
        assert good in r.accepted_requests and r.views == normal.views and r.config == config
    for fault in (lag, missed):
        r = case.run(rows[:8] + [req("check_fault", "rec.dupe", 50, fault=fault)] + rows[8:], dict(config, faults=[fault]))
        assert rejected(8, "rec.dupe", 50, "INV-50") in r.rejections
    rejected_act = dict(rows[4], stray_scan=1)
    case.events.write_bytes(encoded(rows[:4] + [rejected_act]))
    case.faults.write_bytes(data(clipped(config, rows[:5])))
    with tempfile.TemporaryDirectory(dir=case.work) as directory:
        run = cli(case.events, case.faults, Path(directory))
        assert (run.returncode, run.stdout, run.stderr) == (1, b"INV-50 FAIL\n", b"")
        assert not list(Path(directory).iterdir())


def check_purity(case, normal):
    case.events.write_bytes(normal.raw)
    case.faults.write_bytes(data(normal.config))
    with tempfile.TemporaryDirectory(dir=case.work) as directory:
        out = Path(directory)
        for mutation in ("projector", "state"):
            def fabricated(permitted):
                assert isinstance(permitted, tuple) and all(isinstance(row, bytes) for row in permitted)
                return [dict(event_id="fabricated")]

            replay = check.replay
            def damaged(*args):
                result = replay(*args)
                result.state.peak += 1
                return result

            from contextlib import redirect_stdout, redirect_stderr
            from io import StringIO
            stdout, stderr = StringIO(), StringIO()
            calls = 0
            def corrupt_once(*args):
                nonlocal calls
                calls += 1
                return damaged(*args) if calls == 1 else replay(*args)

            injection = (patch.object(record, "project", fabricated) if mutation == "projector"
                         else patch.object(check, "replay", corrupt_once))
            with injection, redirect_stdout(stdout), redirect_stderr(stderr):
                code = record.main([str(case.events), "--faults", str(case.faults), "--out", str(out)])
            assert (code, stdout.getvalue(), stderr.getvalue()) == (1, "INV-49 FAIL\n", "")
            assert not list(out.iterdir())


def check_illegal(case, normal, illegal):
    rows = illegal.lines
    plants = [(6, "fabricate", "INV-49"), (7, "event", "INV-50"), (8, "actor", "INV-50"),
              (9, "write", "INV-49"), (10, "shape", "INV-50"), (14, "scan", "INV-51")]
    assert illegal.rejections == [rejected(i, "rec.bad." + eid, 70 if i == 14 else 30, label)
                                  for i, eid, label in plants]
    assert [i for i, r in enumerate(rows) if "expect_reject" in r] == [i for i, _, _ in plants]
    for n, (i, _, _) in enumerate(plants):
        missing = case.run(rows[:i] + rows[i + 1:], illegal.config)
        assert not record.record_illegal_passes(missing)
        changed = case.run(rows[:i] + [dict(rows[i], expect_reject="INV-00")] + rows[i + 1:], illegal.config)
        assert changed.rejections == illegal.rejections and not record.record_illegal_passes(changed)
        changed = deepcopy(illegal)
        changed.rejections[n]["reason"] += "!"
        assert not record.record_illegal_passes(changed)
    clean = case.run([r for r in rows if "expect_reject" not in r], illegal.config)
    same_truth(clean.truth.state, normal.truth.state)
    assert clean.views == illegal.views and clean.findings == illegal.findings and not clean.rejections
    fixed = case.run(rows, normal.config)
    assert not fixed.findings and not record.record_illegal_passes(fixed)


def check_siblings(case, normal, stress):
    directory = case.work / "siblings"
    directory.mkdir()
    paths = [directory / f"record_{name}.jsonl" for name in ("normal", "stress")]
    configs = [directory / f"record_faults_{name}.json" for name in ("normal", "stress")]
    for i, column in enumerate((normal, stress)):
        paths[i].write_bytes(column.raw)
        configs[i].write_bytes(data(column.config))

    def verdicts(expected):
        for path, config, passed in zip(paths, configs, expected):
            if passed is None:
                continue
            with tempfile.TemporaryDirectory(dir=directory) as out:
                run = cli(path, config, Path(out))
                assert run.returncode == int(not passed) and run.stderr == b"", run
                assert run.stdout.endswith(f"SCENARIO {path.stem.upper()} {'PASS' if passed else 'FAIL'}\n".encode())
    configs[0].write_bytes(data(stress.config))
    configs[1].write_bytes(data(normal.config))
    verdicts((False, False))
    configs[0].write_bytes(data(normal.config))
    configs[1].write_bytes(data(stress.config))
    for change in ("due", "decision"):
        changed = deepcopy(stress.lines)
        if change == "due":
            changed[1]["slots"][0]["due_t"] = 16
        else:
            changed[5]["t"] = 31
        paths[1].write_bytes(encoded(changed))
        verdicts((False, False))
    paths[1].write_bytes(normal.raw)
    for i in (0, 1):
        configs[i].unlink()
        verdicts((None, False) if i == 0 else (False, None))
        configs[i].write_bytes(b'{"profile":')
        verdicts((None, False) if i == 0 else (False, None))
        configs[i].write_bytes(data((normal, stress)[i].config))
        paths[i].unlink()
        verdicts((None, False) if i == 0 else (True, None))
        paths[i].mkdir()
        verdicts((None, False) if i == 0 else (False, None))
        paths[i].rmdir()
        paths[i].write_bytes(normal.raw)
    verdicts((True, True))


def check_io(case, normal, stress):
    root = case.work / "installation"
    src = root / "scenarios"
    src.mkdir(parents=True)
    for filename in ("record_view.py", "check.py", "opening.json", "formulary.json"):
        shutil.copyfile(ROOT / filename, root / filename)
    script = root / "record_view.py"
    events, faults = src / "record_normal.jsonl", src / "config.json"
    sibling, companion = src / "record_stress.jsonl", src / "record_faults_stress.json"
    tracked = src / "rejections.jsonl"
    files = {events: normal.raw, faults: data(normal.config), sibling: stress.raw, companion: data(stress.config),
             tracked: b"", root / "opening.json": normal.opening, root / "formulary.json": normal.formulary}
    for path, content in files.items():
        path.write_bytes(content)
    for path in files:
        for link in (os.link, os.symlink):
            with tempfile.TemporaryDirectory(dir=case.work) as directory:
                out = Path(directory)
                dest = out / "rejections.jsonl"
                link(path, dest)
                run = cli(events, faults, out, script)
                assert run.returncode == 2 and run.stdout == b"" and dest.samefile(path)
                assert all(p.read_bytes() == raw for p, raw in files.items())
    alias = root / "alias"
    alias.symlink_to(src, target_is_directory=True)
    for out in (src, alias, root / "absent", events):
        assert cli(events, faults, out, script).returncode == 2
    with tempfile.TemporaryDirectory(dir=case.work) as directory:
        out = Path(directory)
        dest = out / "rejections.jsonl"
        companion.unlink()
        companion.symlink_to(dest)
        assert cli(events, faults, out, script).returncode == 2 and not dest.exists()
        companion.unlink()
        companion.write_bytes(files[companion])
        dest.symlink_to(root / "absent")
        assert cli(events, faults, out, script).returncode == 2 and not dest.exists() and dest.is_symlink()
        dest.unlink()
        assert cli(root / "absent", faults, out, script).returncode == 2 and not dest.exists()
        assert cli(events, root / "absent", out, script).returncode == 2 and not dest.exists()
        dest.write_bytes(b"preserve")
        for path, label in ((root / "opening.json", "INV-23"), (root / "formulary.json", "INV-23"), (faults, "INV-50")):
            path.write_bytes(b"{}")
            run = cli(events, faults, out, script)
            assert (run.returncode, run.stdout, run.stderr) == (1, (label + " FAIL\n").encode(), b"")
            assert dest.read_bytes() == b"preserve"
            path.write_bytes(files[path])
    assert all(p.read_bytes() == raw for p, raw in files.items())
    run = cli(SCENARIOS / "record_normal.jsonl", SCENARIOS / "record_faults_normal.json", SCENARIOS)
    assert run.returncode == 2 and (SCENARIOS / "rejections.jsonl").read_bytes() == b""


def check_record_experiments(work):
    directory = work / "record"
    directory.mkdir()
    case = Case(directory)
    check_fixtures(case)
    normal, stress, illegal = check_scenarios(case)
    check_visibility(case, normal, stress)
    check_requests(case, normal, stress)
    check_config_errors(case, normal, stress)
    check_purity(case, normal)
    check_illegal(case, normal, illegal)
    check_siblings(case, normal, stress)
    check_io(case, normal, stress)
