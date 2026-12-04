"""Replay bedside care and evaluate independent, scan-fed medication records."""

import argparse
from dataclasses import dataclass, field
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import sys

import check


ROOT = check.ROOT
OPENING = ROOT / "opening.json"
FORMULARY = ROOT / "formulary.json"
SCAN_ACTS = ("dispense", "administer")
MAR_ACTS = ("administer", "discontinue")
SCAN_FIELDS = "event_id actor_id dose_id t"
PAYLOAD = dict(sample="", decide="dose_id", publish="target rows", check_fault="fault",
               certify_scan="source_id")
MESSAGES = {
    "INV-49": "observed record differs from its permitted projection or targets ground truth",
    "INV-50": "record configuration or request has invalid shape, scope, or reference",
    "INV-51": "accepted medication act lacks its matching scan at reconciliation",
}


class InvalidOpening(ValueError):
    pass


class InvalidConfiguration(ValueError):
    pass


class ImpureView(ValueError):
    pass


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode("ascii")


def line(obj):
    return (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")


def ledger_bytes(ledger):
    return b"".join(canonical(row) + b"\n" for row in ledger)


class ReplayInput:
    """A read-only snapshot for the checker's path-based reader."""

    def __init__(self, data):
        self.data = data

    def open(self, mode):
        assert mode == "rb"
        return BytesIO(self.data)

    def read_bytes(self):
        return self.data


def targets_by_id(ledger):
    return {row["event_id"]: row for row in ledger}


def minute(value):
    return check.integer(value) and 0 <= value < 720


def valid_fault(fault, targets, scans, existing):
    if not isinstance(fault, dict):
        return False
    kind, actor = fault.get("kind"), fault.get("actor_id")
    if not check.local_id(actor) or actor not in check.ROLES:
        return False
    if kind == "lag_mar":
        return (check.shape(fault, "kind actor_id minutes") and minute(fault["minutes"])
                and fault["minutes"] > 0
                and not any(f["kind"] == kind and f["actor_id"] == actor for f in existing))
    if kind not in ("omit_mar", "missed_scan") or not check.shape(fault, "kind actor_id event_id"):
        return False
    eid = fault["event_id"]
    if not check.local_id(eid) or eid not in targets or fault in existing:
        return False
    act = targets[eid]
    if kind == "omit_mar":
        return act["event_type"] in MAR_ACTS
    return eid in scans and act["event_type"] in SCAN_ACTS and actor == act["actor_id"]


def validate_config(raw, targets):
    config, malformed = check.parse(raw)
    if (malformed or not check.shape(config, "profile scans faults") or config["profile"] != "scan_required"
            or not isinstance(config["scans"], list) or not isinstance(config["faults"], list)):
        raise InvalidConfiguration
    scans = {}
    for scan in config["scans"]:
        if not check.shape(scan, SCAN_FIELDS):
            raise InvalidConfiguration
        eid = scan["event_id"]
        if (not all(check.local_id(scan[k]) for k in ("event_id", "actor_id", "dose_id"))
                or not minute(scan["t"]) or eid in scans or eid not in targets
                or targets[eid]["event_type"] not in SCAN_ACTS
                or scan != check.pick(targets[eid], SCAN_FIELDS)):
            raise InvalidConfiguration
        scans[eid] = scan
    existing = []
    for fault in config["faults"]:
        if not valid_fault(fault, targets, scans, existing):
            raise InvalidConfiguration
        existing.append(fault)
    return config, scans


def audit(ledger, config, scans):
    missed = {f["event_id"] for f in config["faults"] if f["kind"] == "missed_scan"}
    receipts, findings = {}, []
    for event in ledger:
        if event["event_type"] not in SCAN_ACTS:
            continue
        eid = event["event_id"]
        if eid in scans and eid not in missed:
            receipts[eid] = scans[eid].copy()
        else:
            findings.append(dict(source_id=eid, **check.pick(event, "actor_id dose_id t"),
                                 detected_t=deadline(event), invariant_ids=["INV-51"]))
    return receipts, findings


def deadline(event):
    return min(event["t"] + 5, 719)


class RecordPolicy:
    def __init__(self, faults, receipts):
        self.scanned = frozenset(receipts)
        self.lags = {f["actor_id"]: f["minutes"] for f in faults if f["kind"] == "lag_mar"}
        self.omissions = {(f["actor_id"], f["event_id"]) for f in faults if f["kind"] == "omit_mar"}

    def visible(self, event, viewer, t):
        eid, kind = event["event_id"], event["event_type"]
        return (event["t"] <= t and (viewer, eid) not in self.omissions
                and (kind not in SCAN_ACTS or eid in self.scanned)
                and (kind not in MAR_ACTS or event["t"] + self.lags.get(viewer, 0) <= t))


def project(permitted):
    return [json.loads(raw) for raw in permitted]


def measure(prefix, policy, request, projector):
    eid, viewer, t = (request[k] for k in ("event_id", "actor_id", "t"))
    visible, hidden, permitted = [], [], []
    for row in prefix.values():
        if row["t"] > t:
            continue
        if policy.visible(row, viewer, t):
            visible.append(row["event_id"])
            permitted.append(canonical(row))
        else:
            hidden.append(row["event_id"])
    rows = projector(tuple(permitted))
    if (not isinstance(rows, list) or len(rows) != len(permitted)
            or any(canonical(row) != raw for row, raw in zip(rows, permitted))):
        raise ImpureView
    return dict(event_id=eid, actor_id=viewer, t=t, visible_ids=visible, hidden_ids=hidden, rows=rows)


def decision(rows, request):
    issue = next((r for r in rows if r["event_type"] == "dispense" and r["dose_id"] == request["dose_id"]), None)
    if issue is None:
        return None
    order = status = admission = None
    for row in rows:
        kind = row["event_type"]
        if kind in ("administer", "return", "waste_bedside") and row["dose_id"] == issue["dose_id"]:
            return None
        if kind == "administer" and check.slot_key(row) == check.slot_key(issue):
            return None
        if row.get("order_id") == issue["order_id"]:
            if kind == "order":
                order = row
            if kind in ("verify", "hold", "discontinue"):
                status = kind
        if row.get("episode_id") == issue["episode_id"]:
            if kind == "admit":
                admission = row
            elif kind in ("release_bed", "close_episode"):
                admission = None
    t = request["t"]
    if (status != "verify" or not order or not order["start_min"] <= t < order["stop_min"]
            or not admission or any(admission[k] != issue[k] for k in ("bed_id", "patient_id"))
            or any(order[k] != issue[k] for k in ("patient_id", "episode_id", "drug_id"))
            or not any(slot["slot_id"] == issue["slot_id"] for slot in order["slots"])):
        return None
    return dict(event_id=request["event_id"] + ".proposal", t=t, event_type="administer",
                actor_id=request["actor_id"], duration_min=15,
                **check.pick(issue, "patient_id episode_id bed_id drug_id dose_id qty order_id slot_id"),
                **check.pick(order, "dose route"))


def valid_request(req, malformed, attempted, cursor, prefix, config, scans):
    eid, op, actor, t = (req.get(k) for k in ("event_id", "op", "actor_id", "t"))
    if (malformed or not isinstance(op, str) or op not in PAYLOAD
            or not check.shape(req, "op event_id actor_id t " + PAYLOAD[op])
            or not check.local_id(eid) or eid in attempted or not check.local_id(actor)
            or actor not in check.ROLES or not minute(t) or t < cursor):
        return False
    if op == "decide":
        return check.ROLES[actor] == check.N and check.local_id(req["dose_id"])
    if op == "publish":
        return (isinstance(req["target"], str) and isinstance(req["rows"], list)
                and all(isinstance(r, dict) for r in req["rows"]))
    if op == "check_fault":
        return valid_fault(req["fault"], prefix, scans, config["faults"])
    if op == "certify_scan":
        source = req["source_id"]
        return (check.local_id(source) and source in prefix and prefix[source]["event_type"] in SCAN_ACTS
                and t >= deadline(prefix[source]))
    return True


def rejection(index, req, label):
    eid, t = req.get("event_id"), req.get("t")
    return dict(index=index, event_id=eid if isinstance(eid, str) else None,
                t=t if check.integer(t) else None, invariant_ids=[label], reason=label + ": " + MESSAGES[label])


@dataclass
class Experiment:
    truth: check.Replay
    raw: bytes
    lines: list
    source_map: list
    config: dict
    opening: bytes
    formulary: bytes
    receipts: dict
    findings: list
    accepted_requests: list = field(default_factory=list)
    views: list = field(default_factory=list)
    publications: list = field(default_factory=list)
    proposals: list = field(default_factory=list)
    rejections: list = field(default_factory=list)
    request_minute: int = 0

    @property
    def metrics(self):
        hidden = {(v["actor_id"], eid) for v in self.views for eid in v["hidden_ids"]}
        failures = [p for p in self.proposals if not p["allowed"]]
        detection = [p["proposal"]["t"] for p in failures]
        detection.extend(f["detected_t"] for f in self.findings)
        first = self.findings[0] if self.findings else None
        return dict(hidden_events=len(hidden), near_misses=len(failures), detection_t=min(detection, default=None),
                    scan_findings=len(self.findings), first_scan_t=first["detected_t"] if first else None,
                    scan_latency=first["detected_t"] - first["t"] if first else None,
                    ground_invariant_ids=failures[0]["invariant_ids"].copy() if failures else [])


def run_experiment(events, faults, opening=OPENING, formulary=FORMULARY, projector=None):
    opening, formulary = (ReplayInput(p.read_bytes()) for p in (opening, formulary))
    initial = check.load(opening, formulary)
    if initial is None or initial.horizon != 720:
        raise InvalidOpening
    raw = events.read_bytes()
    clinical, sources, requests, lines = [], [], {}, []
    for i, data in enumerate(BytesIO(raw)):
        row, bad = check.parse(data)
        lines.append(row)
        if isinstance(row, dict) and "event_type" not in row and "op" in row:
            requests[i] = (row, bad)
        else:
            clinical.append(data)
            sources.append(i)

    def replay(data):
        return check.replay(ReplayInput(data), opening, formulary)

    stream = b"".join(clinical)
    truth = replay(stream)
    ledger = truth.state.ledger
    config, scans = validate_config(faults.read_bytes(), targets_by_id(ledger))
    receipts, findings = audit(ledger, config, scans)
    policy = RecordPolicy(config["faults"], receipts)
    result = Experiment(truth, raw, lines, sources, config, opening.data, formulary.data, receipts, findings)
    rejected = {sources[r["index"]]: dict(r, index=sources[r["index"]]) for r in truth.rejections}
    acts = iter(ledger)
    prefix, attempted = {}, set()
    clinical_count = clinical_minute = 0
    for i in range(len(lines)):
        if i not in requests:
            clinical_count += 1
            if i in rejected:
                result.rejections.append(rejected[i])
            else:
                act = next(acts)
                prefix[act["event_id"]] = act
                clinical_minute = act["t"]
            continue
        row, bad = requests[i]
        req = {k: v for k, v in row.items() if k != "expect_reject"}
        valid = valid_request(req, bad, attempted, max(clinical_minute, result.request_minute), prefix, config, scans)
        if check.local_id(req.get("event_id")):
            attempted.add(req["event_id"])
        if not valid:
            result.rejections.append(rejection(i, req, "INV-50"))
            continue
        op = req["op"]
        if op == "certify_scan" and req["source_id"] not in receipts:
            result.rejections.append(rejection(i, req, "INV-51"))
            continue
        if op in ("sample", "decide", "publish"):
            view = measure(prefix, policy, req, project if projector is None else projector)
            if op == "publish":
                if req["target"] != "observed" or canonical(req["rows"]) != canonical(view["rows"]):
                    result.rejections.append(rejection(i, req, "INV-49"))
                    continue
                result.publications.append(view)
            else:
                result.views.append(view)
            if op == "decide":
                proposal = decision(view["rows"], req)
                if proposal is not None:
                    branch = replay(b"".join(clinical[:clinical_count]) + line(proposal))
                    failure = next((r for r in branch.rejections if r["index"] == clinical_count), None)
                    result.proposals.append(dict(index=i, proposal=proposal, allowed=failure is None,
                                                 invariant_ids=failure["invariant_ids"].copy() if failure else [],
                                                 reason=failure["reason"] if failure else None))
                    if failure:
                        result.rejections.append(dict(failure, index=i))
        result.accepted_requests.append(req)
        result.request_minute = req["t"]
    fresh = replay(stream)
    if truth != fresh or ledger_bytes(ledger) != ledger_bytes(fresh.state.ledger):
        raise ImpureView
    return result


A, B, F = "actor.nurse.01", "actor.nurse.02", "actor.pharmacist.01"
LEDGER_DIGEST = "8efd6830878090dc0b3e699c9a5a686553ebb815848db41683a6cc242293611c"
DEFAULT_DIGESTS = ("2cf7cdc5f02e6853a4eb831390a97f7a74634b9f2d41dc42f85c9a63978712ca",
                   "624bf8bf6162753185e6871afd7550c2e9ed1eeba782b925632888e16c8c502a")
GROUND_IDS = ["INV-10", "INV-15", "INV-16", "INV-17", "INV-18"]
NAMES = {f"record_{name}.jsonl": name for name in ("normal", "stress", "illegal")}


def request(op, eid, t, **payload):
    return dict(op=op, event_id=eid, actor_id=B, t=t, **payload)


def illegal_plants(ledger):
    def plant(index, suffix, op, label, **payload):
        req = request(op, "rec.bad." + suffix, 70 if index == 14 else 30, expect_reject=label, **payload)
        return index, req

    return [
        plant(6, "fabricate", "publish", "INV-49", target="observed",
              rows=ledger[:5] + [dict(ledger[4], event_id="evt.ghost")]),
        plant(7, "event", "check_fault", "INV-50", fault=dict(kind="omit_mar", actor_id=B, event_id="evt.ghost")),
        plant(8, "actor", "check_fault", "INV-50", fault=dict(kind="lag_mar", actor_id="actor.nurse.99", minutes=1)),
        plant(9, "write", "publish", "INV-49", target="ground_truth", rows=[]),
        plant(10, "shape", "check_fault", "INV-50", fault=dict(kind="lag_mar", actor_id=B, minutes=True)),
        plant(14, "scan", "certify_scan", "INV-51", source_id="evt.011"),
    ]


def final_care_matches(state):
    return (state.shift_closed and state.beds == dict.fromkeys(check.BED_IDS)
            and state.episodes["episode.001"]["state"] == "closed"
            and state.exit_met(state.episodes["episode.001"])
            and state.shelf == {"drug.short": 1, "drug.premix": 1, "drug.trap": 4}
            and all(state.bedside(drug) == 0 for drug in state.shelf)
            and [(k, d["order_id"], d["slot_id"], d["state"], d.get("late")) for k, d in state.doses.items()]
            == [("dose.001", "order.001.01", "slot.01", "administered", False),
                ("dose.002", "order.001.01", "slot.02", "administered", False)]
            and state.intervals == {A: [(15, 30)], B: [(45, 60)], F: [(0, 10), (10, 15), (35, 40)]})


def column_matches(result, name):
    ledger = result.truth.state.ledger
    if (sha256(ledger_bytes(ledger)).hexdigest() != LEDGER_DIGEST or result.truth.rejections
            or not final_care_matches(result.truth.state)
            or tuple(sha256(canonical(json.loads(data))).hexdigest() for data in (result.opening, result.formulary))
            != DEFAULT_DIGESTS):
        return False
    stress, gap = name == "stress", name != "normal"
    scans = [check.pick(ledger[i], SCAN_FIELDS) for i in (3, 4, 5, 6)]
    faults = [dict(kind="lag_mar", actor_id=B, minutes=20)] if stress else []
    if gap:
        faults.append(dict(kind="missed_scan", actor_id=B, event_id="evt.011"))
    decide = request("decide", "rec.decide", 30, dose_id="dose.001")
    sample = request("sample", "rec.sample", 70)
    rows = ledger[:5] + [decide] + ledger[5:7] + [sample] + ledger[7:]
    rejections, proposals = [], []
    if name == "illegal":
        for index, req in illegal_plants(ledger):
            rows.insert(index, req)
            rejections.append(rejection(index, req, req["expect_reject"]))
    if stress:
        proposal = dict(ledger[4], event_id="rec.decide.proposal", t=30, actor_id=B)
        reason = "; ".join(label + ": " + check.MESSAGES[int(label[-2:])] for label in GROUND_IDS)
        proposals.append(dict(index=5, proposal=proposal, allowed=False, invariant_ids=GROUND_IDS, reason=reason))
        rejections.append(dict(index=5, event_id=proposal["event_id"], t=30, invariant_ids=GROUND_IDS, reason=reason))

    views = []
    for req, prefix, hidden in ((decide, ledger[:5], ["evt.005"] if stress else []),
                                (sample, ledger[:7], ["evt.011"] if gap else [])):
        visible = [r for r in prefix if r["event_id"] not in hidden]
        views.append(dict(**check.pick(req, "event_id actor_id t"), visible_ids=[r["event_id"] for r in visible],
                          hidden_ids=hidden, rows=visible))
    findings = [dict(source_id="evt.011", actor_id=B, dose_id="dose.002", t=45, detected_t=50,
                     invariant_ids=["INV-51"])] if gap else []
    metrics = dict(hidden_events=int(gap) + int(stress), near_misses=int(stress),
                   detection_t=30 if stress else (50 if gap else None), scan_findings=int(gap),
                   first_scan_t=50 if gap else None, scan_latency=5 if gap else None,
                   ground_invariant_ids=GROUND_IDS if stress else [])
    sources = [i for i, r in enumerate(rows) if "event_type" in r]
    comparisons = [(result.config, dict(profile="scan_required", scans=scans, faults=faults)),
                   (result.lines, rows), (result.truth.lines, ledger), (result.source_map, sources),
                   (result.accepted_requests, [decide, sample]), (result.views, views),
                   (result.receipts, targets_by_id(scans[:3] if gap else scans)), (result.findings, findings),
                   (result.rejections, rejections), (result.proposals, proposals), (result.metrics, metrics)]
    return (result.raw == b"".join(line(r) for r in result.lines) and result.request_minute == 70
            and not result.publications and all(canonical(v) == canonical(w) for v, w in comparisons))


def record_normal_passes(result):
    return column_matches(result, "normal")


def record_stress_column(result):
    return column_matches(result, "stress")


def record_illegal_passes(result):
    return column_matches(result, "illegal")


def sibling_paths(events):
    name = NAMES.get(events.name)
    if name not in ("normal", "stress"):
        return ()
    other = "normal" if name == "stress" else "stress"
    return events.with_name(f"record_{other}.jsonl"), events.with_name(f"record_faults_{other}.json")


def record_care_verdict(events, result):
    name = NAMES[events.name]
    if not column_matches(result, name):
        return False
    if name == "illegal":
        return True
    other_events, other_config = sibling_paths(events)
    if name == "normal" and not os.path.lexists(other_events):
        return True
    if not other_events.is_file() or not other_config.is_file():
        return False
    try:
        other = run_experiment(other_events, other_config)
    except (OSError, InvalidOpening, InvalidConfiguration):
        return False
    return (column_matches(other, NAMES[other_events.name]) and result.raw == other.raw
            and result.opening == other.opening and result.formulary == other.formulary
            and result.config["scans"] == other.config["scans"] and result.truth.state == other.truth.state)


def output_destination(directory, inputs):
    tracked = ROOT / "scenarios"
    if not directory.is_dir() or directory.samefile(tracked):
        raise OSError("expected a separate output directory")
    dest = directory / "rejections.jsonl"
    resolved = dest.resolve()
    for path in (*inputs, tracked / "rejections.jsonl"):
        if resolved == path.resolve() or (dest.exists() and path.exists() and dest.samefile(path)):
            raise OSError("output aliases an input")
    if os.path.lexists(dest):
        raise FileExistsError(dest)
    return dest


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    parser.add_argument("--faults", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = run_experiment(args.events, args.faults)
        inputs = (args.events, args.faults, OPENING, FORMULARY, *sibling_paths(args.events))
        dest = output_destination(args.out, inputs)
        named = args.events.name in NAMES
        passed = (record_care_verdict(args.events, result) if named
                  else not result.rejections and not result.findings)
        data = b"".join(line(r) for r in result.rejections)
        with dest.open("xb") as out:
            out.write(data)
    except (InvalidOpening, InvalidConfiguration, ImpureView) as error:
        label = {InvalidOpening: "INV-23", InvalidConfiguration: "INV-50", ImpureView: "INV-49"}[type(error)]
        print(label + " FAIL")
        return 1
    except (OSError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 2
    print(line(result.metrics).decode("ascii").rstrip("\n"))
    print(f"REJECTIONS {len(result.rejections)}")
    if named:
        print(f"SCENARIO {args.events.stem.upper()} {'PASS' if passed else 'FAIL'}")
    return 0 if passed else 1


if __name__ == "__main__":
    sys.exit(main())
