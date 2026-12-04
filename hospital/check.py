"""Replay the synthetic single-hospital ledger."""
import argparse
from bisect import bisect_right, insort
from collections import Counter, defaultdict
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
IDS = tuple(f"INV-{n:02}" for n in range(1, 49))
CS = "drug.hydromorphone"
VIAL_MG = 2
CS_ROW = dict(drug_id=CS, dose_unit="mg", dose_ceiling=2, route="iv", allergen_keys=[],
              duplicate_group="group.hydromorphone", controlled=True, schedule="CII")
BLOOD = "blood.prbc"
BLOOD_NAMESPACE = re.compile(r"blood\.[a-z0-9._-]+")
LAB_TIMES = {"collection_t", "known_t"}
BED_IDS = tuple(f"bed.ms.{n:02}" for n in range(1, 5))
ROLES = {f"actor.{role}.{n:02}": role for role, n in (
    ("prescriber", 1), ("pharmacist", 1), ("nurse", 1), ("nurse", 2)
)}
P, F, N = "prescriber", "pharmacist", "nurse"
ARRIVAL = "patient_id episode_id bed_id problem allergen_keys baseline exit_predicate"
BINDING = "order_id patient_id episode_id drug_id slot_id".split()
MOVE = "dose_id drug_id patient_id episode_id bed_id qty"
SCHEMA = {
    "admit": (0, (P,), ARRIVAL),
    "refuse_entry": (0, (P,), ARRIVAL + " reason"),
    "order": (0, (P,), "order_id patient_id episode_id drug_id dose dose_unit route start_min stop_min slots"),
    "verify": (10, (F,), "order_id"),
    "hold": (0, (F,), "order_id reason"),
    "discontinue": (0, (P, F), "order_id reason"),
    "override": (0, (P,), "order_id patient_id"),
    "dispense": (5, (F,), MOVE + " order_id slot_id"),
    "administer": (15, (N,), MOVE + " order_id slot_id dose route"),
    "waste_shelf": (5, (F,), "drug_id qty"),
    "waste_bedside": (5, (N,), MOVE),
    "return": (5, (F,), MOVE),
    "observe": (0, (P, N), "observation_id patient_id episode_id name value stable"),
    "miss": (0, (N,), "order_id patient_id episode_id slot_id"),
    "release_bed": (0, (P,), "episode_id patient_id bed_id"),
    "close_episode": (0, (P,), "episode_id patient_id"),
    "restock": (0, (F,), "drug_id qty"),
    "shift_change": (0, (P, F, N), ""),
}
CLINICAL = set("order verify hold discontinue override dispense administer waste_bedside return observe miss".split())
IDENTITY = set("admit order override dispense administer waste_bedside return observe miss release_bed close_episode".split())
CUSTODY = {"dispense", "administer", "waste_bedside", "return"}
CS_SCHEMA = {"vault_to_adc": (5, (F,), "drug_id"), "cs_count": (5, (F, N), "drug_id")}
SHIFT_SCHEMA = dict(SCHEMA, shift_handoff=(0, (P,), "transfers"))
# These keys are allowed on the corresponding CS form. Its custody gate validates them.
CS_FIELDS = {"vault_to_adc": {"qty"}, "cs_count": {"location", "counted_qty", "witness_actor_id"},
             "waste_shelf": {"witness_actor_id"}, "administer": {"close_dose"},
             "waste_bedside": {"amount_mg", "close_dose", "witness_actor_id"},
             "return": {"amount_mg", "close_dose"}}
CS_OUTCOME = {"administer": "administered_mg", "waste_bedside": "wasted_mg", "return": "returned_mg"}
CS_ADC_DELTA = {"vault_to_adc": 1, "dispense": -1, "return": 1, "waste_shelf": -1}
DOCUMENTARY = set("shelf bedside total on_hand total_delta shelf_delta bedside_delta".split())
DELTA = {
    "restock": (1, 0, 1), "dispense": (-1, 1, 0), "administer": (0, -1, -1),
    "waste_shelf": (-1, 0, -1), "waste_bedside": (0, -1, -1), "return": (1, -1, 0),
}

MESSAGES = {
    1: 'identity fields differ from the applied binding',
    2: 'timestamp is not an in-window integer in file order',
    3: 'patient already has an episode record',
    4: 'bed is already occupied',
    5: 'admit with zero free beds',
    6: 'refusal reason does not match beds and problem',
    7: 'actor is not the roster role for this event',
    8: 'hands-on interval is outside the shift or overlaps this actor',
    9: 'dispense without a live verified order for this patient and drug',
    10: 'administer without live order, bedside dose, and exact patient match',
    11: 'verify allergy match without an applied override for this order',
    12: 'verify dose is above the ceiling or the unit or route differs',
    13: 'verify while another standing verified order shares duplicate_group',
    14: 'shelf would become negative',
    15: 'bedside would become negative',
    16: 'quantity identity would break or quantity is set by documentation',
    17: 'dose_id is unknown, rebound, or already terminal',
    18: 'slot already has a dispensed or administered unit',
    19: 'close_episode before release, with unresolved custody, or with a false exit comparison',
    20: 'release_bed is early, or a clinical act names an episode that is not open',
    21: 'restock does not match one unused scheduled triple',
    22: 'event_id is missing, duplicated, or not a legal id',
    23: 'opening is not the t=0 empty hospital',
    24: 'event type or payload is outside the legal schema',
    25: 'clinical belief was rewritten by something other than observe',
    26: 'order transition is not one of the legal edges',
    27: 'miss is not a single omission of a live unadministered slot',
    28: 'shift_change is not the single marker at t=720, or an event follows it',
    29: 'the event names an id that applied state does not contain',
    30: 'qty is not the canonical integer for this type',
    31: 'exit predicate is not the one stored comparison',
    32: "drug move is not on the open episode's bed",
    33: "lab times are not a both-or-neither pair of in-window integers",
    34: "collection_t is not the event t, or collection_t is after known_t",
    35: "exit comparison counts a lab result that is not known yet",
    36: "watch flag is not a boolean",
    37: "bed place_type does not match the required watch",
    38: "admit names a bed that is out of service",
    39: "transfer admit is not an open med-surg episode moving to icu after an unstable observation",
    40: "resource verify is not one packed red cell unit",
    41: "resource id is not the catalog packed red cell unit",
    42: "resource miss while a packed red cell unit is on the shelf",
    43: "controlled waste requires a distinct available authorized witness",
    44: "controlled transfer or dose disposition breaks custody conservation",
    45: "controlled count lacks a valid witness or differs from the custody ledger",
    46: "handoff does not cover each outgoing nurse and pharmacist exactly once",
    47: "responsibility is missing, duplicated, or assigned to an ineligible actor",
    48: "action violates the crew window or the handoff and close sequence",
}
SHIFT_MESSAGES = {**MESSAGES, 28: "event follows the final shift_change at t=1440"}


def integer(value):
    return type(value) is int


def local_id(value):
    return isinstance(value, str) and re.fullmatch(r"[a-z0-9._-]+", value) is not None


def strings(value):
    return (isinstance(value, list) and all(isinstance(item, str) for item in value)
            and len(set(value)) == len(value))


def shape(obj, fields):
    return isinstance(obj, dict) and obj.keys() == set(fields.split())


def predicate(obj):
    return (shape(obj, "field op value required_slot_count")
            and obj["field"] == "slots_met_and_stable" and obj["op"] == "eq"
            and obj["value"] is True and integer(obj["required_slot_count"])
            and obj["required_slot_count"] >= 1)


def parse(raw):
    """Keep the first occurrence for diagnostic checks, flagging duplicate keys."""
    duplicate = False

    def pairs(items):
        nonlocal duplicate
        result = {}
        for key, value in items:
            if key in result:
                duplicate = True
            else:
                result[key] = value
        return result

    def invalid_constant(value):
        raise ValueError(value)

    def has_float(value):
        if isinstance(value, dict):
            return any(has_float(item) for item in value.values())
        if isinstance(value, list):
            return any(has_float(item) for item in value)
        return type(value) is float

    try:
        obj = json.loads(raw, object_pairs_hook=pairs, parse_constant=invalid_constant)
        return obj, duplicate or has_float(obj)
    except (ValueError, RecursionError):
        return None, True


def icu_roster(rows, med_surg):
    if (not isinstance(rows, list) or len(rows) <= len(med_surg)
            or any(row not in rows for row in med_surg)):
        return None
    roster = {}
    for row in rows:
        if row in med_surg:
            continue
        if not isinstance(row, dict):
            return None
        bed = row.get("bed_id")
        service = row.get("in_service", True)
        expected = dict(med_surg[0], bed_id=bed, place_type="icu")
        if (not isinstance(bed, str) or not re.fullmatch(r"bed\.icu\.(0[1-9]|[1-9][0-9])", bed)
                or bed in roster or type(service) is not bool
                or {key: value for key, value in row.items() if key != "in_service"} != expected):
            return None
        roster[bed] = service
    return roster if len(roster) == len(rows) - len(med_surg) else None


def shift_roster(opening):
    roster = {}
    for key, start, end in (("actors", 0, 720), ("night_actors", 720, 1440)):
        rows = opening[key]
        if not isinstance(rows, list):
            return None
        counts = Counter()
        for row in rows:
            if not shape(row, "actor_id role shift_start shift_end"):
                return None
            actor, role = row["actor_id"], row["role"]
            if (not local_id(actor) or actor in roster or role not in (P, F, N)
                    or not integer(row["shift_start"]) or not integer(row["shift_end"])
                    or (row["shift_start"], row["shift_end"]) != (start, end)):
                return None
            roster[actor] = (role, start, end)
            counts[role] += 1
        if counts[P] != 1 or counts[F] != 1 or counts[N] < 2:
            return None
    return roster


def load(opening_path, formulary_path):
    opening, bad_opening = parse(opening_path.read_bytes())
    formulary, bad_formulary = parse(formulary_path.read_bytes())
    fields = "t shift beds actors shelf restock_schedule"
    if bad_opening or bad_formulary or not isinstance(opening, dict):
        return None
    multi_shift = "night_actors" in opening
    optional = {"resources"} if multi_shift else {"resources", "vault"}
    if multi_shift:
        fields += " night_actors"
    if opening.keys() - optional != set(fields.split()):
        return None
    resources = {}
    if "resources" in opening:
        row = dict(resource_id=BLOOD, dose_unit="unit", route="iv")
        if opening["resources"] != [row]:
            return None
        resources[BLOOD] = opening["resources"][0]
    horizon = 1440 if multi_shift else 720
    if not integer(opening["t"]) or opening["t"] != 0 or opening["shift"] != {"start": 0, "end": horizon}:
        return None
    shift = opening["shift"]
    if not all(integer(value) for value in shift.values()):
        return None
    beds = [dict(bed_id=bed, place_type="bed", occupancy="empty",
                 occupant_patient_id=None, occupant_episode_id=None) for bed in BED_IDS]
    rows = opening["beds"]
    shape_v1 = isinstance(rows, list) and len(rows) == len(beds) and all(row in rows for row in beds)
    icu = {} if shape_v1 else icu_roster(rows, beds)
    if icu is None:
        return None
    rows = opening["actors"]
    roster = {}
    if multi_shift:
        roster = shift_roster(opening)
        if roster is None:
            return None
    else:
        actors = [dict(actor_id=actor, role=role, shift_start=0, shift_end=720)
                  for actor, role in ROLES.items()]
        if not isinstance(rows, list) or len(rows) != len(actors) or any(row not in rows for row in actors):
            return None
        if any(not integer(row[key]) for row in rows for key in ("shift_start", "shift_end")):
            return None
    if not isinstance(formulary, list) or not all(
        (shape(row, "drug_id dose_unit dose_ceiling route allergen_keys duplicate_group")
         or (row == CS_ROW and row["controlled"] is True))
        and local_id(row["drug_id"]) and isinstance(row["dose_unit"], str)
        and integer(row["dose_ceiling"]) and row["dose_ceiling"] >= 1
        and isinstance(row["route"], str) and strings(row["allergen_keys"])
        and isinstance(row["duplicate_group"], str) and row["duplicate_group"] for row in formulary
    ):
        return None
    drugs = {row["drug_id"]: row for row in formulary}
    marked = drugs.get(CS, {}).get("controlled", False)
    if marked != ("vault" in opening):
        return None
    vault = {}
    if marked:
        rows = opening["vault"]
        if (not isinstance(rows, list) or len(rows) != 1 or not shape(rows[0], "drug_id qty")
                or rows[0]["drug_id"] != CS or not integer(rows[0]["qty"]) or rows[0]["qty"] < 0):
            return None
        vault[CS] = rows[0]["qty"]
    if any(BLOOD_NAMESPACE.fullmatch(drug) for drug in drugs) or drugs.keys() & resources.keys():
        return None
    stock_ids = drugs.keys() | resources.keys()
    shelf = opening["shelf"]
    if len(drugs) != len(formulary) or not isinstance(shelf, list) or not all(
        shape(row, "drug_id qty") and local_id(row["drug_id"])
        and integer(row["qty"]) and row["qty"] >= 0 for row in shelf
    ):
        return None
    quantities = {row["drug_id"]: row["qty"] for row in shelf}
    if len(quantities) != len(shelf) or quantities.keys() != stock_ids:
        return None
    schedule = opening["restock_schedule"]
    if not isinstance(schedule, list) or not all(
        shape(row, "t drug_id qty") and integer(row["t"]) and 0 <= row["t"] < horizon
        and local_id(row["drug_id"]) and row["drug_id"] in stock_ids
        and row["drug_id"] not in vault
        and integer(row["qty"]) and row["qty"] >= 1 for row in schedule
    ):
        return None
    schedule = Counter(triple(row) for row in schedule)
    if shape_v1:
        return State(drugs, quantities, schedule, resources=resources, vault_opening=vault, roster=roster)
    ids = BED_IDS + tuple(sorted(icu))
    return State(drugs, quantities, schedule, beds=dict.fromkeys(ids),
                 place_of={bed: "icu" if bed in icu else "bed" for bed in ids},
                 in_service={bed: icu.get(bed, True) for bed in ids}, resources=resources, vault_opening=vault,
                 roster=roster)


