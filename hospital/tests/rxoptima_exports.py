"""Offline contract, provenance and publication checks for the four RxOptima exports."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import replace
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import stat
import subprocess
import sys
from threading import Barrier, local
from unittest.mock import patch

import check
import rxoptima_export as rx


ROOT = check.ROOT
RX_FIXTURES = {"INV-52.json", "INV-53.json", "INV-54.json"}
N = ("opening.json", "formulary.json", "scenarios/smoke.jsonl")
S = ("scenarios/shift_opening_stress.json", "formulary.json", "scenarios/shift_stress.jsonl")
PINS = ("c6db2dead68be03eafcf15e12e2e9ce154e8ab7098e040a9f05612e2ec66fa99",
        "409ac1d2b4de067bac3ec3515f8aea1f7b33c04648699b54065cf990d4fa8ad5",
        "03c59b5c93202e09275b033a67700802af8a2b96a9430b68e1bfc4c5e5c1e4e4")
FILES = ("workflow-mapper.json", "guideline-explorer.json", "formulary-watch.json", "pt-monograph.json")
SIBLINGS = tuple(rx.PROJECTS_DIR / name[:-5] for name in FILES)
M, G, W, P = FILES
REASONS = {52: "export bundle or bundle set violates its closed tool contract",
           53: "export manifest is out of sync with the accepted source run",
           54: "export differs from the deterministic projection of the accepted run"}
ILLEGAL = ["legal", "malformed", "missing_tool", "missing_field", "stale", "mixed", "fabricate", "legal"]
LABELS = [None, 52, 52, 52, 53, 53, 54, None]


def error(n):
    key = f"INV-{n}"
    return [dict(invariant_ids=[key], reason=key + ": " + REASONS[n])]


def data(obj):
    return (json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False) + "\n").encode("ascii")


def disk(directory):
    return {f.name: f.read_bytes() for f in directory.iterdir()}


def tree(root):
    entries = {}
    for folder, dirs, names in os.walk(root):
        dirs[:] = [key for key in dirs if key not in (".git", ".hg", ".svn")]
        for name in [*dirs, *names]:
            path = Path(folder, name)
            mode = path.lstat().st_mode
            if stat.S_ISLNK(mode):
                value = os.readlink(path)
            elif stat.S_ISREG(mode):
                digest = hashlib.sha256()
                with path.open("rb") as source:
                    for block in iter(lambda: source.read(1024 * 1024), b""):
                        digest.update(block)
                value = digest.digest()
            else:
                value = stat.S_IFMT(mode)
            entries[path.relative_to(root)] = value
    return entries


def receipts():
    """Verify SHA-256 pins for lock-list files that are present.

    The public export omits some pinned files (phase specs and go/no-go notes).
    Absent entries are skipped and named; present entries are still checked
    byte-for-byte. The private repo ships every listed file, so this is a
    no-op skip there.
    """
    checked, skipped, missing = 0, 0, []
    for name in ("sha-all-pre-phase3d.txt", "sha-code-pre-phase3d.txt"):
        for row in (ROOT / "logs" / name).read_text().splitlines():
            digest, path = row.split(maxsplit=1)
            target = ROOT / path
            if not target.is_file():
                skipped += 1
                missing.append(path)
                continue
            assert hashlib.sha256(target.read_bytes()).hexdigest() == digest, path
            checked += 1
    if skipped:
        print(
            "LOCK CHECK: verified {0} present files; skipped {1} absent files "
            "(not shipped in this public export): {2}".format(
                checked, skipped, ", ".join(missing)
            )
        )
    else:
        print("LOCK CHECK: verified {0} files".format(checked))


class Sandbox:
    def __init__(self, work):
        self.work = work
        self.source = work / "hospital"
        self.source.mkdir()
        for name in ("check.py", "rxoptima_export.py", "opening.json", "formulary.json"):
            shutil.copyfile(ROOT / name, self.source / name)
        shutil.copytree(ROOT / "scenarios", self.source / "scenarios")
        self.exports = work / "exports"
        self.exports.mkdir(mode=0o700)
        self.calls = 0

    def cli(self, descriptor, label, status=0, expected=None):
        self.calls += 1
        parent = self.exports / str(self.calls)
        parent.mkdir(mode=0o700)
        out = parent / "set"
        proc = subprocess.run([sys.executable, "-B", str(self.source / "rxoptima_export.py"), str(descriptor),
                               "--out-root", str(parent), "--out", str(out)],
                              cwd=self.work if self.calls % 2 else parent,
                              env=dict(os.environ, PYTHONHASHSEED=str(self.calls)), capture_output=True)
        assert (proc.returncode, proc.stdout, proc.stderr) == (status, (label + "\n").encode(), b""), (
            descriptor, proc.returncode, proc.stdout, proc.stderr)
        if status:
            assert list(parent.iterdir()) == []
        else:
            assert list(parent.iterdir()) == [out]
            assert disk(out) == expected
            return disk(out)

    def case(self, name="probe.json", paths=N, trials=None):
        path = self.work / name
        path.write_bytes(data(dict(zip(("opening", "formulary", "ledger"), paths),
                                   trials=[{"op": "legal"}] if trials is None else trials)))
        return path


def truth(run):
    opening, formulary, ledger = [run.input_root / name for name in run.paths]
    result = check.replay(ledger, opening, formulary)
    assert not result.rejections and result.state.shift_closed is True
    assert result.state == run.state and data(result.state.ledger) == data(run.state.ledger)
    doc = dict(opening=json.loads(opening.read_bytes()), formulary=json.loads(formulary.read_bytes()),
               ledger=result.state.ledger)
    return result.state, hashlib.sha256(data(doc)).hexdigest()


def fixtures(box, run):
    state, _ = truth(run)
    original = rx.build_bundle_set(run)
    for n, op in ((52, "missing_field"), (53, "stale"), (54, "fabricate")):
        path = ROOT / "fixtures" / f"INV-{n}.json"
        raw = path.read_bytes()
        repair = box.case(trials=[{"op": "legal"}, {"op": "legal"}])
        for _ in range(2):
            negative = rx.evaluate(raw, run)
            assert negative.decisions == [dict(index=0, op="legal", errors=[]), dict(index=1, op=op, errors=error(n))]
            assert json.loads(raw) == dict(zip(("opening", "formulary", "ledger"), N), trials=[
                dict(op="legal"), dict(op=op, expect_reject=f"INV-{n}")])
            box.cli(path, f"INV-{n} FAIL", 1)
            repaired = rx.evaluate(repair.read_bytes(), run)
            assert repaired.decisions == [dict(index=i, op="legal", errors=[]) for i in range(2)]
            files = box.cli(repair, "EXPORT PASS", expected=original)
            assert rx.validate_bundle_set(files, run) == [] and run.state == state


def named(box):
    results = []
    for name, paths, digest in (("normal", N, PINS[0]), ("stress", S, PINS[1]), ("illegal", N, PINS[0])):
        path = box.source / "scenarios" / f"rxoptima_{name}.json"
        run = rx.load_run(box.source, *paths)
        state, actual = truth(run)
        assert actual == digest
        result = rx.evaluate(path.read_bytes(), run)
        assert result.clean == result.rebuilt and result.clean is not result.rebuilt
        for _ in range(2):
            files = box.cli(path, f"SCENARIO RXOPTIMA_{name.upper()} PASS", expected=result.clean)
            assert set(files) == set(FILES) and rx.validate_bundle_set(files, run) == []
            for filename in FILES:
                raw = files[filename]
                obj = json.loads(raw)
                assert data(obj) == raw and rx.validate_bundle(filename[:-5], raw, run) == []
                assert obj["manifest"] == dict(schema_version="3D-1", tool=filename[:-5], generated_from=list(paths),
                                               source_run_digest=digest, data_class="synthetic-hospital/public-contract")
        assert run.state == state and data(run.state.ledger) == data(state.ledger)
        results.append(result)
    return results


def native(result, stress):
    state = result.run.state
    mapper, explorer, watch, mono = [json.loads(result.clean[k]) for k in FILES]
    ledger = state.ledger
    assert mapper["payload"]["map"] == dict(title="Synthetic hospital run", goal="Trace accepted care",
                                            process="Medication use and shift coverage")
    assert mapper["evidence"]["event_ids"] == [e["event_id"] for e in ledger]
    steps = mapper["payload"]["steps"]
    assert len(steps) == len(ledger) == (15 if stress else 9)
    transfers = []
    for row, step in zip(ledger, steps):
        inputs = [f"{k}={row[k]}" for k in ("event_id", "actor_id", "t", "duration_min", "order_id", "dose_id",
                                              "drug_id", "bed_id", "witness_actor_id") if k in row]
        for transfer in row.get("transfers", []):
            inputs.append("transfer=" + data(transfer)[:-1].decode())
            transfers.append(transfer)
        assert step == dict(name=row["event_type"], status="designed", check="Accepted by hospital replay", inputs=inputs)
    assert [t["doses"] for t in transfers] == ([[], [], ["dose.short", "dose.trap"]] if stress else [])
    assert explorer["payload"]["queries"] == (["short oral synthetic care"] if stress else []) + ["trap oral synthetic care"]
    assert explorer["evidence"]["order_ids"] == (["order.short", "order.trap"] if stress else ["order.001.01"])
    assert watch["payload"] == dict(content="premix\nshort\ntrap\n", filename="formulary.txt")
    assert watch["payload"]["content"].encode("utf-8") == b"premix\nshort\ntrap\n"
    assert len(watch["evidence"]["items"]) == len(mono["evidence"]["summaries"]) == len(mono["payload"]["drafts"]) == 3
    for i, drug in enumerate(("premix", "short", "trap")):
        used = int(drug == "trap" or (stress and drug == "short"))
        late = int(stress and drug == "short")
        d = "drug." + drug
        assert mono["evidence"]["summaries"][i] == dict(drug_id=d, orders=used, gives=used, late=late,
                                                       misses=0, holds=0, overrides=0, rejected_attempts=0)
        text = (f"Synthetic hospital run. Orders {used}, administrations {used}, late administrations {late}, "
                "holds 0, overrides 0, misses 0, rejected attempts 0.")
        assert mono["payload"]["drafts"][i] == dict(run=dict(drug=drug, comparators=[]), consideration=dict(text=text))
        assert watch["evidence"]["items"][i] == dict(drug_id=d, opening_shelf=state.opening[d], closing_shelf=state.shelf[d],
                                                     zero_at_open=bool(late), miss_event_ids=[],
                                                     zero_after_event_ids=["evt.shift.issue.short"] if late else [])
    if stress:
        assert ledger[5]["t"] == ledger[6]["t"] == 710 and state.shelf["drug.short"] == 0
        assert ledger[1]["slots"][0]["due_t"] == 695 and ledger[9]["t"] == 720
    else:
        assert state.opening["drug.trap"] == 6 and state.shelf["drug.trap"] == 5
        assert ledger[1]["slots"][0]["due_t"] == 30 and ledger[4]["t"] == 15


def other_sources(box):
    paths = [(*N[:2], "scenarios/normal.jsonl"), (*N[:2], "scenarios/stress.jsonl"),
             ("scenarios/resource_opening.json", N[1], "scenarios/resource_normal.jsonl"),
             ("scenarios/cs_opening_stress.json", "scenarios/cs_formulary.json", "scenarios/cs_stress.jsonl")]
    for opening, formulary, ledger in paths:
        run = rx.load_run(box.source, opening, formulary, ledger)
        files = rx.build_bundle_set(run)
        assert rx.validate_bundle_set(files, run) == []
        rows = {r["drug_id"]: r for r in json.loads(files[P])["evidence"]["summaries"]}
        items = {r["drug_id"]: r for r in json.loads(files[W])["evidence"]["items"]}
        if ledger.endswith("/normal.jsonl"):
            assert rows["drug.premix"]["holds"] == rows["drug.trap"]["overrides"] == 1
        elif ledger.endswith("/stress.jsonl"):
            assert items["drug.short"]["miss_event_ids"] == ["evt.010"] and rows["drug.short"]["misses"] == 1
        elif "resource" in ledger:
            assert set(items) == set(rows) == {"drug.premix", "drug.short", "drug.trap"}
            assert json.loads(files[G])["payload"]["queries"] == ["trap oral synthetic care"] * 4
            assert rows["drug.trap"]["orders"] == rows["drug.trap"]["gives"] == 4
            assert b"blood.prbc" in files[M] and all(b"blood.prbc" not in files[k] for k in (G, W, P))
        else:
            assert run.state.vault == {check.CS: 2}
            assert items[check.CS] == dict(drug_id=check.CS, opening_shelf=0, closing_shelf=0, zero_at_open=True,
                                          zero_after_event_ids=["evt.cs.issue"], miss_event_ids=[])
            assert rows[check.CS]["gives"] == 1


def edit(files, filename, keys, value=None, remove=False):
    copy = files.copy()
    doc = json.loads(files[filename])
    target = doc
    for key in keys[:-1]:
        target = target[key]
    if remove:
        del target[keys[-1]]
    else:
        target[keys[-1]] = value
    copy[filename] = data(doc)
    return copy


def reject(candidate, result, n, filename=None):
    if filename:
        assert rx.validate_bundle(filename[:-5], candidate[filename], result.run) == error(n)
    assert rx.validate_bundle_set(candidate, result.run) == error(n)
    assert rx.validate_bundle_set(rx.build_bundle_set(result.run), result.run) == []


def mutations(normal, stress):
    clean = normal.clean
    reject({**clean, "unknown": b""}, normal, 52)
    reject({k: v for k, v in clean.items() if k != M}, normal, 52)
    reject({**clean, M: clean[G]}, normal, 52, M)
    for filename, path, value in [
        (M, ["manifest", "tool"], "invalid"), (G, ["evidence", "extra"], []),
        (M, ["manifest", "source_run_digest"], "A" * 64), (M, ["manifest", "schema_version"], "3D-2"),
        (W, ["evidence", "items", 0, "zero_at_open"], 0), (W, ["evidence", "items", 0, "opening_shelf"], True),
        (P, ["evidence", "summaries", 0, "late"], 1.0), (P, ["evidence", "summaries", 0, "orders"], None),
        (G, ["payload", "queries", 0], {"raw": "trap"}), (G, ["payload", "queries", 0], "trap\noral"),
        (P, ["payload", "drafts", 0, "run", "drug"], "bad!"), (P, ["payload", "drafts", 0, "run", "shelf"], 0),
        (W, ["payload", "content"], "premix\npremix\n"), (W, ["payload", "content"], "bad name!\n"),
        (M, ["payload", "steps", 0, "inputs"], ["a" * 1_000_000]),
        (M, ["manifest", "generated_from", 2], "../outside.jsonl"),
    ]:
        reject(edit(clean, filename, path, value), normal, 52, filename)
    for q in ("mrn 123", "123456", "123 555 9999", "chief complaint", "pt reports pain", "a" * 81):
        reject(edit(clean, G, ["payload", "queries", 0], q), normal, 52, G)
    for raw in (clean[M][:-2], clean[M] + b"\n", b"\xef\xbb\xbf" + clean[M], b" " + clean[M],
                clean[M].replace(b'"goal":', b'"goal":"x","goal":', 1)):
        reject({**clean, M: raw}, normal, 52, M)
    reject(edit(clean, P, ["payload", "drafts", 0, "run", "drug"], remove=True), normal, 52, P)
    for key in ("manifest", "payload", "evidence"):
        reject(edit(clean, G, [key], remove=True), normal, 52, G)
    stale = edit(clean, M, ["manifest", "generated_from", 0], "other.json")
    reject(stale, normal, 53, M)
    reject({**clean, W: stress.clean[W]}, normal, 53, W)
    stale = edit(clean, P, ["manifest", "source_run_digest"], "a" * 64)
    false = edit(stale, P, ["evidence", "summaries", 0, "late"], 11)
    reject(false, normal, 53, P)
    reject(edit(false, G, ["payload", "other"], []), normal, 52)
    for filename, path, value in [
        (G, ["evidence", "order_ids", 0], "order.ghost"), (G, ["payload", "queries", 0], "short oral"),
        (P, ["evidence", "summaries", 0, "late"], 11), (P, ["payload", "drafts", 0, "consideration", "text"], "false"),
        (W, ["evidence", "items", 1, "zero_after_event_ids"], ["evt.001"]),
    ]:
        reject(edit(clean, filename, path, value), normal, 54, filename)
    steps = json.loads(clean[M])["payload"]["steps"]
    reject(edit(clean, M, ["payload", "steps"], steps[1:]), normal, 54, M)
    steps[0], steps[1] = steps[1], steps[0]
    reject(edit(clean, M, ["payload", "steps"], steps), normal, 54, M)
    empty = edit(clean, M, ["payload", "steps"], [])
    reject(edit(empty, M, ["evidence", "event_ids"], []), normal, 54, M)
    steps = json.loads(stress.clean[M])["payload"]["steps"]
    handoff = next(row for row in steps if row["name"] == "shift_handoff")
    handoff["inputs"][-1] = handoff["inputs"][-1].replace("actor.pharmacist.02", "actor.pharmacist.99")
    reject(edit(stress.clean, M, ["payload", "steps"], steps), stress, 54, M)


@contextmanager
def replacement(path, raw):
    original = path.read_bytes()
    path.write_bytes(raw)
    try:
        yield
    finally:
        path.write_bytes(original)


def changed_sources(box, normal, illegal):
    run = normal.run
    state, _ = truth(run)
    for role, key in ((0, "qty"), (1, "dose_ceiling")):
        path = box.source / N[role]
        obj = json.loads(path.read_bytes())
        rows = obj["shelf"] if role == 0 else obj
        rows[0][key] += 1
        with replacement(path, data(obj)):
            changed = rx.load_run(box.source, *N)
            assert truth(changed)[1] != PINS[0]
            assert rx.validate_bundle_set(normal.clean, changed) == error(53)
            assert rx.validate_bundle_set(rx.build_bundle_set(changed), changed) == []
            assert rx.build_bundle_set(run) == normal.clean

    ledger_path = box.source / N[2]
    historical = deepcopy(state.ledger)
    historical[1]["slots"][0]["due_t"] = 31
    with replacement(ledger_path, b"".join(map(data, historical))):
        earlier = rx.load_run(box.source, *N)
        assert truth(earlier)[1] == PINS[2]
        assert illegal.historical == rx.build_bundle_set(earlier)
        assert rx.validate_bundle_set(illegal.historical, earlier) == []
        for filename in FILES:
            old = json.loads(illegal.historical[filename])
            current = json.loads(normal.clean[filename])
            assert old["payload"] == current["payload"] and old["evidence"] == current["evidence"]
        assert rx.validate_bundle_set(illegal.historical, run) == error(53)
    with replacement(ledger_path, b"".join(map(data, state.ledger))):
        assert rx.build_bundle_set(rx.load_run(box.source, *N)) == normal.clean
    assert truth(run)[0] == state


def purity(box, normal):
    run = normal.run
    state, _ = truth(run)
    detached = run.state
    detached.ledger[1]["slots"][0]["due_t"] = 123
    detached.shelf.clear()
    files = rx.build_bundle_set(run)
    files.pop(M)
    products = rx.project(run.state, run.initial_state())
    products[rx.MAPPER][0]["steps"][0]["inputs"].clear()
    assert rx.build_bundle_set(run) == normal.clean
    project = rx.project

    def false_count(state, prefix):
        result = project(state, prefix)
        result[rx.MONOGRAPH][1]["summaries"][0]["late"] += 1
        return result

    def mutate_state(state, prefix):
        result = project(state, prefix)
        assert state.shelf["drug.short"] == 1
        state.shelf["drug.short"] = True
        return result

    for broken in (false_count, mutate_state):
        with patch.object(rx, "project", broken):
            failure_no_output(run, box.exports, box.exports / "corrupt", "INV-54")
        assert truth(run)[0] == state and rx.build_bundle_set(run) == normal.clean


def verdicts(box, normal, stress, illegal):
    assert illegal.decisions == [dict(index=i, op=op, errors=error(n) if n else [])
                                 for i, (op, n) in enumerate(zip(ILLEGAL, LABELS))]
    assert rx.rxoptima_illegal_passes(illegal)
    for i in range(len(ILLEGAL)):
        doc = json.loads(illegal.raw)
        del doc["trials"][i]
        assert not rx.rxoptima_illegal_passes(replace(illegal, raw=data(doc)))
        assert not rx.rxoptima_illegal_passes(replace(illegal, decisions=illegal.decisions[:i] + illegal.decisions[i+1:]))
    doc = json.loads(illegal.raw)
    doc["trials"][1], doc["trials"][2] = doc["trials"][2], doc["trials"][1]
    assert not rx.rxoptima_illegal_passes(replace(illegal, raw=data(doc)))
    doc = json.loads(illegal.raw)
    doc["trials"][1]["expect_reject"] = "INV-53"
    assert not rx.rxoptima_illegal_passes(replace(illegal, raw=data(doc)))
    decisions = deepcopy(illegal.decisions)
    decisions[1]["errors"][0]["reason"] += "."
    assert not rx.rxoptima_illegal_passes(replace(illegal, decisions=decisions))
    steps = json.loads(stress.clean[M])["payload"]["steps"]
    handoff = next(row for row in steps if row["name"] == "shift_handoff")
    handoff["inputs"] = [s for s in handoff["inputs"] if not s.startswith("transfer=")]
    missing = edit(stress.clean, M, ["payload", "steps"], steps)
    assert not rx.rxoptima_stress_passes(replace(stress, clean=missing, rebuilt=missing.copy()), normal)
    assert not rx.rxoptima_normal_passes(stress) and not rx.rxoptima_stress_column(normal)
    path = box.case("rxoptima_stress.json", S)
    box.cli(path, "SCENARIO RXOPTIMA_STRESS FAIL", 1)
    peer = box.case("rxoptima_normal.json", S)
    box.cli(path, "SCENARIO RXOPTIMA_STRESS FAIL", 1)
    box.cli(peer, "SCENARIO RXOPTIMA_NORMAL FAIL", 1)
    path.unlink()
    peer.write_bytes(normal.raw)
    box.cli(peer, "SCENARIO RXOPTIMA_NORMAL PASS", expected=normal.clean)


def gates(box, normal):
    path = box.case()
    doc = json.loads(path.read_bytes())
    for raw in [b"\xff", b"[]", data({**doc, "other": False}), data({k: v for k, v in doc.items() if k != "ledger"}),
                data({**doc, "trials": []}), data({**doc, "trials": [dict(op="legal", expect_reject=None)]}),
                data({**doc, "trials": [dict(op=["legal"])]}), data({**doc, "trials": [dict(op="other")]}),
                data({**doc, "trials": [dict(op="legal", extra=1.0)]}),
                data(doc).replace(b'"op":', b'"op":"legal","op":'),
                data(doc).replace(b'"legal"', b'NaN'), data(doc).replace(b'"legal"', b'1.0')]:
        path.write_bytes(raw)
        box.cli(path, "INV-52 FAIL", 1)
    for value in ("/opening.json", "dir/../opening.json", "./opening.json", "a//x.json", "a\\b.json",
                  "bad.jsonl", "", N[1]):
        box.cli(box.case(paths=(value, *N[1:])), "INV-52 FAIL", 1)
    for name, to in (("link.json", "opening.json"), ("linked", "scenarios")):
        (box.source / name).symlink_to(box.source / to)
    os.link(box.source / N[0], box.source / "same.json")
    for paths in (("link.json", *N[1:]), (N[0], "same.json", N[2]), (*N[:2], "linked/smoke.jsonl")):
        box.cli(box.case(paths=paths), "INV-52 FAIL", 1)
    for i in range(3):
        paths = list(N)
        paths[i] = "absent" + Path(paths[i]).suffix
        box.cli(box.case(paths=paths), "EXPORT IO FAIL", 2)
    path = box.case()
    event_path = box.source / N[2]
    rows = normal.run.state.ledger
    for raw in (b"".join(map(data, rows[:-1])), data(rows[0]) + data(dict(rows[0], expect_reject="INV-22"))
                + b"".join(map(data, rows[1:])), b"{not json}\n", b"\xff"):
        with replacement(event_path, raw):
            box.cli(path, "SOURCE RUN FAIL", 1)
    for role in N[:2]:
        source = box.source / role
        for raw in (b"{}", source.read_text().encode("utf-16-le")):
            with replacement(source, raw):
                box.cli(path, "INV-23 FAIL", 1)
    for op in ("stale", "mixed"):
        box.cli(box.case(paths=S, trials=[dict(op=op)]), "INV-52 FAIL", 1)
    with replacement(event_path, data(rows[-1])):
        box.cli(box.case(trials=[dict(op="fabricate")]), "INV-52 FAIL", 1)

    for replacement_id in (b"drug.mrn", b"drug.short-", b"drug." + b"a" * 81):
        with replacement(box.source / N[0], (box.source / N[0]).read_bytes().replace(b"drug.trap", replacement_id)), \
             replacement(box.source / N[1], (box.source / N[1]).read_bytes().replace(b"drug.trap", replacement_id)), \
             replacement(event_path, event_path.read_bytes().replace(b"drug.trap", replacement_id)):
            box.cli(box.case(), "INV-52 FAIL", 1)


def failure_no_output(run, root, target, label=None):
    try:
        rx.export_run(run, root, target)
    except rx.Failure as exc:
        assert str(exc) == label
    except OSError:
        assert label is None
    else:
        raise AssertionError(f"unexpected successful export to {target}")


def fd_path(fd):
    if sys.platform == "darwin":
        return Path(os.fsdecode(fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b"\0")[0]))
    return Path(os.readlink(f"/proc/self/fd/{fd}"))


class WriteGuard:
    """CPython's open audit event omits dir_fd. Capture it at the os.open boundary."""
    def __init__(self):
        self.active = False
        self.pending = local()
        self.creates = 0

    def check(self, path, fd=None):
        if isinstance(path, int):
            path = fd_path(path)
        elif fd is not None and fd != -1:
            path = fd_path(fd) / path
        resolved = Path(path).resolve()
        assert self.allowed and (resolved == self.allowed or self.allowed in resolved.parents), resolved

    def audit(self, event, args):
        if not self.active:
            return
        if event == "open":
            path, mode, flags = args
            if flags & (os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_TRUNC | os.O_APPEND):
                self.check(path, getattr(self.pending, "fd", None))
                if flags & os.O_CREAT and not isinstance(path, int):
                    assert flags & os.O_EXCL and flags & os.O_NOFOLLOW
                    self.creates += 1
        elif event in ("os.mkdir", "os.chmod", "os.chown", "os.remove", "os.rmdir", "os.utime"):
            self.check(args[0], args[-1])
        elif event in ("os.rename", "os.link"):
            self.check(args[0], args[2])
            self.check(args[1], args[3])
        elif event == "os.symlink":
            self.check(args[1], args[2])
        elif event in ("os.truncate", "os.mknod", "os.setxattr", "os.removexattr"):
            self.check(args[0])
        elif event.startswith(("socket.", "subprocess.", "os.exec", "os.spawn", "os.posix_spawn", "os.fork", "os.system")):
            raise AssertionError(event)

    @contextmanager
    def enforcing(self, target=None):
        self.allowed = target.resolve() if target else None
        self.creates = 0
        real_open = os.open
        real_write = os.write

        def audited_open(path, flags, mode=0o777, *, dir_fd=None):
            self.pending.fd = dir_fd
            try:
                return real_open(path, flags, mode, dir_fd=dir_fd)
            finally:
                self.pending.fd = None

        def audited_write(fd, buffer):
            self.check(fd)
            return real_write(fd, buffer)

        with patch.object(os, "open", audited_open), patch.object(os, "write", audited_write):
            self.active = True
            try:
                yield
            finally:
                self.active = False


