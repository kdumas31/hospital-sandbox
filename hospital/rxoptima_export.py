"""Offline RxOptima exports from an accepted synthetic hospital replay."""
from collections import Counter
from collections.abc import Mapping
from contextlib import contextmanager, ExitStack
from dataclasses import dataclass, field, replace
import errno
from hashlib import sha256
from io import BytesIO
import json
import os
from pathlib import Path
import re
import stat
import sys

import check


ROOT = Path(__file__).resolve().parent
TOOLS = ("workflow-mapper", "guideline-explorer", "formulary-watch", "pt-monograph")
MAPPER, EXPLORER, WATCH, MONOGRAPH = TOOLS
FILENAMES = tuple(tool + ".json" for tool in TOOLS)
# Sibling RxOptima app folders this exporter must never write into. Override with RXOPTIMA_PROJECTS_DIR.
PROJECTS_DIR = Path(os.environ.get("RXOPTIMA_PROJECTS_DIR") or Path.home() / "Projects")
PROTECTED = tuple(PROJECTS_DIR / tool for tool in TOOLS)
ROLES = ("opening", "formulary", "ledger")
NORMAL = ("opening.json", "formulary.json", "scenarios/smoke.jsonl")
STRESS = ("scenarios/shift_opening_stress.json", "formulary.json", "scenarios/shift_stress.jsonl")
NORMAL_DIGEST = "c6db2dead68be03eafcf15e12e2e9ce154e8ab7098e040a9f05612e2ec66fa99"
STRESS_DIGEST = "409ac1d2b4de067bac3ec3515f8aea1f7b33c04648699b54065cf990d4fa8ad5"
EARLIER_DIGEST = "03c59b5c93202e09275b033a67700802af8a2b96a9430b68e1bfc4c5e5c1e4e4"
MESSAGES = {
    "INV-52": "export bundle or bundle set violates its closed tool contract",
    "INV-53": "export manifest is out of sync with the accepted source run",
    "INV-54": "export differs from the deterministic projection of the accepted run",
}
PLANTS = {"malformed": "INV-52", "missing_tool": "INV-52", "missing_field": "INV-52",
          "stale": "INV-53", "mixed": "INV-53", "fabricate": "INV-54"}
MAP = dict(title="Synthetic hospital run", goal="Trace accepted care", process="Medication use and shift coverage")
STEP_CHECK = "Accepted by hospital replay"
STEP_KEYS = "event_id actor_id t duration_min order_id dose_id drug_id bed_id witness_actor_id".split()
ACTS = dict(order="orders", administer="gives", hold="holds", override="overrides", miss="misses")
COUNTS = (*ACTS.values(), "late", "rejected_attempts")
NOTE = ("Synthetic hospital run. Orders {orders}, administrations {gives}, late administrations {late}, "
        "holds {holds}, overrides {overrides}, misses {misses}, rejected attempts {rejected_attempts}.")
DATA_CLASS = "synthetic-hospital/public-contract"
DIR_FLAGS = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


class Failure(ValueError):
    """A validation failure with a single reportable label."""


def errors(label):
    return [dict(invariant_ids=[label], reason=f"{label}: {MESSAGES[label]}")]


def require_valid(result):
    if result:
        raise Failure(result[0]["invariant_ids"][0])


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False).encode("ascii")


def line(obj):
    return canonical(obj) + b"\n"


def logical_path(value):
    return (type(value) is str and "\\" not in value and "\0" not in value
            and all(part not in ("", ".", "..") for part in value.split("/"))
            and not re.search(r"[\ud800-\udfff]", value))


def source_paths(paths):
    return (len(paths) == 3 and all(logical_path(p) and p.endswith(ext)
                                    for p, ext in zip(paths, (".json", ".json", ".jsonl"))))