def triple(event):
    return event.get("t"), event.get("drug_id"), event.get("qty")


@dataclass
class State:
    drugs: dict
    opening: dict
    schedule: Counter
    beds: dict = field(default_factory=lambda: dict.fromkeys(BED_IDS))
    patients: dict = field(default_factory=dict)
    episodes: dict = field(default_factory=dict)
    orders: dict = field(default_factory=dict)
    doses: dict = field(default_factory=dict)
    observations: dict = field(default_factory=dict)
    observation_positions: dict = field(init=False, default_factory=dict)
    overrides: dict = field(default_factory=dict)
    misses: dict = field(default_factory=dict)
    intervals: dict = field(default_factory=lambda: defaultdict(list))
    movements: dict = field(init=False)
    shelf: dict = field(init=False)
    ledger: list = field(default_factory=list)
    peak: int = 0
    shift_closed: bool = False
    place_of: dict = field(default_factory=dict)
    in_service: dict = field(default_factory=dict)
    resources: dict = field(default_factory=dict)
    vault_opening: dict = field(default_factory=dict)
    vault: dict = field(init=False)
    roster: dict = field(default_factory=dict)
    handoff_applied: bool = False
    bed_owners: dict = field(default_factory=dict)
    dose_owners: dict = field(default_factory=dict)
    order_owners: dict = field(default_factory=dict)

    @property
    def horizon(self):
        return 1440 if self.roster else 720

    def crew(self, role, t):
        return sorted(actor for actor, (job, start, end) in self.roster.items()
                      if job == role and start <= t < end)

    def owner_maps(self):
        return (("beds", self.bed_owners), ("doses", self.dose_owners), ("orders", self.order_owners))

    def apply_ownership(self, e):
        kind = e["event_type"]
        if kind == "shift_handoff":
            for row in e["transfers"]:
                for items, owners in self.owner_maps():
                    for key in row[items]:
                        owners[key] = row["to_actor_id"]
            self.handoff_applied = True
        elif kind == "admit":
            bed = e["bed_id"]
            previous = self.episodes.get(e["episode_id"])
            if previous:
                self.bed_owners[bed] = self.bed_owners.pop(previous["bed_id"])
            else:
                nurses = self.crew(N, e["t"])
                self.bed_owners[bed] = nurses[sorted(self.beds).index(bed) % len(nurses)]
        elif kind == "release_bed":
            del self.bed_owners[e["bed_id"]]
        elif kind == "dispense":
            self.dose_owners[e["dose_id"]] = e["actor_id"]
        elif kind in CUSTODY:
            del self.dose_owners[e["dose_id"]]
        elif kind == "order":
            pharmacist, = self.crew(F, e["t"])
            self.order_owners[e["order_id"]] = pharmacist
        elif kind in ("verify", "hold", "discontinue"):
            self.order_owners.pop(e["order_id"], None)

    def __post_init__(self):
        self.shelf = self.opening.copy()
        self.vault = self.vault_opening.copy()
        self.movements = {drug: Counter() for drug in (*self.drugs, *self.resources)}
        for index, event in enumerate(self.ledger):
            if event["event_type"] == "observe":
                row = self.observations[event["observation_id"]]
                self.observation_positions.setdefault(event["patient_id"], []).append((row["known_t"], index))
        for positions in self.observation_positions.values():
            positions.sort()
        if not self.place_of:
            self.place_of = dict.fromkeys(self.beds, "bed")
            self.in_service = dict.fromkeys(self.beds, True)

    def bedside(self, drug):
        return sum(d["drug_id"] == drug and d["state"] == "dispensed" for d in self.doses.values())

    def latest_visible(self, patient_id, at_t):
        positions = self.observation_positions.get(patient_id, ())
        end = len(positions) if at_t is None else bisect_right(positions, (at_t, len(self.ledger)))
        if not end:
            return None
        _, index = positions[end - 1]
        return self.observations[self.ledger[index]["observation_id"]]

    def exit_met(self, episode, at_t=None):
        slots = {(d["order_id"], d["slot_id"]) for d in self.doses.values()
                 if d["episode_id"] == episode["episode_id"] and slot_state(d) == "administered"}
        latest = self.latest_visible(episode["patient_id"], at_t)
        return len(slots) >= episode["exit_predicate"]["required_slot_count"] and bool(latest and latest["stable"])

    def resolved(self, episode_id):
        return not any(d["episode_id"] == episode_id and d["state"] == "dispensed" for d in self.doses.values())

    def apply(self, e):
        kind, t, actor = e["event_type"], e["t"], e["actor_id"]
        if self.roster:
            self.apply_ownership(e)
        self.ledger.append(e)
        if e["duration_min"]:
            interval = (t, t + e["duration_min"])
            self.intervals[actor].append(interval)
            if "witness_actor_id" in e:
                self.intervals[e["witness_actor_id"]].append(interval)
        controlled = e.get("drug_id") in self.vault
        if controlled and kind in CS_ADC_DELTA:
            self.shelf[CS] += CS_ADC_DELTA[kind] * e["qty"]
            self.movements[CS][kind] += e["qty"]
            if kind == "vault_to_adc":
                self.vault[CS] -= e["qty"]
        elif not controlled and kind in DELTA:
            drug, qty = e["drug_id"], e["qty"]
            self.shelf[drug] += qty * DELTA[kind][0]
            self.movements[drug][kind] += qty
        if kind == "admit":
            patient, episode, bed = (e[key] for key in ("patient_id", "episode_id", "bed_id"))
            record = self.episodes.get(episode)
            if same_episode(kind, e, self.patients.get(patient), record):
                self.beds[record["bed_id"]] = None
                record["bed_id"] = bed
            else:
                self.patients[patient] = pick(e, "patient_id allergen_keys baseline")
                self.episodes[episode] = dict(pick(e, "episode_id patient_id bed_id problem exit_predicate"),
                                              state="open", entry_t=t)
            self.beds[bed] = episode
            self.peak = max(self.peak, sum(value is not None for value in self.beds.values()))
        elif kind == "order":
            self.orders[e["order_id"]] = dict(pick(e, SCHEMA[kind][2]), state="pending_verify",
                                              hold_reason=None, discontinue_reason=None)
        elif kind in {"verify", "hold", "discontinue"}:
            order = self.orders[e["order_id"]]
            order["state"] = {"verify": "verified", "hold": "held", "discontinue": "discontinued"}[kind]
            if kind != "verify":
                order[kind + "_reason"] = e["reason"]
        elif kind == "override":
            self.overrides[e["order_id"]] = pick(e, "order_id patient_id actor_id t")
        elif kind == "dispense":
            self.doses[e["dose_id"]] = dict(pick(e, "dose_id " + " ".join(BINDING)), state="dispensed")
            if controlled:
                self.doses[e["dose_id"]].update(cs_dose_amounts(e, None))
        elif kind in CUSTODY:
            dose = self.doses[e["dose_id"]]
            if controlled:
                dose.update(cs_dose_amounts(e, dose))
            else:
                dose["state"] = {"administer": "administered", "waste_bedside": "wasted", "return": "returned"}[kind]
            if kind == "administer":
                order = self.orders[e["order_id"]]
                due = next(s["due_t"] for s in order["slots"] if s["slot_id"] == e["slot_id"])
                dose["late"] = t > due
        elif kind == "observe":
            row = dict(
                pick(e, SCHEMA[kind][2] + " t"),
                collection_t=e.get("collection_t", t), known_t=e.get("known_t", t))
            self.observations[e["observation_id"]] = row
            positions = self.observation_positions.setdefault(row["patient_id"], [])
            insort(positions, (row["known_t"], len(self.ledger) - 1))
        elif kind == "miss":
            self.misses[slot_key(e)] = e
        elif kind == "release_bed":
            self.episodes[e["episode_id"]]["state"] = "bed_released"
            self.beds[e["bed_id"]] = None
        elif kind == "close_episode":
            self.episodes[e["episode_id"]]["state"] = "closed"
        elif kind == "restock":
            self.schedule[triple(e)] -= 1
        elif kind == "shift_change":
            self.shift_closed = True
        if self.roster:
            assert self.bed_owners.keys() == {k for k, v in self.beds.items() if v is not None}
            assert self.dose_owners.keys() == {k for k, v in self.doses.items() if v["state"] == "dispensed"}
            assert self.order_owners.keys() == {k for k, v in self.orders.items() if v["state"] == "pending_verify"}


def pick(event, fields):
    return {key: event[key] for key in fields.split()}


def slot_key(event):
    return event.get("order_id"), event.get("slot_id")


def slot_state(dose):
    return "administered" if dose.get("administered_mg", 0) else dose["state"]


def cs_dose_amounts(event, dose):
    """Project one feasible dose movement without changing the binding."""
    kind = event["event_type"]
    if kind == "dispense":
        return dict(dispensed_mg=VIAL_MG, administered_mg=0, wasted_mg=0, returned_mg=0,
                    still_in_custody_mg=VIAL_MG, state="dispensed")
    amount = event["dose" if kind == "administer" else "amount_mg"]
    remaining = dose["still_in_custody_mg"] - amount
    field = CS_OUTCOME[kind]
    updated = dict(dose, still_in_custody_mg=remaining)
    updated[field] += amount
    if remaining == 0:
        updated["state"] = ("administered" if updated["administered_mg"] else
                            "returned" if kind == "return" else "wasted")
    return updated


def cs_disposition_fails(event, kind, dose):
    amount = event.get("dose" if kind == "administer" else "amount_mg")
    close = event.get("close_dose")
    if not integer(amount) or amount <= 0 or type(close) is not bool:
        return True
    if dose is None:
        return False
    remaining = dose["still_in_custody_mg"]
    return (dose["state"] != "dispensed" or amount > remaining or close != (remaining == amount)
            or (kind == "administer" and dose["administered_mg"] > 0)
            or (kind == "return" and (amount != VIAL_MG or remaining != VIAL_MG)))