def boundary(box, normal):
    run = normal.run
    state, _ = truth(run)
    parent = box.exports
    guard = WriteGuard()
    sys.addaudithook(guard.audit)
    existing = parent / "exists"
    existing.mkdir(mode=0o700)
    os.link(box.source / N[0], existing / M)
    escape = parent / "escape"
    escape.symlink_to(box.work)
    dangling = parent / "dangling"
    dangling.symlink_to(box.work / "absent")
    public = box.work / "public"
    public.mkdir()
    public.chmod(0o755)
    refused = [(parent, box.work / "outside"), (parent, parent / "a" / ".." / "escaped"),
               (parent, escape / "escaped"), (parent, existing), (parent, dangling),
               (box.source, box.source / "out"), (box.source / "scenarios", box.source / "scenarios" / "out"),
               (public, public / "out")]
    standins = []
    for real in SIBLINGS:
        standin = box.work / real.name
        standin.mkdir(mode=0o700)
        standins.append(standin)
        for directory in (real, standin):
            alias = parent / ("alias-" + directory.name + ("-real" if directory == real else "-test"))
            alias.symlink_to(directory)
            refused.extend([(parent, directory), (directory, directory / "prospective"), (alias, alias / "prospective"),
                            (parent, alias / "prospective")])
        subdir = standin / "nested"
        subdir.mkdir(mode=0o700)
        refused.append((subdir, subdir / "prospective"))
    with patch.object(rx, "PROTECTED", (*rx.PROTECTED, *standins)), guard.enforcing():
        for root, target in refused:
            failure_no_output(run, root, target)
    assert (existing / M).read_bytes() == (box.source / N[0]).read_bytes()

    target = parent / "retry"
    with guard.enforcing(target):
        write = os.write

        def fail_second_write(fd, buffer):
            if guard.creates == 2:
                raise OSError("injected publication failure")
            return write(fd, buffer)

        with patch.object(os, "write", fail_second_write):
            failure_no_output(run, parent, target)
        assert guard.creates == 2 and not target.exists()
        with patch.object(os, "write", lambda fd, buffer: write(fd, buffer[:100])):
            rx.export_run(run, parent, target)
    assert disk(target) == normal.clean
    for epoch in (946684800, 4102444800):
        target = parent / str(epoch)
        with guard.enforcing(target), patch("time.time", return_value=epoch):
            rx.export_run(run, parent, target)
        assert disk(target) == normal.clean
    race = parent / "race"
    barrier = Barrier(2)
    mkdir = os.mkdir

    def competing_mkdir(path, mode, *, dir_fd):
        barrier.wait(timeout=10)
        mkdir(path, mode, dir_fd=dir_fd)

    def compete():
        try:
            rx.export_run(run, parent, race)
        except FileExistsError:
            return False
        return True

    with ThreadPoolExecutor(max_workers=2) as pool, guard.enforcing(race), patch.object(os, "mkdir", competing_mkdir):
        wins = [pool.submit(compete) for _ in range(2)]
        assert sorted(f.result() for f in wins) == [False, True]
        assert guard.creates == 4
    assert disk(race) == normal.clean and rx.validate_bundle_set(disk(race), run) == []
    assert truth(run)[0] == state and data(run.state.ledger) == data(state.ledger)


def check_rxoptima_exports(work):
    receipts()
    roots = [ROOT / "fixtures", ROOT / "scenarios", *(p for p in SIBLINGS if p.exists())]
    before = [tree(root) for root in roots]
    path = work / "rxoptima"
    path.mkdir(mode=0o700)
    box = Sandbox(path)
    normal, stress, illegal = named(box)
    native(normal, False)
    native(stress, True)
    fixtures(box, normal.run)
    other_sources(box)
    mutations(normal, stress)
    changed_sources(box, normal, illegal)
    purity(box, normal)
    verdicts(box, normal, stress, illegal)
    gates(box, normal)
    boundary(box, normal)
    assert [tree(root) for root in roots] == before
    receipts()