def descriptor(raw):
    try:
        doc, bad = check.parse(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise Failure("INV-52") from exc
    if (bad or not check.shape(doc, "opening formulary ledger trials")
            or not source_paths(tuple(doc[key] for key in ROLES))
            or len({doc[key] for key in ROLES}) != 3
            or not isinstance(doc["trials"], list) or not doc["trials"]):
        raise Failure("INV-52")
    for row in doc["trials"]:
        if (not (check.shape(row, "op") or check.shape(row, "op expect_reject"))
                or row["op"] not in ("legal", *PLANTS)
                or ("expect_reject" in row and row["expect_reject"] not in tuple(MESSAGES))):
            raise Failure("INV-52")
        if row["op"] in ("stale", "mixed") and tuple(doc[k] for k in ROLES) != NORMAL:
            raise Failure("INV-52")
    return doc


@dataclass(frozen=True)
class Input:
    raw: bytes

    def read_bytes(self):
        return self.raw

    def open(self, mode):
        if mode != "rb":
            raise ValueError(mode)
        return BytesIO(self.raw)


def frozen_value(value):
    """Preserve JSON scalar types and the core State's tuple keys and counters."""
    if isinstance(value, dict):
        return type(value), frozenset((frozen_value(k), frozen_value(v)) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return type(value), tuple(map(frozen_value, value))
    return type(value), value


@dataclass(frozen=True)
class Run:
    input_root: Path
    paths: tuple
    opening: Input
    formulary: Input
    ledger: Input
    _accepted_state: tuple = field(init=False, repr=False)

    def __post_init__(self):
        object.__setattr__(self, "_accepted_state", frozen_value(vars(self.state)))

    def unchanged(self, state):
        return frozen_value(vars(state)) == self._accepted_state

    def initial_state(self):
        return check.load(self.opening, self.formulary)

    @property
    def state(self):
        result = check.replay(self.ledger, self.opening, self.formulary)
        if result is None:
            raise Failure("INV-23")
        if result.rejections or result.state.shift_closed is not True or b"\x00" in self.ledger.raw:
            raise Failure("SOURCE RUN")
        return result.state

    def digest(self, state):
        document = dict(opening=json.loads(self.opening.raw), formulary=json.loads(self.formulary.raw),
                        ledger=state.ledger)
        return sha256(line(document)).hexdigest()


@contextmanager
def handle(path, flags, parent=None):
    fd = os.open(path, flags, dir_fd=parent)
    try:
        yield fd
    finally:
        os.close(fd)


def identity(info):
    return (info.st_dev, info.st_ino)


def snapshot(root_fd, path, seen, invalid):
    parts = path.split("/")
    try:
        with ExitStack() as stack:
            parent = root_fd
            for part in parts[:-1]:
                parent = stack.enter_context(handle(part, DIR_FLAGS, parent))
            fd = stack.enter_context(handle(parts[-1], os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, parent))
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or identity(info) in seen:
                raise Failure("INV-52")
            seen.add(identity(info))
            with os.fdopen(fd, "rb", closefd=False) as source:
                raw = source.read()
    except OSError as exc:
        if exc.errno in (errno.ELOOP, errno.ENOTDIR):
            raise Failure("INV-52") from exc
        raise
    try:
        raw.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise Failure(invalid) from exc
    return Input(raw)


def load_run(input_root, opening, formulary, ledger):
    paths = tuple(os.fspath(p) if isinstance(p, os.PathLike) else p for p in (opening, formulary, ledger))
    if not source_paths(paths) or len(set(paths)) != 3:
        raise Failure("INV-52")
    root = Path(input_root).resolve(strict=True)
    with handle(root, DIR_FLAGS) as fd:
        seen = set()
        op = snapshot(fd, paths[0], seen, "INV-23")
        fm = snapshot(fd, paths[1], seen, "INV-23")
        if check.load(op, fm) is None or b"\x00" in op.raw or b"\x00" in fm.raw:
            raise Failure("INV-23")
        events = snapshot(fd, paths[2], seen, "SOURCE RUN")
    return Run(root, paths, op, fm, events)


def display_name(drug):
    return re.sub(r"[._-]+", " ", drug.removeprefix("drug.")).strip()


def query(name, order, problem):
    words = [name]
    if order["route"] in ("oral", "iv"):
        words.append(order["route"])
    if problem == "synthetic care":
        words.append(problem)
    return " ".join(words)


def step(event):
    inputs = [f"{key}={event[key]}" for key in STEP_KEYS if key in event]
    if event["event_type"] == "shift_handoff":
        inputs.extend("transfer=" + canonical(row).decode("ascii") for row in event["transfers"])
    return dict(name=event["event_type"], status="designed", check=STEP_CHECK, inputs=inputs)


def manifest(tool, paths, digest):
    return dict(schema_version="3D-1", tool=tool, generated_from=list(paths),
                source_run_digest=digest, data_class=DATA_CLASS)


def draft(name, counts):
    return dict(run=dict(drug=name, comparators=[]), consideration=dict(text=NOTE.format(**counts)))


def project(state, prefix):
    """Construct native bodies and evidence from detached replay states."""
    drugs = sorted(state.drugs)
    names = {drug: display_name(drug) for drug in drugs}
    summaries = {drug: dict(drug_id=drug, **dict.fromkeys(COUNTS, 0)) for drug in drugs}
    items = {drug: dict(drug_id=drug, opening_shelf=prefix.shelf[drug], closing_shelf=state.shelf[drug],
                        zero_at_open=prefix.shelf[drug] == 0, zero_after_event_ids=[], miss_event_ids=[])
             for drug in drugs}
    queries, order_ids = [], []
    for event in state.ledger:
        kind = event["event_type"]
        order = state.orders.get(event.get("order_id"), {})
        drug = event.get("drug_id", order.get("drug_id"))
        before = prefix.shelf.get(drug)
        prefix.apply(event)
        if drug not in names:
            continue
        item = items[drug]
        if before > 0 and prefix.shelf[drug] == 0:
            item["zero_after_event_ids"].append(event["event_id"])
        if kind == "miss" and before == 0:
            item["miss_event_ids"].append(event["event_id"])
        if kind in ACTS:
            summaries[drug][ACTS[kind]] += 1
        if kind == "order":
            problem = prefix.episodes[event["episode_id"]]["problem"]
            queries.append(query(names[drug], event, problem))
            order_ids.append(event["order_id"])
        if kind == "administer" and prefix.doses[event["dose_id"]]["late"]:
            summaries[drug]["late"] += 1
    if prefix != state:
        raise Failure("INV-54")
    return {
        MAPPER: (dict(map=MAP.copy(), steps=[step(e) for e in state.ledger]),
                 dict(event_ids=[e["event_id"] for e in state.ledger])),
        EXPLORER: (dict(queries=queries), dict(order_ids=order_ids)),
        WATCH: (dict(filename="formulary.txt", content="".join(n + "\n" for n in names.values())),
                dict(items=list(items.values()))),
        MONOGRAPH: (dict(drafts=[draft(names[d], summaries[d]) for d in drugs]),
                    dict(summaries=list(summaries.values()))),
    }


def build_bundle_set(run):
    state = run.state
    digest = run.digest(state)
    products = project(state, run.initial_state())
    if not isinstance(products, Mapping) or set(products) != set(TOOLS):
        raise Failure("INV-52")
    files = {}
    try:
        for tool, filename in zip(TOOLS, FILENAMES):
            payload, evidence = products[tool]
            files[filename] = line(dict(manifest=manifest(tool, run.paths, digest), payload=payload, evidence=evidence))
    except (TypeError, ValueError, RecursionError) as exc:
        raise Failure("INV-52") from exc
    require_valid(validate_bundle_set(files, run))
    if not run.unchanged(state):
        raise Failure("INV-54")
    return files


def array(values, predicate):
    return type(values) is list and all(predicate(value) for value in values)


def count(value):
    return check.integer(value) and value >= 0


def name_valid(value):
    return type(value) is str and len(value) <= 80 and re.fullmatch(r"[a-z0-9]+(?: [a-z0-9]+)*", value) is not None


# The closed ASCII name grammar already excludes punctuation, mixed case and multiline PHI patterns.
PHI = re.compile(r"\b(?:mrn|dob|date of birth|medical record|ssn|chief complaint|hpi|history of present illness|"
                 r"assessment and plan|\d{6,}|\d{3} \d{3} \d{4})\b|"
                 r"\b(?:patient|pt)\s*(?:name|is|was|presents|reports|states|denies)\b|"
                 r"\b\d{1,3}\s*(?:yo|year old)\b", re.ASCII)


def query_valid(value):
    return name_valid(value) and not PHI.search(value)


def native_text(value):
    return type(value) is str and bool(value.strip()) and "\0" not in value


def step_valid(row):
    return (check.shape(row, "name status check inputs") and native_text(row["name"])
            and row["status"] == "designed" and row["check"] == STEP_CHECK
            and array(row["inputs"], native_text) and len(canonical(row)) <= 1_000_000)


def item_valid(row):
    return (check.shape(row, "drug_id opening_shelf closing_shelf zero_at_open zero_after_event_ids miss_event_ids")
            and check.local_id(row["drug_id"]) and count(row["opening_shelf"]) and count(row["closing_shelf"])
            and type(row["zero_at_open"]) is bool and array(row["zero_after_event_ids"], check.local_id)
            and array(row["miss_event_ids"], check.local_id))


def watch_text(value):
    if type(value) is not str or not value.endswith("\n"):
        return False
    names = value[:-1].split("\n")
    return all(map(name_valid, names)) and len(set(names)) == len(names)


def draft_valid(row):
    return (check.shape(row, "run consideration") and check.shape(row["run"], "drug comparators")
            and name_valid(row["run"]["drug"]) and row["run"]["comparators"] == []
            and check.shape(row["consideration"], "text") and type(row["consideration"]["text"]) is str
            and bool(row["consideration"]["text"]))


def summary_valid(row):
    return (check.shape(row, "drug_id " + " ".join(COUNTS))
            and check.local_id(row["drug_id"]) and all(count(row[k]) for k in COUNTS))


def contract(tool, obj):
    if not check.shape(obj, "manifest payload evidence"):
        return False
    m, p, e = (obj[k] for k in ("manifest", "payload", "evidence"))
    if not (check.shape(m, "schema_version tool source_run_digest generated_from data_class")
            and m["schema_version"] == "3D-1" and m["tool"] == tool and m["data_class"] == DATA_CLASS
            and type(m["source_run_digest"]) is str and re.fullmatch("[0-9a-f]{64}", m["source_run_digest"])
            and type(m["generated_from"]) is list and source_paths(m["generated_from"])):
        return False
    if tool == MAPPER:
        return (check.shape(p, "map steps") and p["map"] == MAP and array(p["steps"], step_valid)
                and check.shape(e, "event_ids") and array(e["event_ids"], check.local_id))
    if tool == EXPLORER:
        return (check.shape(p, "queries") and array(p["queries"], query_valid)
                and check.shape(e, "order_ids") and array(e["order_ids"], check.local_id))
    if tool == WATCH:
        return (check.shape(p, "filename content") and p["filename"] == "formulary.txt" and watch_text(p["content"])
                and check.shape(e, "items") and array(e["items"], item_valid))
    return (tool == MONOGRAPH and check.shape(p, "drafts") and array(p["drafts"], draft_valid)
            and check.shape(e, "summaries") and array(e["summaries"], summary_valid))


def decode(tool, raw):
    if type(raw) is bytes:
        obj, bad = check.parse(raw)
        if not bad and contract(tool, obj) and raw == line(obj):
            return obj
    raise Failure("INV-52")


def mapper_matches(state, payload, evidence):
    if evidence["event_ids"] != [e["event_id"] for e in state.ledger] or len(payload["steps"]) != len(state.ledger):
        return False
    for body, event in zip(payload["steps"], state.ledger):
        inputs = [f"event_id={event['event_id']}", f"actor_id={event['actor_id']}",
                  f"t={event['t']}", f"duration_min={event['duration_min']}"]
        for field in ("order_id", "dose_id", "drug_id", "bed_id", "witness_actor_id"):
            if field in event:
                inputs.append(field + "=" + event[field])
        for transfer in event.get("transfers", []):
            inputs.append("transfer=" + canonical(transfer).decode("ascii"))
        if body["name"] != event["event_type"] or body["inputs"] != inputs:
            return False
    return True


def explorer_matches(state, payload, evidence):
    orders = [event for event in state.ledger if event["event_type"] == "order" and event["drug_id"] in state.drugs]
    expected = []
    for order in orders:
        parts = [display_name(order["drug_id"])]
        if order["route"] in ("oral", "iv"):
            parts.append(order["route"])
        if state.episodes[order["episode_id"]]["problem"] == "synthetic care":
            parts.append("synthetic care")
        expected.append(" ".join(parts))
    return payload["queries"] == expected and evidence["order_ids"] == [o["order_id"] for o in orders]


def watch_matches(state, payload, evidence):
    drugs = sorted(state.drugs)
    if payload["content"] != "".join(display_name(d) + "\n" for d in drugs):
        return False
    counts = state.opening.copy()
    expected = {d: dict(drug_id=d, opening_shelf=counts[d], zero_at_open=counts[d] == 0,
                        closing_shelf=state.shelf[d], zero_after_event_ids=[], miss_event_ids=[]) for d in drugs}
    for event in state.ledger:
        kind = event["event_type"]
        if kind == "miss":
            drug = state.orders[event["order_id"]]["drug_id"]
            if drug in expected and counts[drug] == 0:
                expected[drug]["miss_event_ids"].append(event["event_id"])
        drug = event.get("drug_id")
        if drug not in expected:
            continue
        delta = (check.CS_ADC_DELTA.get(kind, 0) if drug in state.vault_opening
                 else check.DELTA.get(kind, (0,))[0])
        previous = counts[drug]
        counts[drug] += delta * event.get("qty", 0)
        if previous > 0 and not counts[drug]:
            expected[drug]["zero_after_event_ids"].append(event["event_id"])
    return canonical(evidence["items"]) == canonical(list(expected.values()))


def monograph_matches(state, payload, evidence):
    drugs = sorted(state.drugs)
    events = {d: Counter() for d in drugs}
    for event in state.ledger:
        if "order_id" in event:
            order = state.orders[event["order_id"]]
            if order["drug_id"] in events:
                events[order["drug_id"]][event["event_type"]] += 1
    drafts, summaries = [], []
    for drug in drugs:
        counts = events[drug]
        late = sum(d.get("late") is True for d in state.doses.values() if d["drug_id"] == drug)
        row = dict(drug_id=drug, orders=counts["order"], gives=counts["administer"], late=late,
                   holds=counts["hold"], overrides=counts["override"], misses=counts["miss"], rejected_attempts=0)
        summaries.append(row)
        drafts.append(dict(run=dict(drug=display_name(drug), comparators=[]), consideration=dict(text=NOTE.format(**row))))
    return canonical(payload["drafts"]) == canonical(drafts) and canonical(evidence["summaries"]) == canonical(summaries)


MATCHES = dict(zip(TOOLS, (mapper_matches, explorer_matches, watch_matches, monograph_matches)))


def validate_members(members, run):
    try:
        objects = [(tool, decode(tool, raw)) for tool, raw in members]
    except Failure:
        return errors("INV-52")
    state = run.state
    digest = run.digest(state)
    for tool, obj in objects:
        if obj["manifest"] != manifest(tool, run.paths, digest):
            return errors("INV-53")
    if not run.unchanged(state):
        return errors("INV-54")
    for tool, obj in objects:
        if not MATCHES[tool](state, obj["payload"], obj["evidence"]):
            return errors("INV-54")
    return []


def validate_bundle(tool, raw_bytes, run):
    if tool not in TOOLS:
        return errors("INV-52")
    return validate_members([(tool, raw_bytes)], run)


def validate_bundle_set(files, run):
    if not isinstance(files, Mapping) or set(files) != set(FILENAMES):
        return errors("INV-52")
    return validate_members(((tool, files[tool + ".json"]) for tool in TOOLS), run)


def validate_clean(files, run):
    require_valid(validate_bundle_set(files, run))
    for tool in TOOLS:
        require_valid(validate_bundle(tool, files[tool + ".json"], run))


def clean_pair(run):
    clean = build_bundle_set(run)
    validate_clean(clean, run)
    rebuilt = build_bundle_set(run)
    validate_clean(rebuilt, run)
    if clean != rebuilt:
        raise Failure("INV-54")
    return clean, rebuilt


@contextmanager
def destination(run, out_root, out_dir):
    root, target = Path(out_root), Path(out_dir)
    if ".." in root.parts or ".." in target.parts or not target.name:
        raise OSError("invalid export destination")
    root, parent = root.absolute(), target.absolute().parent
    parent_info = parent.stat()
    if not os.path.samestat(parent_info, root.stat()):
        raise OSError("destination must be a direct child")
    resolved = root.resolve(strict=True)
    excluded = {identity(path.stat()) for path in (run.input_root, *PROTECTED) if path.exists()}
    ancestors = set(parent.parents)
    if any(identity(p.stat()) == identity(parent_info) for p in ancestors):
        raise OSError("destination traverses its output root")
    if any(identity(p.stat()) in excluded for p in ancestors.union(root.parents)):
        raise OSError("protected directory")
    with ExitStack() as handles:
        fd = handles.enter_context(handle(resolved.anchor, DIR_FLAGS))
        for component in resolved.parts[1:]:
            fd = handles.enter_context(handle(component, DIR_FLAGS, fd))
            if identity(os.fstat(fd)) in excluded:
                raise OSError("protected directory")
        info = os.fstat(fd)
        if (info.st_uid != os.getuid() or info.st_mode & 0o077
                or identity(info) != identity(parent.stat())):
            raise OSError("private output parent required")
        try:
            os.stat(target.name, dir_fd=fd, follow_symlinks=False)
        except FileNotFoundError:
            yield fd, target.name
        else:
            raise FileExistsError(target)


def same_entry(parent, name, expected):
    try:
        return identity(os.stat(name, dir_fd=parent, follow_symlinks=False)) == expected
    except FileNotFoundError:
        return False


def publish(files, parent, name):
    os.mkdir(name, mode=0o700, dir_fd=parent)
    owned = identity(os.stat(name, dir_fd=parent, follow_symlinks=False))
    try:
        with handle(name, DIR_FLAGS, parent) as fd:
            if identity(os.fstat(fd)) != owned:
                raise OSError("export directory changed")
            children = {}
            try:
                for filename in FILENAMES:
                    child = os.open(filename, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=fd)
                    try:
                        children[filename] = identity(os.fstat(child))
                        remaining = memoryview(files[filename])
                        while remaining:
                            written = os.write(child, remaining)
                            if not written:
                                raise OSError("incomplete export write")
                            remaining = remaining[written:]
                    finally:
                        os.close(child)
            except BaseException:
                for filename, inode in children.items():
                    if same_entry(fd, filename, inode):
                        os.unlink(filename, dir_fd=fd)
                raise
    except BaseException:
        if same_entry(parent, name, owned):
            os.rmdir(name, dir_fd=parent)
        raise


def export_run(run, out_root, out_dir):
    with destination(run, out_root, out_dir) as (parent, name):
        files, _ = clean_pair(run)
        publish(files, parent, name)


def earlier_revision(run):
    if run.paths != NORMAL or run.digest(run.state) != NORMAL_DIGEST:
        raise Failure("INV-52")
    revision = []
    with run.ledger.open("rb") as source:
        for raw in source:
            event, _ = check.parse(raw)
            if event["event_id"] == "evt.002":
                event["slots"][0]["due_t"] = 31
                raw = line(event)
            revision.append(raw)
    earlier = replace(run, ledger=Input(b"".join(revision)))
    if earlier.digest(earlier.state) != EARLIER_DIGEST:
        raise Failure("INV-54")
    return earlier


def trial(op, clean, run, historical):
    files = clean.copy()
    mapper, explorer, watch, monograph = FILENAMES
    if op == "legal":
        for tool in TOOLS:
            result = validate_bundle(tool, files[tool + ".json"], run)
            if result:
                return result
    elif op == "malformed":
        return validate_bundle(MAPPER, files[mapper][:-2], run)
    elif op == "missing_tool":
        del files[watch]
    elif op == "missing_field":
        obj = json.loads(files[monograph])
        del obj["payload"]["drafts"][0]["run"]["drug"]
        return validate_bundle(MONOGRAPH, line(obj), run)
    elif op == "fabricate":
        obj = json.loads(files[explorer])
        obj["evidence"]["order_ids"][0] = "order.ghost"
        return validate_bundle(EXPLORER, line(obj), run)
    elif op == "stale":
        files = historical.copy()
    elif op == "mixed":
        files[explorer] = historical[explorer]
    return validate_bundle_set(files, run)


@dataclass
class CaseResult:
    raw: bytes
    run: Run
    clean: dict
    rebuilt: dict
    decisions: list
    historical: dict


def evaluate(raw, run):
    doc = descriptor(raw)
    ops = [row["op"] for row in doc["trials"]]
    state = run.state
    earlier = earlier_revision(run) if any(op in ("stale", "mixed") for op in ops) else None
    earlier_state = earlier.state if earlier else None
    if "missing_field" in ops and not state.drugs:
        raise Failure("INV-52")
    if "fabricate" in ops:
        first = next((e for e in state.ledger if e["event_type"] == "order" and e["drug_id"] in state.drugs), None)
        if first is None or first["order_id"] == "order.ghost":
            raise Failure("INV-52")
    clean, rebuilt = clean_pair(run)
    historical = clean_pair(earlier)[0] if earlier else {}
    decisions = []
    for index, op in enumerate(ops):
        decisions.append(dict(index=index, op=op, errors=trial(op, clean, run, historical)))
        if run.state != state or (earlier and earlier.state != earlier_state) or clean != rebuilt:
            raise Failure("INV-54")
    return CaseResult(raw, run, clean, rebuilt, decisions, historical)


def column(result, paths, digest, ops):
    if result is None:
        return False
    trials = [dict(op=op) if op == "legal" else dict(op=op, expect_reject=PLANTS[op]) for op in ops]
    expected = [dict(index=i, op=op, errors=[] if op == "legal" else errors(PLANTS[op])) for i, op in enumerate(ops)]
    doc = dict(zip(ROLES, paths), trials=trials)
    run = result.run
    try:
        actual = descriptor(result.raw)
    except Failure:
        return False
    return (actual == doc and run.paths == paths and run.digest(run.state) == digest
            and canonical(result.decisions) == canonical(expected)
            and result.clean == result.rebuilt and not validate_bundle_set(result.clean, run)
            and all(not validate_bundle(tool, result.clean[tool + ".json"], run) for tool in TOOLS))


def measurements(files):
    mapper, explorer, watch, mono = [json.loads(files[name]) for name in FILENAMES]
    steps = mapper["payload"]["steps"]
    items = watch["evidence"]["items"]
    rows = mono["evidence"]["summaries"]
    return (len(steps), sum(s.startswith("transfer=") for row in steps for s in row["inputs"]),
            len(explorer["payload"]["queries"]), len(items), sum(i["zero_at_open"] for i in items),
            sum(len(i["zero_after_event_ids"]) for i in items), len(rows), sum(r["gives"] for r in rows),
            sum(r["late"] for r in rows), sum(len(i["miss_event_ids"]) for i in items))


def rxoptima_normal_passes(result):
    return (column(result, NORMAL, NORMAL_DIGEST, ["legal"])
            and measurements(result.clean) == (9, 0, 1, 3, 0, 0, 3, 1, 0, 0))


def rxoptima_stress_column(result):
    return (column(result, STRESS, STRESS_DIGEST, ["legal"])
            and measurements(result.clean) == (15, 3, 2, 3, 1, 1, 3, 2, 1, 0))


def rxoptima_stress_passes(result, normal):
    if not rxoptima_stress_column(result) or not rxoptima_normal_passes(normal):
        return False
    return tuple(a - b for a, b in zip(measurements(result.clean), measurements(normal.clean))) == (
        6, 3, 1, 0, 1, 1, 0, 1, 1, 0)


def rxoptima_illegal_passes(result):
    return (column(result, NORMAL, NORMAL_DIGEST, ["legal", *PLANTS, "legal"])
            and not validate_bundle_set(result.historical, earlier_revision(result.run)))


def read_case(path):
    raw = path.read_bytes()
    doc = descriptor(raw)
    return raw, load_run(ROOT, *(doc[k] for k in ROLES))


def verdict(path, result):
    if path.name == "rxoptima_normal.json":
        passed = rxoptima_normal_passes(result)
    elif path.name == "rxoptima_illegal.json":
        passed = rxoptima_illegal_passes(result)
    elif path.name == "rxoptima_stress.json":
        try:
            normal = evaluate(*read_case(path.with_name("rxoptima_normal.json")))
        except (Failure, OSError):
            normal = None
        passed = rxoptima_stress_passes(result, normal)
    else:
        for row in result.decisions:
            require_valid(row["errors"])
        return "EXPORT"
    label = "SCENARIO " + path.stem.upper()
    if not passed:
        raise Failure(label)
    return label


def main(argv=None):
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("case", type=Path)
    parser.add_argument("--out-root", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args(argv)
    try:
        raw, run = read_case(args.case)
        with destination(run, args.out_root, args.out) as (parent, name):
            result = evaluate(raw, run)
            label = verdict(args.case, result)
            publish(result.clean, parent, name)
    except Failure as exc:
        print(f"{exc} FAIL")
        return 1
    except OSError:
        print("EXPORT IO FAIL")
        return 2
    print(f"{label} PASS")
    return 0


if __name__ == "__main__":
    sys.exit(main())