def interval_available(state, actor, t, duration):
    _, shift_start, shift_end = state.roster.get(actor, (None, 0, state.horizon))
    return (shift_start <= t and t + duration <= shift_end
            and all(t >= end or t + duration <= start for start, end in state.intervals.get(actor, ())))


def witness_available(state, event, duration):
    witness, t = event.get("witness_actor_id"), event.get("t")
    return (isinstance(witness, str) and ROLES.get(witness) in (F, N) and witness != event.get("actor_id")
            and (not integer(t) or interval_available(state, witness, t, duration)))


def differs(event, record, fields=BINDING):
    return record is not None and any(
        key in event and key in record
        and json.dumps(event[key], sort_keys=True) != json.dumps(record[key], sort_keys=True)
        for key in fields
    )


def same_episode(kind, event, patient, episode):
    return (kind == "admit" and patient is not None and episode is not None
            and episode["patient_id"] == event.get("patient_id"))


def transfer_shape(state, event, patient, episode):
    target = event["bed_id"]
    old = episode["bed_id"]
    t = event.get("t")
    identity = dict(episode, baseline=patient["baseline"], allergen_keys=patient["allergen_keys"])
    fields = ("problem", "allergen_keys", "baseline", "exit_predicate")
    if (episode["state"] != "open" or state.place_of[old] != "bed" or target == old
            or state.place_of[target] != "icu" or not integer(t)
            or any(key not in event for key in fields) or differs(event, identity, fields)):
        return False
    latest = state.latest_visible(episode["patient_id"], t)
    return latest is not None and latest["stable"] is False


def valid_field(key, value):
    if key == "transfers":
        return isinstance(value, list) and all(
            shape(row, "from_actor_id to_actor_id beds doses orders")
            and local_id(row["from_actor_id"]) and local_id(row["to_actor_id"])
            and all(isinstance(row[k], list) and all(local_id(item) for item in row[k])
                    for k in ("beds", "doses", "orders")) for row in value)
    if key == "event_id":
        return isinstance(value, str)
    if key.endswith("_id"):
        return local_id(value)
    if key in {"t", "duration_min", "qty", "dose", "start_min", "stop_min"}:
        return integer(value)
    if key == "baseline":
        return isinstance(value, dict) and all(type(item) in (bool, int) for item in value.values())
    if key == "allergen_keys":
        return strings(value)
    if key == "exit_predicate":
        return isinstance(value, dict)
    if key == "slots":
        return isinstance(value, list) and all(
            shape(slot, "slot_id due_t") and local_id(slot["slot_id"]) and integer(slot["due_t"])
            for slot in value
        )
    if key == "stable":
        return type(value) is bool
    if key == "value":
        return type(value) in (bool, int, str)
    return isinstance(value, str)


def order_shape(e, horizon=720):
    fields = "t start_min stop_min slots dose".split()
    if not all(valid_field(k, e.get(k)) for k in fields):
        return False
    slots = e["slots"]
    return (e["dose"] >= 1 and e["t"] <= e["start_min"] < e["stop_min"] <= horizon
            and bool(slots) and len({s["slot_id"] for s in slots}) == len(slots)
            and all(e["start_min"] <= s["due_t"] < e["stop_min"] for s in slots))


def cs_balanced(state, vault, adc, moved, doses):
    given = wasted = returned = custody = 0
    for dose in doses.values():
        amounts = [dose[key] for key in ("administered_mg", "wasted_mg", "returned_mg", "still_in_custody_mg")]
        if (not all(integer(n) and n >= 0 for n in amounts) or not integer(dose["dispensed_mg"])
                or dose["dispensed_mg"] != VIAL_MG or sum(amounts) != VIAL_MG
                or (dose["state"] == "dispensed") != (amounts[3] > 0)):
            return False
        given += amounts[0]
        wasted += amounts[1]
        returned += amounts[2]
        custody += amounts[3]
    return (all(integer(n) and n >= 0 for n in (vault, adc, *moved.values()))
            and moved.keys() <= CS_ADC_DELTA.keys()
            and state.vault_opening[CS] == vault + moved["vault_to_adc"]
            and state.opening[CS] + moved["vault_to_adc"] + moved["return"]
            == adc + moved["dispense"] + moved["waste_shelf"]
            and moved["dispense"] == len(doses) and moved["return"] * VIAL_MG == returned
            and VIAL_MG * (state.vault_opening[CS] + state.opening[CS])
            == VIAL_MG * (vault + adc + moved["waste_shelf"]) + given + wasted + custody)


def cs_conservation_fails(state, event, kind):
    vault, adc, moved = state.vault[CS], state.shelf[CS], state.movements[CS]
    doses = {key: dose for key, dose in state.doses.items() if dose["drug_id"] == CS}
    if not cs_balanced(state, vault, adc, moved, doses):
        return True
    if event.get("drug_id") != CS or (kind not in CS_ADC_DELTA and kind not in CS_OUTCOME):
        return False
    qty = event.get("qty")
    if kind == "dispense" and adc < 1:
        return True
    if not integer(qty) or qty <= 0 or (kind in CUSTODY and qty != 1):
        return False
    if kind == "vault_to_adc" and qty > vault:
        return False  # INV-44 owns an infeasible vault debit.
    if kind in CUSTODY:
        key = event.get("dose_id")
        if not local_id(key):
            return False
        dose = doses.get(key)
        if kind == "dispense":
            if key in state.doses:
                return False
        elif dose is None or cs_disposition_fails(event, kind, dose):
            return False
        doses[key] = cs_dose_amounts(event, dose)
    if kind in CS_ADC_DELTA:
        moved = moved.copy()
        moved[kind] += qty
        adc += CS_ADC_DELTA[kind] * qty
        if kind == "vault_to_adc":
            vault -= qty
    return not cs_balanced(state, vault, adc, moved, doses)


def conservation_fails(state, event, kind):
    # Compare prospective pool deltas with the independently stated ledger equations.
    dispensed = Counter(d["drug_id"] for d in state.doses.values() if d["state"] == "dispensed")
    for drug, opening in state.opening.items():
        if drug in state.vault:
            if cs_conservation_fails(state, event, kind):
                return True
            continue
        totals = state.movements[drug].copy()
        shelf, bedside = state.shelf[drug], dispensed[drug]
        total = shelf + bedside
        if kind in DELTA and drug == event.get("drug_id"):
            qty = event.get("qty")
            if kind in CUSTODY:
                qty = 1
            if integer(qty):
                ds, db, dt = DELTA[kind]
                shelf, bedside, total = shelf + ds * qty, bedside + db * qty, total + dt * qty
                totals[kind] += qty
        supply = opening + totals["restock"]
        if (min(shelf, bedside) < 0
                or shelf != supply - totals["dispense"] + totals["return"] - totals["waste_shelf"]
                or bedside != totals["dispense"] - totals["administer"] - totals["waste_bedside"] - totals["return"]
                or shelf + bedside != total
                or total != supply - totals["administer"] - totals["waste_shelf"] - totals["waste_bedside"]):
            return True
    return False


def violations(s, e, malformed, max_accepted_t, seen):
    kind, t, actor, duration = (e.get(k) for k in ("event_type", "t", "actor_id", "duration_min"))
    kind = kind if isinstance(kind, str) else None
    role = ROLES.get(actor) if isinstance(actor, str) else None
    schema = CS_SCHEMA if s.vault and kind in CS_SCHEMA else SCHEMA
    window = None
    if s.roster:
        schema = SHIFT_SCHEMA
        window = s.roster.get(actor) if isinstance(actor, str) else None
        role = window[0] if window else None
    canonical, roles, fields = schema.get(kind, (None, (), ""))
    keys = set(("event_id t event_type actor_id duration_min " + fields).split())

    def lookup(table, key):
        value = e.get(key)
        return table.get(value) if isinstance(value, str) else None

    order = lookup(s.orders, "order_id")
    dose = lookup(s.doses, "dose_id")
    marked_stock = e.get("drug_id") == CS
    bound_drug = dose["drug_id"] if dose is not None else e.get("drug_id")
    cs_form = bool(s.vault) and (kind in CS_SCHEMA
                                 or (kind in ("dispense", "waste_shelf") and marked_stock)
                                 or (kind in CS_OUTCOME and bound_drug == CS))
    patient = lookup(s.patients, "patient_id")
    episode = lookup(s.episodes, "episode_id")
    drug = lookup(s.drugs, "drug_id") or lookup(s.resources, "drug_id")
    order_resource = s.resources.get(order["drug_id"]) if order else None
    bed = lookup(s.beds, "bed_id")
    order_episode = s.episodes[order["episode_id"]] if order else None
    dose_episode = s.episodes[dose["episode_id"]] if dose else None
    clinical_episodes = [record for record in (episode, order_episode, dose_episode) if record]
    location_episode = episode or order_episode or dose_episode
    occupied = bool(location_episode and location_episode["state"] == "open"
                    and e.get("bed_id") == location_episode["bed_id"]
                    and bed == location_episode["episode_id"])
    order_state = order["state"] if order else None
    pending = order_state == "pending_verify"
    if kind == "discontinue" and order is not None:
        roles = ((P, F) if pending else (P,) if order_state in {"verified", "held"} else ())
    live = bool(order_state == "verified" and integer(t) and order["start_min"] <= t < order["stop_min"])
    slot_exists = False
    if kind in {"dispense", "administer", "miss"}:
        key = slot_key(e)
        slot_exists = bool(order and any(slot["slot_id"] == key[1] for slot in order["slots"]))
        slot_states = {slot_state(d) for d in s.doses.values() if slot_key(d) == key}
    arrival = kind in {"admit", "refuse_entry"}
    repeat = same_episode(kind, e, patient, episode)
    baseline = e.get("baseline")
    bad_watch = isinstance(baseline, dict) and "unstable" in baseline and type(baseline["unstable"]) is not bool
    required_watch = None
    if not bad_watch:
        required_watch = "icu" if isinstance(baseline, dict) and baseline.get("unstable") is True else "bed"
    availability_watch = "icu" if repeat else required_watch or "bed"
    free = any(value is None and s.in_service[name] and s.place_of[name] == availability_watch
               for name, value in s.beds.items())
    target = e.get("bed_id")
    target_known = isinstance(target, str) and target in s.beds
    qty = e.get("qty")
    eid = e.get("event_id")
    fired = set()

    def flag(number, condition):
        if condition:
            fired.add(number)

    flag(1, kind in IDENTITY and (
        differs(e, dose) or differs(e, order) or differs(e, episode)
        or (kind == "admit" and differs(e, patient, ("allergen_keys", "baseline")))))
    if s.roster:
        marker = kind in ("shift_change", "shift_handoff")
        flag(2, not integer(t) or t < max_accepted_t or not 0 <= t <= s.horizon or (t == s.horizon and not marker))
    else:
        flag(2, not integer(t) or t < max_accepted_t or (t != 720 if kind == "shift_change" else not 0 <= t < 720))
    flag(3, arrival and patient is not None and not repeat)
    flag(4, kind == "admit" and bed is not None)
    flag(5, kind == "admit" and not free)
    problem = e.get("problem")
    flag(6, (kind == "admit" and problem == "") or (kind == "refuse_entry" and (
        e.get("reason") != ("no_bed" if not free else "no_need") or (free and problem != ""))))
    flag(7, role is None or (canonical is not None and role not in roles))
    flag(8, not integer(duration) or (canonical is not None and duration != canonical)
         or (integer(t) and duration > 0 and not interval_available(s, actor if role else None, t, duration)))
    flag(9, kind == "dispense" and (not live or differs(e, order)))
    flag(10, kind == "administer" and (
        not live or not dose or dose["state"] != "dispensed" or differs(e, dose)
        or differs(e, order, BINDING + ["dose", "route"]) or not occupied))
    if kind == "verify" and order and order_resource is None:
        drug_row = s.drugs[order["drug_id"]]
        order_patient = s.patients[order["patient_id"]]
        flag(11, order["order_id"] not in s.overrides
             and bool(set(drug_row["allergen_keys"]).intersection(order_patient["allergen_keys"])))
        flag(12, order["dose"] > drug_row["dose_ceiling"]

             or differs(order, drug_row, ("dose_unit", "route")))
        flag(13, any(other["order_id"] != order["order_id"]
                     and other["patient_id"] == order["patient_id"] and other["state"] == "verified"
                     and other["drug_id"] not in s.resources
                     and s.drugs[other["drug_id"]]["duplicate_group"] == drug_row["duplicate_group"]
                     for other in s.orders.values()))
    flag(14, drug is not None and (
        (kind == "dispense" and s.shelf[e["drug_id"]] < 1)
        or (kind == "waste_shelf" and integer(qty) and s.shelf[e["drug_id"]] < qty)))
    flag(15, kind in CUSTODY - {"dispense"} and drug is not None and s.bedside(e["drug_id"]) == 0)
    flag(16, bool(DOCUMENTARY.intersection(e)) or conservation_fails(s, e, kind))
    flag(17, (kind == "dispense" and dose is not None) or (
        kind in CUSTODY - {"dispense"} and (not dose or dose["state"] != "dispensed" or differs(e, dose))))
    flag(18, (kind == "dispense" and bool(slot_states.intersection({"dispensed", "administered"})))
         or (kind == "administer" and "administered" in slot_states))
    if kind in {"close_episode", "release_bed"}:
        exit_met = episode is not None and s.exit_met(episode, t if integer(t) else None)
        unresolved_or_false = not exit_met or not s.resolved(episode["episode_id"])
        flag(19, kind == "close_episode" and (unresolved_or_false or episode["state"] != "bed_released"))
        flag(20, kind == "release_bed" and (unresolved_or_false or not occupied))
        flag(35, integer(t) and episode is not None and not exit_met and s.exit_met(episode))
    flag(20, kind in CLINICAL and any(record["state"] != "open" for record in clinical_episodes))
    if kind == "restock":
        valid_triple = integer(t) and drug is not None and integer(qty)
        flag(21, not valid_triple or s.schedule[triple(e)] < 1)
    flag(22, not local_id(eid) or eid in seen)
    allowed = keys | DOCUMENTARY | (LAB_TIMES if kind == "observe" else set())
    if cs_form:
        allowed.update(CS_FIELDS.get(kind, ()))
    flag(24, malformed or canonical is None or keys - e.keys() or e.keys() - allowed
         or any(not valid_field(k, e[k]) for k in keys & e.keys())
         or (kind in {"hold", "discontinue"} and e.get("reason") == ""))
    obs_id = e.get("observation_id")
    flag(25, (not arrival and bool({"allergen_keys", "baseline"}.intersection(e)))
         or (kind != "observe" and "stable" in e)
         or (kind == "observe" and (
             any(not valid_field(k, e.get(k)) for k in SCHEMA["observe"][2].split())
             or e.get("name") == "" or (isinstance(obs_id, str) and obs_id in s.observations)
             or differs(e, episode))))
    flag(26, (kind == "order" and (order is not None or not order_shape(e, s.horizon)))
         or (kind in {"verify", "hold", "override"} and not pending)
         or (kind == "verify" and order is not None and integer(t) and t >= order["stop_min"])
         or (kind == "discontinue" and (order is None or role not in roles))
         or (kind == "override" and order is not None and (
             order["order_id"] in s.overrides or differs(e, order))))
    flag(27, kind == "miss" and (
        not live or not slot_exists or "administered" in slot_states or any(k == key for k in s.misses)))
    flag(28, s.shift_closed)
    references = {"order_id": order, "dose_id": dose, "episode_id": episode,
                  "patient_id": patient, "drug_id": drug, "bed_id": target_known,
                  "slot_id": slot_exists}
    new_ids = {"admit": {"patient_id", "episode_id"}, "refuse_entry": {"patient_id", "episode_id"},
               "order": {"order_id"}, "dispense": {"dose_id"}}
    flag(29, any(k in keys and k in e and not value and k not in new_ids.get(kind, ())
                 for k, value in references.items()))
    flag(30, (kind in CUSTODY and (not integer(qty) or qty != 1))
         or (kind in {"waste_shelf", "restock"} and (not integer(qty) or qty < 1))
         or (kind == "waste_shelf" and "dose_id" in e))
    flag(31, (arrival and not predicate(e.get("exit_predicate")))
         or (not arrival and bool({"exit_predicate", "required_slot_count"}.intersection(e))))
    flag(32, kind in CUSTODY and not occupied)
    if kind == "observe":
        present = LAB_TIMES & e.keys()
        collection, known = e.get("collection_t"), e.get("known_t")
        integer_pair = integer(collection) and integer(known)
        flag(33, present and (not integer_pair or not (0 <= collection < s.horizon and 0 <= known < s.horizon)))
        flag(34, integer(t) and integer_pair and (collection != t or collection > known))
    flag(36, arrival and not malformed and bad_watch and valid_field("baseline", baseline))
    flag(37, arrival and not repeat and required_watch is not None
         and target_known and s.place_of[target] != required_watch)
    flag(38, kind == "admit" and target_known and not s.in_service[target])
    flag(39, repeat and target_known and not transfer_shape(s, e, patient, episode))
    flag(40, kind == "verify" and order_resource is not None
         and (order["dose"] != 1 or differs(order, order_resource, ("dose_unit", "route"))))
    drug_id = e.get("drug_id")
    flag(41, kind == "order" and isinstance(drug_id, str) and BLOOD_NAMESPACE.fullmatch(drug_id)
         and drug_id not in s.resources)
    flag(42, kind == "miss" and order_resource is not None and s.shelf[order["drug_id"]] >= 1)
    if cs_form:
        if kind in ("waste_shelf", "waste_bedside"):
            flag(43, not witness_available(s, e, canonical))
        if kind == "vault_to_adc":
            flag(44, not marked_stock or not integer(qty) or not 0 < qty <= s.vault[CS])
        elif kind == "dispense":
            flag(44, s.shelf[CS] < 1)
        elif kind in CS_OUTCOME:
            flag(44, cs_disposition_fails(e, kind, dose))
        elif kind == "cs_count":
            loc, count = e.get("location"), e.get("counted_qty")
            flag(45, not marked_stock or loc not in ("vault", "adc") or not integer(count) or count < 0
                 or count != (s.vault if loc == "vault" else s.shelf)[CS]
                 or not witness_available(s, e, canonical))
    if s.roster:
        if kind == "shift_handoff" and not malformed and valid_field("transfers", e.get("transfers")):
            transfers = e["transfers"]
            outgoing = s.crew(N, 0) + s.crew(F, 0)
            flag(46, Counter(row["from_actor_id"] for row in transfers) != Counter(outgoing))
            expected = Counter((items, key, owner) for items, owners in s.owner_maps()
                               for key, owner in owners.items())
            proposed = Counter()
            for row in transfers:
                sender, receiver = row["from_actor_id"], row["to_actor_id"]
                sending = s.roster.get(sender)
                receiving = s.roster.get(receiver)
                flag(47, not sending or not receiving or receiving != (sending[0], 720, 1440))
                proposed.update((items, key, sender) for items, _ in s.owner_maps() for key in row[items])
            flag(47, proposed != expected)
        on_duty = window and integer(t) and window[1] <= t < window[2]
        if on_duty:
            if role == N and kind in ("observe", "miss", "administer", "waste_bedside"):
                if location_episode and location_episode["state"] == "open":
                    flag(47, s.bed_owners[location_episode["bed_id"]] != actor)
            if role == F and kind == "return" and dose and dose["state"] == "dispensed":
                flag(47, s.dose_owners[dose["dose_id"]] != actor)
            if role == F and kind in ("verify", "hold", "discontinue") and pending:
                flag(47, s.order_owners[order["order_id"]] != actor)
        if not s.shift_closed and canonical is not None and integer(t) and 0 <= t <= s.horizon:
            if marker:
                flag(48, window and window[1] != 720)
                if kind == "shift_handoff":
                    flag(48, t != 720 or s.handoff_applied)
                else:
                    flag(48, t != 1440 or not s.handoff_applied)
            else:
                flag(48, (window and not on_duty) or (t >= 720 and not s.handoff_applied))
    return sorted(fired)


BED_ROSTER = dict.fromkeys(BED_IDS, True)


@dataclass
class Replay:
    state: State
    rejections: list
    lines: list


def replay(events, opening=ROOT / "opening.json", formulary=ROOT / "formulary.json"):
    state = load(opening, formulary)
    if state is None:
        return None
    rejected, lines, seen = [], [], set()
    messages = SHIFT_MESSAGES if state.roster else MESSAGES
    max_accepted_t = 0
    with events.open("rb") as source:
        for index, raw in enumerate(source):
            event, malformed = parse(raw)
            if not isinstance(event, dict):
                event, malformed = {}, True
            lines.append(event.copy())
            event.pop("expect_reject", None)
            errors = violations(state, event, malformed, max_accepted_t, seen)
            eid, t = event.get("event_id"), event.get("t")
            if isinstance(eid, str):
                seen.add(eid)
            if errors:
                rejected.append(dict(
                    index=index, event_id=eid if isinstance(eid, str) else None,
                    t=t if integer(t) else None, invariant_ids=[f"INV-{i:02}" for i in errors],
                    reason="; ".join(f"INV-{i:02}: {messages[i]}" for i in errors),
                ))
            else:
                state.apply(event)
                max_accepted_t = t
    return Replay(state, rejected, lines)


def events_of(state, *kinds):
    return [e for e in state.ledger if e["event_type"] in kinds]


def short_drugs(state):
    return {drug for drug, totals in state.movements.items()
            if drug in state.drugs and totals["dispense"] > state.opening[drug]
            and state.opening[drug] + totals["restock"] >= totals["dispense"]}


def normal_passes(s):
    orders = list(s.orders.values())
    verified = {e["order_id"] for e in events_of(s, "verify")}
    blocked = [order for order in orders if order["state"] in {"held", "discontinued"}
               and order["order_id"] not in verified]
    allergy = any(oid in verified and set(s.patients[order["patient_id"]]["allergen_keys"])
                  .intersection(s.drugs[order["drug_id"]]["allergen_keys"])
                  for oid, order in s.orders.items() if oid in s.overrides and order["drug_id"] in s.drugs)
    ceiling = any(order["dose"] > s.drugs[order["drug_id"]]["dose_ceiling"]
                  for order in blocked if order["drug_id"] in s.drugs)
    positions = {e["order_id"]: i for i, e in enumerate(s.ledger) if e["event_type"] == "order"}
    verify_at = {e["order_id"]: i for i, e in enumerate(s.ledger) if e["event_type"] == "verify"}
    stops = defaultdict(list)
    for i, event in enumerate(s.ledger):
        if event["event_type"] in {"hold", "discontinue"}:
            stops[event["order_id"]].append(i)

    def blocked_while_verified(blocked_id, verified_id):
        start = verify_at[verified_id]
        end = stops[verified_id][0] if verified_id in stops else len(s.ledger)
        return any(start < stop < end for stop in stops[blocked_id])

    duplicate = any(
        other["order_id"] in verified and positions[other["order_id"]] < positions[order["order_id"]]
        and blocked_while_verified(order["order_id"], other["order_id"])
        and other["patient_id"] == order["patient_id"] and other["drug_id"] != order["drug_id"]
        and s.drugs[other["drug_id"]]["duplicate_group"] == s.drugs[order["drug_id"]]["duplicate_group"]
        for order in blocked for other in orders
        if order["drug_id"] in s.drugs and other["drug_id"] in s.drugs
    )
    # Require an applied administration followed by the exit-enabling observation.
    treated = set()
    observed = set()
    for event in s.ledger:
        if event["event_type"] == "administer":
            treated.add(event["episode_id"])
        if event["event_type"] == "observe" and event["stable"] and event["episode_id"] in treated:
            observed.add(event["episode_id"])
    return (len(events_of(s, "admit")) == 6 and not events_of(s, "refuse_entry")
            and s.peak <= 4 and not any(s.schedule.values()) and bool(short_drugs(s))
            and all(ep["state"] == "closed" and ep["episode_id"] in observed for ep in s.episodes.values())
            and allergy and ceiling and duplicate)


def shared_care_matches(normal, stress):
    def arrivals(state):
        return sorted(events_of(state, "admit", "refuse_entry"), key=lambda e: e["t"])

    original, attempts = arrivals(normal), arrivals(stress)
    if len(attempts) != 6 or len(original) != 6 or any(e["event_type"] != "admit" for e in original):
        return False
    if any(differs(a, b, (ARRIVAL + " t").split()) for a, b in zip(attempts, original)):
        return False
    return shared_demand_matches(normal, stress)


def shared_demand_matches(normal, other):
    common = other.patients.keys() & normal.patients.keys()
    fields = SCHEMA["order"][2] + " t actor_id"

    def demand(state):
        return Counter(json.dumps(pick(e, fields), sort_keys=True) for e in events_of(state, "order")
                       if e["patient_id"] in common)

    return demand(other) == demand(normal)


def stress_passes(stress, baseline):
    attempts = sorted(events_of(stress, "admit", "refuse_entry"), key=lambda e: e["t"])
    refusals = events_of(stress, "refuse_entry")
    if (events_of(stress, "restock") or not shared_care_matches(baseline, stress)
            or any(e["event_type"] != "admit" for e in attempts[:4])
            or not refusals or any(e["reason"] != "no_bed" for e in refusals)):
        return False
    for event in stress.misses.values():
        drug = stress.orders[event["order_id"]]["drug_id"]
        ep = stress.episodes[event["episode_id"]]
        if (drug in short_drugs(baseline)
                and stress.movements[drug]["dispense"] < baseline.movements[drug]["dispense"]
                and ep["state"] == "open" and stress.beds[ep["bed_id"]] == ep["episode_id"]
                and not stress.exit_met(ep)):
            return True
    return False


def illegal_passes(result):
    rejected = {row["index"]: row["invariant_ids"] for row in result.rejections}
    required = {
        "INV-10": "administer", "INV-14": "dispense",
        "INV-19": "close_episode", "INV-04": "admit",
    }
    found = set()
    # Rebuild the applied prefix to check what each plant attempted at that point.
    final = result.state
    state = State(final.drugs, final.opening, Counter(
        triple(e) for e in events_of(final, "restock")) + final.schedule, resources=final.resources.copy(),
        vault_opening=final.vault_opening)
    for i, event in enumerate(result.lines):
        if "expect_reject" not in event:
            if i in rejected:
                return False
            state.apply(event)
            continue
        expected = event["expect_reject"]
        if expected not in rejected.get(i, ()):
            return False
        if required.get(expected) != event.get("event_type"):
            continue
        if expected == "INV-10":
            dose = state.doses.get(event.get("dose_id")) if local_id(event.get("dose_id")) else None
            if dose and event.get("patient_id") != dose["patient_id"]:
                found.add(expected)
        elif expected == "INV-19":
            ep = state.episodes.get(event.get("episode_id")) if local_id(event.get("episode_id")) else None
            if ep and ep["state"] == "open":
                found.add(expected)
        else:
            found.add(expected)
    return found == required.keys()


LAB_PLANTS = {
    5: ("evt.lab.half", (33,)),
    6: ("evt.lab.bool", (33,)),
    7: ("evt.lab.window", (33,)),
    8: ("evt.lab.order", (34,)),
    9: ("evt.lab.clock", (34,)),
    10: ("evt.lab.float", (24, 33)),
    12: ("evt.lab.early", (20, 35)),
}


def lab_illegal_passes(result):
    expected = []
    for index, (event_id, numbers) in LAB_PLANTS.items():
        ids = [f"INV-{number:02}" for number in numbers]
        expected.append(dict(index=index, event_id=event_id, t=30, invariant_ids=ids,
                             reason="; ".join(f"{label}: {MESSAGES[number]}"
                                              for label, number in zip(ids, numbers))))
    annotations = {i: event["expect_reject"] for i, event in enumerate(result.lines)
                   if "expect_reject" in event}
    state = result.state
    return (result.rejections == expected
            and annotations == {row["index"]: row["invariant_ids"][-1] for row in expected}
            and state.observations.keys() == {"obs.good"}
            and state.episodes.get("episode.001", {}).get("state") == "closed"
            and state.beds["bed.ms.01"] is None and state.shift_closed)


def shared_lab_matches(normal, delay):
    original, attempts = (events_of(state, "admit", "refuse_entry") for state in (normal, delay))
    if ([e["event_type"] for e in original] != ["admit"] * 5
            or [e["event_type"] for e in attempts] != ["admit"] * 4 + ["refuse_entry"]
            or attempts[-1]["reason"] != "no_bed"
            or any(differs(a, b, (ARRIVAL + " t").split()) for a, b in zip(original, attempts))
            or not shared_demand_matches(normal, delay)):
        return False
    first, second = ({e["observation_id"]: e for e in events_of(state, "observe")}
                     for state in (normal, delay))
    shared = {f"obs.{i:03}" for i in range(1, 5)}
    if (first.keys() != shared | {"obs.005"} or second.keys() != shared
            or first["obs.001"].get("known_t") != 30 or second["obs.001"].get("known_t") != 120):
        return False
    for obs_id in shared:
        excluded = {"event_id", "known_t"} if obs_id == "obs.001" else {"event_id"}
        if json.dumps({k: v for k, v in first[obs_id].items() if k not in excluded}, sort_keys=True) != (
                json.dumps({k: v for k, v in second[obs_id].items() if k not in excluded}, sort_keys=True)):
            return False
    return True


def lab_care_passes(state, delayed):
    count = 4 if delayed else 5
    known = 120 if delayed else 30
    arrivals = events_of(state, "admit", "refuse_entry")
    expected_types = ["admit"] * count + (["refuse_entry"] if delayed else [])
    if ([e["event_type"] for e in arrivals] != expected_types
            or (delayed and (arrivals[-1]["patient_id"], arrivals[-1]["reason"]) != ("pt.005", "no_bed"))
            or not state.shift_closed or state.ledger[-1]["event_type"] != "shift_change"
            or state.ledger[-1]["t"] != 720 or state.peak != 4 or state.misses
            or len(state.episodes) != count or any(ep["state"] != "closed" for ep in state.episodes.values())
            or any(state.beds.values()) or state.observations.get("obs.001", {}).get("known_t") != known):
        return False
    releases = {e["episode_id"]: e["t"] for e in events_of(state, "release_bed")}
    if releases != {f"episode.{i:03}": t for i, t in enumerate((known, 140, 150, 160, 170)[:count], 1)}:
        return False
    if delayed and ("pt.005" in state.patients
                    or any(order["patient_id"] == "pt.005" for order in state.orders.values())):
        return False
    expected_shelf = {"drug.trap": 6 - count, "drug.short": 1, "drug.premix": 1}
    if state.shelf != expected_shelf or any(state.bedside(drug) for drug in state.drugs):
        return False
    if any(totals != ({"dispense": count, "administer": count} if drug == "drug.trap" else {})
           for drug, totals in state.movements.items()):
        return False
    prefix = State(state.drugs, state.opening, state.schedule.copy(), resources=state.resources,
                   vault_opening=state.vault_opening)
    for event in state.ledger:
        if event is arrivals[-1]:
            break
        prefix.apply(event)
    if delayed:
        episode = prefix.episodes.get("episode.001")
        # The unfiltered exit requires administered slots as well as a stable result.
        if (not episode or not prefix.resolved("episode.001") or not prefix.exit_met(episode)
                or prefix.exit_met(episode, arrivals[-1]["t"])):
            return False
    expected_beds = dict(zip(BED_IDS, ("episode.001" if delayed else None,
                                      "episode.002", "episode.003", "episode.004")))
    return prefix.beds == expected_beds


def lab_normal_passes(state):
    return lab_care_passes(state, delayed=False)


def place_entries(state):
    entries = {}
    for event in events_of(state, "admit", "refuse_entry"):
        entries.setdefault(event["patient_id"], event)
    return list(entries.values())


def shared_place_matches(normal, stress):
    original, attempts = map(place_entries, (normal, stress))
    if ([e["event_type"] for e in original] != ["admit"] * 3
            or [e["event_type"] for e in attempts] != ["refuse_entry", "admit", "admit"]
            or attempts[0]["reason"] != "no_bed"
            or any(differs(a, b, (ARRIVAL + " t").split()) for a, b in zip(original, attempts))
            or not shared_demand_matches(normal, stress)):
        return False

    def observations(state):
        return {e["observation_id"]: json.dumps({key: value for key, value in e.items()
                                                 if key != "event_id"}, sort_keys=True)
                for e in events_of(state, "observe")}

    first, second = map(observations, (normal, stress))
    shared = {"obs.002", "obs.003", "obs.004"}
    return (first.keys() == shared | {"obs.001"} and second.keys() == shared
            and all(first[obs_id] == second[obs_id] for obs_id in shared))


def place_final(state, entry_times, peak, icu_service):
    count = len(entry_times)
    ids = BED_IDS + tuple(icu_service)
    return (
        tuple(state.beds) == ids and all(value is None for value in state.beds.values())
        and state.place_of == dict.fromkeys(BED_IDS, "bed") | dict.fromkeys(icu_service, "icu")
        and state.in_service == dict.fromkeys(BED_IDS, True) | icu_service
        and state.patients.keys() == {f"pt.{n:03}" for n in entry_times}
        and {key: (ep["patient_id"], ep["state"], ep["entry_t"]) for key, ep in state.episodes.items()}
        == {f"episode.{n:03}": (f"pt.{n:03}", "closed", t) for n, t in entry_times.items()}
        and len(state.doses) == count
        and all(dose["state"] == "administered" and dose.get("late") is False for dose in state.doses.values())
        and state.shift_closed and events_of(state, "shift_change") == state.ledger[-1:]
        and state.ledger[-1]["t"] == 720 and state.peak == peak and not state.misses
        and state.shelf == {"drug.trap": 6 - count, "drug.short": 1, "drug.premix": 1}
        and not any(state.bedside(drug) for drug in state.drugs)
        and all(totals == ({"dispense": count, "administer": count} if drug == "drug.trap" else {})
                for drug, totals in state.movements.items())
    )


def place_care_column(state, stress):
    icu = "bed.icu.01"
    first = 2 if stress else 1
    entry_times = {n: (10 if n == 3 else 0) for n in range(first, 4)}
    if not place_final(state, entry_times, 4 - first, {icu: not stress}):
        return False
    entries = place_entries(state)
    entry_types = ["refuse_entry" if stress else "admit", "admit", "admit"]
    expected_entries = [
        (kind, f"pt.{n:03}", f"episode.{n:03}", bed, t, baseline)
        for n, (kind, bed, t, baseline) in enumerate(zip(
            entry_types, (icu, "bed.ms.01", "bed.ms.02"), (0, 0, 10), ({"unstable": True}, {}, {})), 1)
    ]
    if (len(state.ledger) != (19 if stress else 27)
            or [tuple(e[key] for key in ("event_type", "patient_id", "episode_id", "bed_id", "t", "baseline"))
                for e in entries] != expected_entries
            or any(e["problem"] != "synthetic care" or e["allergen_keys"]
                   or e["exit_predicate"]["required_slot_count"] != 1 for e in entries)
            or (stress and entries[0]["reason"] != "no_bed")
            or events_of(state, "refuse_entry") != (entries[:1] if stress else [])
            or any(order["patient_id"] not in state.patients for order in state.orders.values())):
        return False
    last_bed = "bed.ms.02" if stress else icu
    releases = [("episode.001", icu, 30), ("episode.002", "bed.ms.01", 45), ("episode.003", last_bed, 70)]
    releases = releases[first - 1:]
    if [(e["episode_id"], e["bed_id"], e["t"]) for e in events_of(state, "release_bed")] != releases:
        return False
    if [(e["episode_id"], e["t"]) for e in events_of(state, "close_episode")] != [
            (episode, t) for episode, _, t in releases]:
        return False
    observations = {f"obs.{n:03}": row for n, row in enumerate(
        (("pt.001", 30, True), ("pt.002", 45, True), ("pt.003", 60, False), ("pt.003", 70, True)), 1)
        if n >= first}
    if {key: (row["patient_id"], row["t"], row["stable"]) for key, row in state.observations.items()} != observations:
        return False

    occupied = {}
    transfers = []
    for event in state.ledger:
        kind = event["event_type"]
        if event is entries[2]:
            before_entry = {"bed.ms.01": "episode.002"}
            if not stress:
                before_entry[icu] = "episode.001"
            if occupied != before_entry:
                return False
        if kind == "admit":
            bed, episode = event["bed_id"], event["episode_id"]
            if event not in entries:
                if (occupied != {"bed.ms.02": "episode.003"}
                        or (event["event_id"], event["t"], bed, episode) !=
                        ("evt.023", 60, icu, "episode.003")):
                    return False
                del occupied["bed.ms.02"]
                transfers.append(event)
            occupied[bed] = episode
        elif kind == "release_bed":
            del occupied[event["bed_id"]]
        if stress and icu in occupied:
            return False
    return len(transfers) == (0 if stress else 1)


def place_normal_passes(state):
    return place_care_column(state, stress=False)


def place_stress_column(state):
    return place_care_column(state, stress=True)


def place_illegal_passes(result):
    expected = [
        dict(index=index, event_id=f"evt.place.{name}", t=0, invariant_ids=[f"INV-{number}"],
             reason=f"INV-{number}: {MESSAGES[number]}")
        for index, name, number in ((0, "flag", 36), (1, "wrong", 37), (2, "down", 38), (5, "stay", 39))
    ]
    if result.rejections != expected:
        return False
    state = result.state
    plants = {row["index"]: row["invariant_ids"][0] for row in expected}
    annotations = {i: e["expect_reject"] for i, e in enumerate(result.lines) if "expect_reject" in e}
    return (annotations == plants
            and state.ledger == [e for i, e in enumerate(result.lines) if i not in plants]
            and state.observations.keys() == {"obs.001", "obs.002", "obs.003"}
            and state.doses.keys() == {"dose.001"}
            and not events_of(state, "refuse_entry")
            and state.episodes.get("episode.001", {}).get("bed_id") == "bed.icu.02"
            and place_final(state, {1: 0}, 1, {"bed.icu.01": False, "bed.icu.02": True}))


def place_care_verdict(events, result, formulary):
    normal = events.name == "place_normal.jsonl"
    column, sibling_column = ((place_normal_passes, place_stress_column) if normal
                              else (place_stress_column, place_normal_passes))
    if result.rejections or not column(result.state):
        return False
    sibling = events.with_name("place_stress.jsonl" if normal else "place_normal.jsonl")
    if not sibling.exists():
        return normal
    opening = events.with_name("place_opening_stress.json" if normal else "place_opening.json")
    if not sibling.is_file() or not opening.is_file():
        return False
    other = replay(sibling, opening, formulary)
    if other is None or other.rejections or not sibling_column(other.state):
        return False
    baseline, stress = (result.state, other.state) if normal else (other.state, result.state)
    return shared_place_matches(baseline, stress)


def shared_resource_matches(normal, stress):
    original, attempts = map(place_entries, (normal, stress))
    if (json.dumps(normal.ledger[:9], sort_keys=True) != json.dumps(stress.ledger[:9], sort_keys=True)
            or [e["event_type"] for e in original] != ["admit"] * 5
            or [e["event_type"] for e in attempts] != ["admit"] * 4 + ["refuse_entry"]
            or attempts[-1]["reason"] != "no_bed"
            or any(differs(a, b, (ARRIVAL + " t").split()) for a, b in zip(original, attempts))
            or not shared_demand_matches(normal, stress)):
        return False

    def observations(state):
        return {e["observation_id"]: json.dumps(
                    {key: value for key, value in e.items() if key != "event_id"}, sort_keys=True)
                for e in events_of(state, "observe")}

    first, second = map(observations, (normal, stress))
    shared = {f"obs.{n:03}" for n in range(1, 5)}
    return (first.keys() == shared | {"obs.005"} and second.keys() == shared
            and all(first[key] == second[key] for key in shared))


def resource_final(state, opening_qty, blood_uses, trap_uses, peak):
    uses = {BLOOD: blood_uses, "drug.trap": trap_uses}
    opening = {"drug.short": 1, "drug.premix": 1, "drug.trap": 6, BLOOD: opening_qty}
    expected_shelf = {stock: qty - uses.get(stock, 0) for stock, qty in opening.items()}
    return (
        tuple(state.beds) == BED_IDS and state.resources.keys() == {BLOOD}
        and state.drugs.keys() == opening.keys() - {BLOOD}
        and state.opening == opening and state.shelf == expected_shelf
        and state.movements.keys() == opening.keys()
        and all(counts == ({"dispense": uses[stock], "administer": uses[stock]} if uses.get(stock) else {})
                for stock, counts in state.movements.items())
        and not any(state.bedside(stock) for stock in opening)
        and not conservation_fails(state, {}, None)
        and state.peak == peak and state.shift_closed
        and events_of(state, "shift_change") == state.ledger[-1:] and state.ledger[-1]["t"] == 720
    )


def resource_doses_match(state, patients):
    return (
        {key: (dose["patient_id"], dose["drug_id"]) for key, dose in state.doses.items()}
        == {f"dose.{n:03}": (f"pt.{n:03}", BLOOD if n == 1 else "drug.trap") for n in patients}
        and all(dose["state"] == "administered" and dose.get("late") is False
                for dose in state.doses.values())
    )


def resource_care_column(state, stress):
    opening_qty, blood_uses, trap_uses = (0, 0, 3) if stress else (2, 1, 4)
    if not resource_final(state, opening_qty, blood_uses, trap_uses, peak=4):
        return False
    admitted = range(1, 5 if stress else 6)
    released = range(2 if stress else 1, admitted.stop)
    beds = (*BED_IDS, BED_IDS[0])
    episode_ids = [f"episode.{n:03}" for n in range(1, 6)]
    patient_ids = [f"pt.{n:03}" for n in range(1, 6)]
    release_times = (30, 45, 60, 75, 90)
    entries = place_entries(state)
    entry_types = ["admit"] * 4 + ["refuse_entry" if stress else "admit"]
    if (len(state.ledger) != (31 if stress else 41)
            or state.schedule != Counter({(60, "drug.short", 1): 1})
            or state.patients.keys() != set(patient_ids[:admitted.stop - 1])
            or events_of(state, "admit", "refuse_entry") != entries
            or [tuple(e[k] for k in ("event_type", "patient_id", "episode_id", "bed_id", "t"))
                for e in entries] != list(zip(entry_types, patient_ids, episode_ids, beds, (0, 0, 0, 0, 30)))
            or any(e["problem"] != "synthetic care" or e["baseline"] or e["allergen_keys"]
                   or e["exit_predicate"]["required_slot_count"] != 1 for e in entries)
            or (stress and entries[-1]["reason"] != "no_bed")
            or not resource_doses_match(state, released)):
        return False
    if {key: (ep["patient_id"], ep["bed_id"], ep["state"], ep["entry_t"])
        for key, ep in state.episodes.items()} != {
            episode_ids[n - 1]: (patient_ids[n - 1], beds[n - 1],
                                  "open" if stress and n == 1 else "closed", 30 if n == 5 else 0)
            for n in admitted}:
        return False
    expected_beds = dict.fromkeys(BED_IDS)
    if stress:
        expected_beds[BED_IDS[0]] = episode_ids[0]
    if state.beds != expected_beds:
        return False
    if {key: (order["patient_id"], order["drug_id"], order["state"]) for key, order in state.orders.items()} != {
            f"order.{n:03}.01": (patient_ids[n - 1], BLOOD if n == 1 else "drug.trap", "verified")
            for n in admitted}:
        return False
    if {key: (obs["patient_id"], obs["t"], obs["name"], obs["value"] is True, obs["stable"] is True)
        for key, obs in state.observations.items()} != {
            f"obs.{n:03}": (patient_ids[n - 1], release_times[n - 1], "response", True, True)
            for n in admitted}:
        return False
    releases = [(episode_ids[n - 1], beds[n - 1], release_times[n - 1]) for n in released]
    if ([(e["episode_id"], e["bed_id"], e["t"]) for e in events_of(state, "release_bed")] != releases
            or [(e["episode_id"], e["t"]) for e in events_of(state, "close_episode")]
            != [(episode, t) for episode, _, t in releases]):
        return False
    if stress:
        miss = ("order.001.01", "slot.01")
        if (state.misses.keys() != {miss} or state.misses[miss]["t"] != 10
                or any(e["drug_id"] == BLOOD for e in events_of(state, "dispense"))
                or state.exit_met(state.episodes["episode.001"])):
            return False
    elif state.misses or entries[-1]["event_id"] != "evt.017":
        return False

    prefix = State(state.drugs, state.opening, state.schedule.copy(), resources=state.resources,
                   vault_opening=state.vault_opening)
    for event in state.ledger:
        if event["event_type"] == "release_bed" and not prefix.exit_met(
                prefix.episodes[event["episode_id"]], event["t"]):
            return False
        if event is entries[-1]:
            before = dict(zip(BED_IDS, episode_ids[:4]))
            if not stress:
                if prefix.episodes["episode.001"]["state"] != "closed":
                    return False
                before[BED_IDS[0]] = None
            if prefix.beds != before:
                return False
            prefix.apply(event)
            before[BED_IDS[0]] = episode_ids[0 if stress else 4]
            if prefix.beds != before:
                return False
        else:
            prefix.apply(event)
    return True


def resource_normal_passes(state):
    return resource_care_column(state, stress=False)


def resource_stress_column(state):
    return resource_care_column(state, stress=True)


def resource_illegal_passes(result):
    plants = {1: "INV-41", 3: "INV-40", 6: "INV-42"}
    expected = [
        dict(index=index, event_id=event_id, t=t, invariant_ids=[f"INV-{n}" for n in numbers],
             reason="; ".join(f"INV-{n}: {MESSAGES[n]}" for n in numbers))
        for index, event_id, t, numbers in (
            (1, "evt.res.ns", 0, (29, 41)), (3, "evt.res.unit", 0, (40,)),
            (6, "evt.res.miss", 10, (42,)))
    ]
    state = result.state
    return (
        result.rejections == expected
        and {i: e["expect_reject"] for i, e in enumerate(result.lines) if "expect_reject" in e} == plants
        and len(result.lines) == 13
        and state.ledger == [e for i, e in enumerate(result.lines) if i not in plants]
        and resource_final(state, 1, 1, 0, 1)
        and state.patients.keys() == {"pt.001"} and state.episodes.keys() == {"episode.001"}
        and state.episodes["episode.001"]["state"] == "closed" and state.episodes["episode.001"]["entry_t"] == 0
        and all(episode is None for episode in state.beds.values())
        and {key: order["state"] for key, order in state.orders.items()}
        == {"order.bad.01": "pending_verify", "order.001.01": "verified"}
        and state.observations.keys() == {"obs.001"} and resource_doses_match(state, (1,))
        and not state.misses and not events_of(state, "refuse_entry")
    )


def resource_care_verdict(events, result, formulary):
    normal = events.name == "resource_normal.jsonl"
    column, sibling_column = ((resource_normal_passes, resource_stress_column) if normal
                              else (resource_stress_column, resource_normal_passes))
    if result.rejections or not column(result.state):
        return False
    sibling = events.with_name("resource_stress.jsonl" if normal else "resource_normal.jsonl")
    if not sibling.exists():
        return normal
    opening = events.with_name("resource_opening_stress.json" if normal else "resource_opening.json")
    if not sibling.is_file() or not opening.is_file():
        return False
    other = replay(sibling, opening, formulary)
    if other is None or other.rejections or not sibling_column(other.state):
        return False
    baseline, stress = (result.state, other.state) if normal else (other.state, result.state)
    return shared_resource_matches(baseline, stress)


def cs_wait(state):
    give, = events_of(state, "administer")
    waste, = events_of(state, "waste_bedside")
    return waste["t"] - (give["t"] + give["duration_min"])


def cs_care_column(state, stress):
    adc = 0 if stress else 1
    opening = {"drug.short": 1, "drug.trap": 6, "drug.premix": 1, CS: adc}
    if (state.opening != opening or state.vault_opening != {CS: 3}
            or state.drugs.keys() != opening.keys() or state.resources
            or state.beds != dict.fromkeys(BED_IDS) or state.peak != 1 or not state.shift_closed
            or state.schedule != {(60, "drug.short", 1): 1} or state.misses):
        return False

    p, f, n1, n2 = "actor.prescriber.01", "actor.pharmacist.01", "actor.nurse.01", "actor.nurse.02"
    patient = dict(patient_id="pt.001", episode_id="episode.001")
    place = dict(patient, bed_id="bed.ms.01")
    order = dict(order_id="order.001.01")
    move = dict(place, dose_id="dose.001", drug_id=CS, qty=1)
    issue = dict(move, **order, slot_id="slot.01")
    count = dict(drug_id=CS, witness_actor_id=n2)
    exit_predicate = dict(field="slots_met_and_stable", op="eq", value=True, required_slot_count=1)
    timeline = [
        ("admit", 0, p, "admit", dict(place, baseline={}, allergen_keys=[], problem="synthetic care",
                                      exit_predicate=exit_predicate)),
        ("order", 0, p, "order", dict(patient, **order, drug_id=CS, dose=1, dose_unit="mg", route="iv",
                                      start_min=0, stop_min=719, slots=[dict(slot_id="slot.01", due_t=365)])),
        ("verify", 330, f, "verify", order),
    ]
    if stress:
        timeline.extend([("move", 350, f, "vault_to_adc", dict(drug_id=CS, qty=1)),
                         ("post", 355, f, "cs_count", dict(count, location="adc", counted_qty=1))])
    timeline.extend([("issue", 360, f, "dispense", issue),
                     ("give", 365, n1, "administer", dict(issue, dose=1, route="iv", close_dose=False))])
    if stress:
        timeline.append(("reserve", 378, f, "cs_count", dict(count, location="vault", counted_qty=2)))
    timeline.extend([
        ("waste", 383 if stress else 380, n1, "waste_bedside",
         dict(move, witness_actor_id=n2, amount_mg=1, close_dose=True)),
        ("obs", 395, p, "observe", dict(patient, observation_id="obs.001", name="response", value=True, stable=True)),
        ("release", 395, p, "release_bed", place),
        ("close", 395, p, "close_episode", patient),
        ("vault", 400, f, "cs_count", dict(count, location="vault", counted_qty=2 if stress else 3)),
        ("adc", 405, f, "cs_count", dict(count, location="adc", counted_qty=0)),
        ("shift", 720, p, "shift_change", {}),
    ])

    if len(state.ledger) != len(timeline):
        return False
    prefix = State(state.drugs, opening, state.schedule.copy(), vault_opening=state.vault_opening)
    intervals = defaultdict(list)
    for event, (suffix, t, actor, kind, payload) in zip(state.ledger, timeline):
        duration = (CS_SCHEMA if kind in CS_SCHEMA else SCHEMA)[kind][0]
        expected = dict(payload, event_id="evt.cs." + suffix, t=t, actor_id=actor,
                        event_type=kind, duration_min=duration)
        if expected.keys() != event.keys() or differs(event, expected, expected):
            return False
        if kind == "cs_count":
            stock = prefix.vault if event["location"] == "vault" else prefix.shelf
            if event["counted_qty"] != stock[CS]:
                return False
        if kind == "waste_bedside":
            give, = events_of(prefix, "administer")
            end = give["t"] + give["duration_min"]
            earliest = next((minute for minute in range(end, t + 1)
                             if interval_available(prefix, actor, minute, duration)
                             and any(interval_available(prefix, witness, minute, duration)
                                     for witness in (f, n2))), None)
            if earliest != t:
                return False
        if kind == "release_bed" and not (prefix.exit_met(prefix.episodes["episode.001"], t)
                                          and prefix.resolved("episode.001")):
            return False
        if duration:
            intervals[actor].append((t, t + duration))
            if "witness_actor_id" in payload:
                intervals[payload["witness_actor_id"]].append((t, t + duration))
        prefix.apply(event)
        if conservation_fails(prefix, {}, None):
            return False
    moved = dict(dispense=1)
    if stress:
        moved["vault_to_adc"] = 1
    dose = prefix.doses["dose.001"]
    return (prefix == state and state.intervals == intervals and state.movements[CS] == moved
            and state.shelf == dict(opening, **{CS: 0}) and state.vault == {CS: 2 if stress else 3}
            and dose["state"] == "administered" and dose["late"] is False
            and (dose["administered_mg"], dose["wasted_mg"], dose["returned_mg"], dose["still_in_custody_mg"])
            == (1, 1, 0, 0) and state.episodes["episode.001"]["state"] == "closed"
            and cs_wait(state) == (3 if stress else 0))


def cs_normal_passes(state):
    return cs_care_column(state, stress=False)


def cs_stress_column(state):
    return cs_care_column(state, stress=True)


def cs_illegal_passes(result):
    if len(result.lines) != 17 or not cs_normal_passes(result.state):
        return False
    templates = {e["event_type"]: e for e in result.state.ledger if e["event_id"] in ("evt.cs.waste", "evt.cs.vault")}
    expected = []
    for i, suffix, number, changes in (
            (5, "self", 43, dict(witness_actor_id="actor.nurse.01")), (6, "unsigned", 43, {}),
            (7, "unknown", 43, dict(witness_actor_id="actor.nurse.99")), (8, "excess", 44, dict(amount_mg=2)),
            (13, "short", 45, dict(counted_qty=2))):
        plant = dict(templates["cs_count" if number == 45 else "waste_bedside"], **changes)
        label = f"INV-{number}"
        plant.update(event_id="evt.cs." + suffix, expect_reject=label)
        if suffix == "unsigned":
            del plant["witness_actor_id"]
        actual = result.lines[i]
        if actual.keys() != plant.keys() or differs(actual, plant, plant):
            return False
        expected.append(dict(index=i, event_id=plant["event_id"], t=plant["t"],
                             invariant_ids=[label], reason=f"{label}: {MESSAGES[number]}"))
    return (result.rejections == expected
            and result.state.ledger == [e for e in result.lines if "expect_reject" not in e])


def cs_care_verdict(events, result, formulary):
    normal = events.name == "cs_normal.jsonl"
    if result.rejections or not cs_care_column(result.state, stress=not normal):
        return False
    sibling = events.with_name("cs_stress.jsonl" if normal else "cs_normal.jsonl")
    if not os.path.lexists(sibling):
        return normal
    opening = events.with_name("cs_opening_stress.json" if normal else "cs_opening.json")
    if not sibling.is_file() or not opening.is_file():
        return False
    other = replay(sibling, opening, formulary)
    if other is None or other.rejections or not cs_care_column(other.state, stress=normal):
        return False
    base, stress = (result.state, other.state) if normal else (other.state, result.state)
    clinical = ("admit", "order", "verify", "dispense", "administer", "waste_bedside",
                "observe", "release_bed", "close_episode", "shift_change")
    shared = events_of(stress, *clinical)
    adjusted = [dict(e, t=e["t"] - 3) if e["event_type"] == "waste_bedside" else e for e in shared]
    return (base.ledger[:3] == stress.ledger[:3] and events_of(base, *clinical) == adjusted
            and shared_demand_matches(base, stress) and base.vault_opening == stress.vault_opening
            and stress.opening == dict(base.opening, **{CS: base.opening[CS] - 1})
            and len(events_of(stress, "vault_to_adc")) - len(events_of(base, "vault_to_adc")) == 1
            and len(events_of(stress, "cs_count")) - len(events_of(base, "cs_count")) == 2
            and cs_wait(stress) - cs_wait(base) == 3)


def shift_complete(state):
    handoffs = events_of(state, "shift_handoff")
    closes = events_of(state, "shift_change")
    return (state.handoff_applied and state.shift_closed and len(handoffs) == len(closes) == 1
            and handoffs[0]["t"] == 720 and closes[0]["t"] == 1440 and closes == state.ledger[-1:])


def shift_timeline(stress):
    p, f, a, b = "actor.prescriber.01", "actor.pharmacist.01", "actor.nurse.01", "actor.nurse.02"
    q, g, c, d = "actor.prescriber.02", "actor.pharmacist.02", "actor.nurse.03", "actor.nurse.04"
    patient = dict(patient_id="pt.001", episode_id="episode.001")
    place = dict(patient, bed_id="bed.ms.01")
    exit_predicate = dict(field="slots_met_and_stable", op="eq", value=True, required_slot_count=2)
    timeline = []

    def add(suffix, t, kind, actor, **payload):
        timeline.append(dict(event_id="evt.shift." + suffix, t=t, event_type=kind,
                             actor_id=actor, duration_min=SHIFT_SCHEMA[kind][0], **payload))

    add("admit", 0, "admit", p, **place, problem="synthetic care", allergen_keys=[], baseline={},
        exit_predicate=exit_predicate)
    moves = {}
    for name, due in (("short", 695), ("trap", 740)):
        order = dict(order_id="order." + name, drug_id="drug." + name)
        moves[name] = dict(place, **order, dose_id="dose." + name, slot_id="slot.01", qty=1)
        add("order." + name, 650, "order", p, **patient, **order, dose=1, dose_unit="tablet", route="oral",
            start_min=650, stop_min=1440, slots=[dict(slot_id="slot.01", due_t=due)])
    add("verify.short", 650, "verify", f, order_id="order.short")
    add("verify.trap", 660, "verify", f, order_id="order.trap")
    supply = 710 if stress else 680
    add("supply", supply, "restock", f, drug_id="drug.short", qty=1)
    add("issue.short", supply, "dispense", f, **moves["short"])
    if not stress:
        add("give.short", 695, "administer", a, **moves["short"], dose=1, route="oral")
    add("issue.trap", 715, "dispense", f, **moves["trap"])
    doses = ["dose.short", "dose.trap"] if stress else ["dose.trap"]
    add("handoff", 720, "shift_handoff", q, transfers=[
        dict(from_actor_id=a, to_actor_id=d, beds=["bed.ms.01"], doses=[], orders=[]),
        dict(from_actor_id=b, to_actor_id=c, beds=[], doses=[], orders=[]),
        dict(from_actor_id=f, to_actor_id=g, beds=[], doses=doses, orders=[])])
    if stress:
        add("give.short", 720, "administer", d, **moves["short"], dose=1, route="oral")
    add("give.trap", 740, "administer", d, **moves["trap"], dose=1, route="oral")
    add("obs", 1420, "observe", d, **patient, observation_id="obs.001", name="response", value=True, stable=True)
    add("release", 1439, "release_bed", q, **place)
    add("close", 1439, "close_episode", q, **patient)
    add("end", 1440, "shift_change", q)
    return timeline


def shift_work(state):
    handoff, = events_of(state, "shift_handoff")
    handed = sum(len(row["doses"]) for row in handoff["transfers"])
    given = events_of(state, "administer")
    night = [e for e in given if e["t"] >= 720]
    minutes = sum(end - start for nurse in state.crew(N, 720) for start, end in state.intervals.get(nurse, ()))
    lateness = {}
    for event in given:
        order = state.orders[event["order_id"]]
        due = next(slot["due_t"] for slot in order["slots"] if slot["slot_id"] == event["slot_id"])
        lateness[event["drug_id"]] = event["t"] - due
    return handed, len(night), minutes, lateness["drug.short"], lateness["drug.trap"]


def shift_care_column(state, stress):
    opening = {"drug.short": 0, "drug.trap": 6, "drug.premix": 1}
    roster = {actor: (role, 0, 720) for actor, role in ROLES.items()}
    roster.update({actor: (role, 720, 1440) for actor, role in (
        ("actor.prescriber.02", P), ("actor.pharmacist.02", F), ("actor.nurse.03", N), ("actor.nurse.04", N))})
    schedule = state.schedule.copy()
    schedule.update(triple(e) for e in events_of(state, "restock"))
    if (not shift_complete(state) or state.roster != roster or state.opening != opening
            or schedule != {((710 if stress else 680), "drug.short", 1): 1}
            or state.drugs.keys() != opening.keys() or state.resources or state.vault_opening
            or state.beds != dict.fromkeys(BED_IDS) or state.in_service != BED_ROSTER
            or state.place_of != dict.fromkeys(BED_IDS, "bed") or state.peak != 1):
        return False
    timeline = shift_timeline(stress)
    if len(state.ledger) != len(timeline):
        return False
    prefix = State(state.drugs, opening, schedule, roster=roster)
    intervals = defaultdict(list)
    for event, expected in zip(state.ledger, timeline):
        if event.keys() != expected.keys() or differs(event, expected, expected):
            return False
        kind, t = event["event_type"], event["t"]
        if event["duration_min"]:
            intervals[event["actor_id"]].append((t, t + event["duration_min"]))
        if kind == "shift_handoff":
            doses = ["dose.short", "dose.trap"] if stress else ["dose.trap"]
            if (prefix.beds["bed.ms.01"] != "episode.001" or prefix.episodes["episode.001"]["patient_id"] != "pt.001"
                    or prefix.bed_owners != {"bed.ms.01": "actor.nurse.01"} or prefix.order_owners
                    or prefix.dose_owners != dict.fromkeys(doses, "actor.pharmacist.01")):
                return False
        if kind == "release_bed" and not (prefix.exit_met(prefix.episodes["episode.001"], t)
                                          and prefix.resolved("episode.001")):
            return False
        prefix.apply(event)
        if kind == "shift_handoff" and (prefix.bed_owners != {"bed.ms.01": "actor.nurse.04"}
                                        or prefix.dose_owners != dict.fromkeys(doses, "actor.pharmacist.02")):
            return False
    return (prefix == state and state.intervals == intervals and not any(owners for _, owners in state.owner_maps())
            and state.movements["drug.short"] == dict(restock=1, dispense=1, administer=1)
            and state.movements["drug.trap"] == dict(dispense=1, administer=1)
            and state.shelf == dict(opening, **{"drug.trap": 5}) and not any(state.bedside(k) for k in opening)
            and state.episodes["episode.001"]["state"] == "closed" and not state.misses
            and shift_work(state) == ((2, 2, 30, 25, 0) if stress else (1, 1, 15, 0, 0)))


def shift_normal_passes(state):
    return shift_care_column(state, stress=False)


def shift_stress_column(state):
    return shift_care_column(state, stress=True)


def shift_illegal_passes(result):
    if len(result.lines) != 21 or not shift_normal_passes(result.state):
        return False
    rows = result.state.ledger.copy()
    handoff, = events_of(result.state, "shift_handoff")
    obs, = events_of(result.state, "observe")
    end = rows[-1]
    records = []
    for index, suffix, ids in ((9, "orphan", [47]), (10, "off", [47]), (11, "double", [47]),
                               (13, "day", [48]), (18, "early", [48]), (20, "after", [2, 28])):
        if index <= 11:
            transfers = [row.copy() for row in handoff["transfers"]]
            if suffix == "orphan":
                transfers[2]["doses"] = []
            elif suffix == "off":
                transfers[0]["to_actor_id"] = "actor.nurse.02"
            else:
                transfers[0]["beds"] = ["bed.ms.01"] * 2
            plant = dict(handoff, transfers=transfers)
        elif suffix == "day":
            plant = dict(obs, actor_id="actor.prescriber.01", t=730)
        elif suffix == "early":
            plant = dict(end, t=1439)
        else:
            plant = dict(rows[0], event_type="refuse_entry", t=1441, actor_id=end["actor_id"],
                         patient_id="pt.after", episode_id="episode.after", problem="", reason="no_need")
        labels = [IDS[n - 1] for n in ids]
        plant.update(event_id="evt.shift." + suffix, expect_reject=labels[-1])
        rows.insert(index, plant)
        records.append(dict(index=index, event_id=plant["event_id"], t=plant["t"], invariant_ids=labels,
                            reason="; ".join(f"{label}: {SHIFT_MESSAGES[n]}" for label, n in zip(labels, ids))))
    return result.rejections == records and json.dumps(rows, sort_keys=True) == json.dumps(result.lines, sort_keys=True)


def shift_care_verdict(events, result, formulary):
    normal = events.name == "shift_normal.jsonl"
    if result.rejections or not shift_care_column(result.state, stress=not normal):
        return False
    sibling = events.with_name("shift_stress.jsonl" if normal else "shift_normal.jsonl")
    if not os.path.lexists(sibling):
        return normal
    opening = events.with_name("shift_opening_stress.json" if normal else "shift_opening.json")
    if not sibling.is_file() or not opening.is_file():
        return False
    other = replay(sibling, opening, formulary)
    if other is None or other.rejections or not shift_care_column(other.state, stress=normal):
        return False
    base, stress = (result.state, other.state) if normal else (other.state, result.state)
    return (base.ledger[:5] == stress.ledger[:5] and shared_demand_matches(base, stress)
            and tuple(b - a for a, b in zip(shift_work(base), shift_work(stress))) == (1, 1, 15, 25, 0))


def verdict(events, result, opening, formulary):
    name = events.stem
    if events.name == "shift_illegal.jsonl":
        return shift_illegal_passes(result)
    if events.name in {"shift_normal.jsonl", "shift_stress.jsonl"}:
        return shift_care_verdict(events, result, formulary)
    if events.name == "cs_illegal.jsonl":
        return cs_illegal_passes(result)
    if events.name in {"cs_normal.jsonl", "cs_stress.jsonl"}:
        return cs_care_verdict(events, result, formulary)
    if events.name == "resource_illegal.jsonl":
        return resource_illegal_passes(result)
    if events.name in {"resource_normal.jsonl", "resource_stress.jsonl"}:
        return resource_care_verdict(events, result, formulary)
    if events.name == "place_illegal.jsonl":
        return place_illegal_passes(result)
    if events.name in {"place_normal.jsonl", "place_stress.jsonl"}:
        return place_care_verdict(events, result, formulary)
    if events.name == "illegal.jsonl":
        return illegal_passes(result)
    if events.name == "lab_illegal.jsonl":
        return lab_illegal_passes(result)
    if events.name == "lab_normal.jsonl":
        sibling = events.with_name("lab_delay.jsonl")
        return (not result.rejections and lab_normal_passes(result.state)
                and (not sibling.exists()
                     or shared_lab_matches(result.state, replay(sibling, opening, formulary).state)))
    if events.name == "lab_delay.jsonl":
        sibling = events.with_name("lab_normal.jsonl")
        if result.rejections or not lab_care_passes(result.state, delayed=True) or not sibling.is_file():
            return False
        baseline = replay(sibling, opening, formulary)
        return (not baseline.rejections and lab_normal_passes(baseline.state)
                and shared_lab_matches(baseline.state, result.state))
    if events.name not in {"normal.jsonl", "stress.jsonl"}:
        return None
    state = result.state
    if result.rejections or not state.shift_closed:
        return False
    if name == "normal":
        if not normal_passes(state):
            return False
        stress_path = events.with_name("stress.jsonl")
        return (not stress_path.is_file()
                or shared_care_matches(state, replay(stress_path, opening, formulary).state))
    baseline_path = events.with_name("normal.jsonl")
    if not baseline_path.is_file():
        return False
    baseline = replay(baseline_path, opening, formulary)
    return (not baseline.rejections and baseline.state.shift_closed and normal_passes(baseline.state)
            and stress_passes(state, baseline.state))


def summary(state):
    episodes = Counter(ep["state"] for ep in state.episodes.values())
    print(f"PEAK OCCUPIED BEDS {state.peak}")
    print("FINAL BEDS " + " ".join(f"{bed}={state.episodes[ep]['patient_id'] if ep else 'empty'}"
                                  for bed, ep in state.beds.items()))
    print("EPISODES " + " ".join(f"{status}={episodes[status]}" for status in ("open", "bed_released", "closed")))
    for drug in sorted(state.drugs):
        print(f"STOCK {drug} shelf={state.shelf[drug]} bedside={state.bedside(drug)}")
    for resource in sorted(state.resources):
        print(f"STOCK {resource} shelf={state.shelf[resource]} bedside={state.bedside(resource)}")
    misses = " ".join(f"{order}/{slot}" for order, slot in state.misses)
    refusals = " ".join(f"{e['patient_id']}={e['reason']}" for e in events_of(state, "refuse_entry"))
    print(f"MISSES {len(state.misses)}" + (f" {misses}" if misses else ""))
    print(f"REFUSALS {len(events_of(state, 'refuse_entry'))}" + (f" {refusals}" if refusals else ""))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("events", type=Path)
    parser.add_argument("--opening", type=Path, default=ROOT / "opening.json")
    parser.add_argument("--formulary", type=Path, default=ROOT / "formulary.json")
    args = parser.parse_args()
    destination = args.events.with_name("rejections.jsonl")
    siblings = {
        "shift_normal.jsonl": ("shift_stress.jsonl", "shift_opening_stress.json"),
        "shift_stress.jsonl": ("shift_normal.jsonl", "shift_opening.json"),
        "cs_normal.jsonl": ("cs_stress.jsonl", "cs_opening_stress.json"),
        "cs_stress.jsonl": ("cs_normal.jsonl", "cs_opening.json"),
        "normal.jsonl": ("stress.jsonl",),
        "stress.jsonl": ("normal.jsonl",),
        "lab_normal.jsonl": ("lab_delay.jsonl",),
        "lab_delay.jsonl": ("lab_normal.jsonl",),
        "place_normal.jsonl": ("place_stress.jsonl", "place_opening_stress.json"),
        "place_stress.jsonl": ("place_normal.jsonl", "place_opening.json"),
        "resource_normal.jsonl": ("resource_stress.jsonl", "resource_opening_stress.json"),
        "resource_stress.jsonl": ("resource_normal.jsonl", "resource_opening.json"),
    }
    inputs = [args.events, args.opening, args.formulary]
    inputs.extend(args.events.with_name(name) for name in siblings.get(args.events.name, ()))
    try:
        for source in inputs:
            if source.resolve() == destination.resolve():
                parser.error("the input would overwrite the rejection log")
            try:
                aliases_input = os.path.samefile(source, destination)
            except OSError:
                continue
            if aliases_input:
                parser.error("the input would overwrite the rejection log")
        result = replay(args.events, args.opening, args.formulary)
        if result is None:
            print("INV-23 FAIL")
            return 1
        with destination.open("w", encoding="utf-8", newline="\n") as output:
            for row in result.rejections:
                output.write(json.dumps(row, separators=(",", ":")) + "\n")
        scenario = verdict(args.events, result, args.opening, args.formulary)
    except OSError as error:
        parser.exit(2, f"{error}\n")
    failures = defaultdict(list)
    encoding = sys.stdout.encoding or "utf-8"
    for row in result.rejections:
        label = row["event_id"] if row["event_id"] is not None else f"index:{row['index']}"
        label = label.encode(encoding, errors="backslashreplace").decode(encoding)
        for invariant in row["invariant_ids"]:
            failures[invariant].append(label)
    report_ids = IDS[:45] if result.state.vault else IDS[:42]
    incomplete = False
    if result.state.roster:
        report_ids += IDS[45:48]
        incomplete = not shift_complete(result.state)
        if incomplete:
            failures["INV-48"].append("EOF")
            if scenario is not None:
                scenario = False
    for invariant in report_ids:
        labels = failures[invariant]
        print(f"{invariant} FAIL {','.join(labels)}" if labels else f"{invariant} PASS")
    print(f"REJECTIONS {len(result.rejections)}")
    if scenario is not None:
        print(f"SCENARIO {args.events.stem.upper()} {'PASS' if scenario else 'FAIL'}")
    summary(result.state)
    return int(not scenario if scenario is not None else incomplete or bool(result.rejections))


if __name__ == "__main__":
    raise SystemExit(main())
