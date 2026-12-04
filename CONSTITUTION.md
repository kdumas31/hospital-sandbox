# Single-Hospital Model — v1 Constitution

## 1. Purpose and scope

One synthetic hospital-day is replayed from an opening balance plus an append-only event log, and a future checker accepts that day only when patient identity, bed occupancy, and drug quantities stay inside the rules below and rejects every impossible act.

v1 is exactly this: one invented hospital, one med-surg unit (`unit.medsurg.01`), one pharmacy stock location (`stock.pharmacy.01`), four beds, six patients in the two care scenarios, one 12-hour shift, plain files. Time is integer minutes from `t=0` through `t=720`. The shift window is the half-open interval `[0, 720)`. One prescriber, one pharmacist, and two nurses are on duty for that entire window. There is no second crew.

Roster, fixed for every legal opening file:

| id | kind |
| --- | --- |
| `bed.ms.01`, `bed.ms.02`, `bed.ms.03`, `bed.ms.04` | place, type `bed` only |
| `actor.prescriber.01` | role `prescriber`, window `[0, 720)` |
| `actor.pharmacist.01` | role `pharmacist`, window `[0, 720)` |
| `actor.nurse.01` | role `nurse`, window `[0, 720)` |
| `actor.nurse.02` | role `nurse`, window `[0, 720)` |

Deferred, and therefore absent as events, fields, and gates: consent and its emergency exception; 3D and any UI; FHIR and HL7; any place type other than `bed`; a second hospital; bots; controlled-substance witnessing and diversion detection; billing, coding, and prior authorization; a physiology engine or body simulator. Also absent: a second shift, a staffed-minute stock, a high-alert flag, a `reject_verify` event, compounding, order sets, and a second stock location.

Closure rule: a proposed transition is legal only when section 3 names its event type and every precondition in sections 3 and 5 holds. Every other proposed transition is illegal. Any proposed new primitive is a stop: fix this core, or reject the addition. A new primitive is not added beside an exception.

All patients, names, times, and counts used in later files are invented. A file derived from a real hospital extract is a failed v1.

## 2. Primitives and required fields

Ids are nonempty strings matching `^[a-z0-9._-]+$`. Timestamps, durations, quantities, and doses are JSON integers. Floats are illegal. `1.0` is illegal.

**Patient.** Created only by an applied `admit`. Fields: `patient_id` (string); `allergen_keys` (array of strings, duplicate-free, may be empty); `baseline` (JSON object whose values are integers or booleans, may be empty). Identity and these three fields are immutable after `admit`. `baseline` is the dose-relevant belief recorded at entry. No invariant reads `baseline`. It does not change a dose ceiling.

**Clock.** One integer minute counter. Legal event times are defined in section 3. There is no second clock.

**Place.** A bed. Fields: `bed_id`; `place_type` = `bed`; `occupancy` in `{empty, occupied}`; `occupant_patient_id` (string or null); `occupant_episode_id` (string or null). Empty beds have both occupants null. Occupied beds have both set. No bay, chair, or procedure room exists.

**Resource / drug.** A formulary item plus two custody pools for that `drug_id`. Formulary fields, all required: `drug_id`; `dose_unit` (string); `dose_ceiling` (integer ≥ 1); `route` (string); `allergen_keys` (duplicate-free array of strings, may be empty); `duplicate_group` (nonempty string). Opening shelf fields: `drug_id`; `qty` (integer ≥ 0). Every formulary drug has exactly one opening shelf row, and every shelf row names a formulary drug. Bedside quantity of a drug is the count of `dose_id` records for that drug whose state is `dispensed`. It starts at 0. Quantity equations count dispensable units. `dose` is the labeled amount on an order in `dose_unit` and is never added to a pool. Staffed-minute is not a resource. There is no staffed-minute id, stock, balance, or event.

**Actor.** Fields: `actor_id`; `role` in `{prescriber, pharmacist, nurse}`; `shift_start` = 0; `shift_end` = 720. The four roster rows are the entire actor population. No event creates, removes, or retimes an actor. The two nurses are two actors. Their hands-on intervals may share clock time. One actor's intervals may not.

**Episode.** Fields: `episode_id`; `patient_id`; `bed_id`; `entry_t` (integer, the `admit` timestamp); `state` in `{open, bed_released, closed}`; `problem` (nonempty string); `exit_predicate` stored verbatim from `admit`. A `patient_id` has at most one episode record in a log. States move only `open` → `bed_released` → `closed`.

The only legal `exit_predicate` object is:

```json
{"field":"slots_met_and_stable","op":"eq","value":true,"required_slot_count":1}
```

`required_slot_count` is an integer ≥ 1. Any other field, operator, value, or count is an illegal `admit`. The predicate is fixed at `admit`. No later event rewrites it. There is no non-medication exit in v1.

Ledger comparison, evaluated only from applied events: `slots_met_and_stable` is true exactly when both parts are true. Part A: the number of distinct slot keys `(order_id, slot_id)` on orders whose `episode_id` is this episode, for which at least one `dose_id` is in state `administered`, is ≥ `required_slot_count`. Part B: at least one applied `observe` names this `patient_id`, and the latest of those has `stable` = true. Latest means greatest `t`, breaking ties by later file order among applied observes. If no observe has been applied, the comparison is false. `close_episode` and `release_bed` read this boolean and require it to equal `true`.

**Clinical state.** `allergen_keys` and `baseline` from the patient record, plus an append-only observation list. Each observation: `observation_id`, `t`, `patient_id`, `episode_id`, `name` (nonempty string), `value` (integer, boolean, or string), `stable` (boolean). An observation does not overwrite `baseline` or `allergen_keys`, and it does not rewrite an earlier observation. Only an applied `observe` appends clinical state after `t=0`. Applying an observation does not itself create, hold, or discontinue an order.

**Order.** Fields: `order_id`; `patient_id`; `episode_id`; `drug_id`; `dose` (integer ≥ 1); `dose_unit`; `route`; `start_min`; `stop_min`; `slots` (array of `{slot_id, due_t}`, length ≥ 1); `state` in `{pending_verify, verified, held, discontinued}`; `hold_reason` (string or null); `discontinue_reason` (string or null). `slot_id` values are unique inside the order. An order is **live at t** exactly when `state` is `verified` and `start_min ≤ t < stop_min`. Held, discontinued, and `pending_verify` orders are not live. No event type resumes a held order. A new order is required.

**Dose (`dose_id`).** Created only by an applied `dispense`, always for one unit. Fields: `dose_id`; `order_id`; `patient_id`; `episode_id`; `drug_id`; `slot_id`; `state`. The binding `(order_id, patient_id, episode_id, drug_id, slot_id)` is immutable. `slot_key` is the pair `(order_id, slot_id)`. Non-terminal state is only `dispensed` (custody at the bedside). Terminal states are `{administered, wasted, returned}`. A `dose_id` has at most one terminal state, and a terminal state never changes. Wasted and returned do not count as administered. `late` is set only at `administer`: true when `t > due_t`, otherwise false. `t = due_t` is not late.

**Action / observation.** Every action and every observation is an event in section 3. `duration_min` is the canonical integer for its type. There is no side channel that changes beds, quantities, dose state, or clinical facts.

**Ledger.** The applied event list, append-only, in file order. Each applied record keeps `event_id`, `t`, `event_type`, `actor_id`, `duration_min`, and the type's payload. Current state is the pure function of the opening projection plus the applied events. A rejected event is not in the ledger.

**Invariant.** A named predicate `INV-xx` on `(current_state, proposed_event)` that returns pass or fail before the event is applied. The full set is section 5. A fail leaves state unchanged.

**Opening projection, before any event.** Four beds empty. Shelf quantities from `opening.json`. Bedside 0 for every drug. No patients, episodes, orders, doses, observations, overrides, or misses. No actor intervals. Every `restock_schedule` entry unused. `shift_closed` = false. Ledger empty.

`opening.json` fields, and no others: `t` = 0; `shift` = `{"start":0,"end":720}`; `beds` (the four roster beds, each `occupancy` = `empty`); `actors` (the four roster actors); `shelf` (one row per formulary drug); `restock_schedule` (array of `{t, drug_id, qty}` with `0 ≤ t < 720`, `qty ≥ 1`, drug in the formulary). It contains no arrivals, no occupied bed, and no embedded events.

## 3. Legal events

An event is legal only when its type is in the table below, the common envelope holds, and the row's preconditions hold. Otherwise it is illegal and is not applied.

**Envelope, all events.** Required: `event_id`, `t`, `event_type`, `actor_id`, `duration_min`, plus the row's fields. No other field is present, except the annotation `expect_reject` defined in section 6, which is removed before any precondition is judged. `duration_min` equals the canonical value. A mismatch is illegal and occupies no interval.

**Canonical durations.** Nonzero only for hands-on acts.

| event_type | duration_min | movement |
| --- | ---: | --- |
| `verify` | 10 | none |
| `dispense` | 5 | transfer |
| `administer` | 15 | destroy bedside |
| `waste_bedside` | 5 | destroy bedside |
| `waste_shelf` | 5 | destroy shelf |
| `return` | 5 | transfer |
| `order`, `admit`, `refuse_entry`, `hold`, `discontinue`, `override`, `observe`, `miss`, `release_bed`, `close_episode`, `restock` | 0 | none, except `restock` adds shelf |
| `shift_change` | 0 | none |

`admit` and `release_bed` are zero-duration state transitions. `hold`, `discontinue`, and `override` are decisions and are zero-duration. `order`, `refuse_entry`, `observe`, `miss`, `close_episode`, `restock`, and `shift_change` are zero-duration.

**Interval rule.** A positive duration occupies the half-open interval `[t, t+duration_min)`. That interval lies inside `[0, 720)`, which means `t ≥ 0` and `t+duration_min ≤ 720`. Two positive intervals of the **same** `actor_id` overlap when `a < b+db` and `b < a+da`. Overlap is illegal. `[0, 10)` and `[10, 15)` do not overlap. A zero-duration event occupies nothing, overlaps nothing, and does not collide with a positive interval that covers its `t`. Overlap is judged only against **applied** positive intervals of that same actor. Different actors may overlap. A rejected event adds no interval.

**Duty.** For every type except `shift_change`, `0 ≤ t < 720` and `actor_id` is on the roster. `shift_change` has `t = 720`. File order is processing order. `max_accepted_t` starts at `0` and is updated to the applied event's `t` only when that event is applied. A rejected event never changes `max_accepted_t`: it does not move the cursor backward, and a malformed or out-of-range `t` does not poison it forward. Every event must have `t ≥ max_accepted_t`. Equal timestamps are legal. At equal `t`, earlier file order is already part of state.

**Role map.**

| event_type | legal role |
| --- | --- |
| `admit`, `refuse_entry`, `order`, `override`, `release_bed`, `close_episode` | `prescriber` |
| `verify`, `dispense`, `return`, `waste_shelf`, `restock`, `hold` | `pharmacist` |
| `discontinue` | `pharmacist` if state is `pending_verify`; `prescriber` if state is `pending_verify`, `verified`, or `held` |
| `administer`, `waste_bedside`, `miss` | `nurse` |
| `observe` | `prescriber` or `nurse` |
| `shift_change` | any roster role |

**Shared predicates.**

- **Live order** at the event's `t`: defined in section 2.
- **Standing verified**: `state` is `verified`, window ignored.
- **Allergy match**: the intersection of `patient.allergen_keys` and `formulary[drug].allergen_keys` is nonempty.
- **Applied override** for an order: an applied `override` with that `order_id` and that `patient_id`.
- **Custody resolved** for an episode: no `dose_id` with that `episode_id` has state `dispensed`.
- **Clinical-on-episode** types: `order`, `verify`, `hold`, `discontinue`, `override`, `dispense`, `administer`, `waste_bedside`, `return`, `observe`, `miss`. Each names the episode directly or through its order or dose. `waste_shelf` does not.
- **Free bed**: a roster bed with `occupancy` = `empty`.

| event_type | required fields beyond the envelope | actor | duration_min | preconditions | state transition |
| --- | --- | --- | ---: | --- | --- |
| `admit` | `patient_id`, `episode_id`, `bed_id`, `problem`, `allergen_keys`, `baseline`, `exit_predicate` | prescriber | 0 | `patient_id` and `episode_id` are new. `problem` nonempty. `bed_id` is a roster bed and empty. At least that one bed is free. Predicate object is the single legal object, with `required_slot_count ≥ 1`. `allergen_keys` duplicate-free. | Create the patient. Create the episode in `open` with `entry_t = t`, that `bed_id`, that problem, and that predicate. Set the bed occupied by this patient and episode. No quantity change. |
| `refuse_entry` | `patient_id`, `episode_id`, `bed_id`, `problem`, `allergen_keys`, `baseline`, `exit_predicate`, `reason` | prescriber | 0 | Same payload shape as `admit`, and this `patient_id` has no episode. `reason` is `no_bed` only when zero beds are free. `reason` is `no_need` only when at least one bed is free and `problem` is `""`. If zero beds are free and `problem` is `""`, `reason` is `no_bed`. A `refuse_entry` while a bed is free and `problem` is nonempty is illegal. | No patient, episode, bed, or quantity is created. The event remains only in the applied ledger. |
| `order` | `order_id`, `patient_id`, `episode_id`, `drug_id`, `dose`, `dose_unit`, `route`, `start_min`, `stop_min`, `slots` | prescriber | 0 | Episode of that patient is `open` and the ids match. `order_id` new. Drug in formulary. `dose ≥ 1`. `t ≤ start_min < stop_min ≤ 720`. Each `due_t` is an integer with `start_min ≤ due_t < stop_min`. Slot ids unique inside the order. | Create the order in `pending_verify`. Reasons null. No bed or quantity change. |
| `verify` | `order_id` | pharmacist | 10 | Order is `pending_verify`. `t < stop_min`. No allergy match, or an applied override exists for this order and its patient. `dose ≤ dose_ceiling`. No other standing verified order for this patient shares `duplicate_group`. Episode is `open`. | Order state becomes `verified`. No quantity change. A verify that fails allergy, ceiling, or duplicate is illegal. The legal record of a failed check is a later `hold` or `discontinue`. |
| `hold` | `order_id`, `reason` | pharmacist | 0 | Order is `pending_verify`. Episode is `open`. `reason` is a nonempty string. Legal even when verify checks would pass. | State becomes `held`. `hold_reason` is `reason`. No quantity change. |
| `discontinue` | `order_id`, `reason` | see role map | 0 | `reason` nonempty. Pharmacist: state is `pending_verify`. Prescriber: state is `pending_verify`, `verified`, or `held`. Episode is `open`. Already `discontinued` is illegal. | State becomes `discontinued`. `discontinue_reason` is `reason`. No quantity change. Existing `dose_id` records are unchanged. |
| `override` | `order_id`, `patient_id` | prescriber | 0 | Order exists, is `pending_verify`, and its `patient_id` matches. Episode is `open`. No override for this `order_id` is already applied. | Append an override record `(order_id, patient_id, actor_id, t)`. Order state unchanged. The override is allergy-only: it licenses no ceiling breach and no duplicate. It does not expire. |
| `dispense` | `order_id`, `patient_id`, `episode_id`, `bed_id`, `drug_id`, `dose_id`, `slot_id`, `qty` | pharmacist | 5 | `qty` = 1. `dose_id` is new. Order is live at `t` for this patient, episode, and drug. Episode is `open` and occupies `bed_id`. `slot_id` belongs to the order. No `dose_id` for that `slot_key` is `dispensed` or `administered`. Shelf of the drug ≥ 1. | Shelf −1. Bedside +1. Hospital total unchanged. Create the dose in `dispensed` bound to that order, patient, episode, drug, and slot. |
| `administer` | `order_id`, `patient_id`, `episode_id`, `bed_id`, `drug_id`, `dose_id`, `slot_id`, `dose`, `route`, `qty` | nurse | 15 | `qty` = 1. `dose_id` exists, state is `dispensed`, and its binding equals the named order, patient, episode, drug, and slot. Event `dose` and `route` equal the order. Order is live at `t`. Episode is `open` on `bed_id`. No `dose_id` for this `slot_key` is already `administered`. Bedside of the drug ≥ 1. | Bedside −1. Hospital total −1. Dose state becomes `administered`. `late` is `t > due_t`. A late administer is legal and is that slot's one administration. |
| `waste_shelf` | `drug_id`, `qty` | pharmacist | 5 | Drug in formulary. `qty ≥ 1`. Shelf ≥ `qty`. No `dose_id` on the event. | Shelf −`qty`. Bedside unchanged. Hospital total −`qty`. No dose record changes. |
| `waste_bedside` | `dose_id`, `drug_id`, `patient_id`, `episode_id`, `bed_id`, `qty` | nurse | 5 | `qty` = 1. Dose exists, state `dispensed`, drug and patient and episode match, episode `open` on `bed_id`. | Bedside −1. Hospital total −1. Dose state becomes `wasted`. |
| `return` | `dose_id`, `drug_id`, `patient_id`, `episode_id`, `bed_id`, `qty` | pharmacist | 5 | `qty` = 1. Dose exists, state `dispensed`, drug and patient and episode match, episode `open` on `bed_id`. | Bedside −1. Shelf +1. Hospital total unchanged. Dose state becomes `returned`. Returned units join bulk shelf. |
| `observe` | `observation_id`, `patient_id`, `episode_id`, `name`, `value`, `stable` | prescriber or nurse | 0 | `observation_id` new. Episode of that patient is `open`. `name` nonempty. `stable` is boolean. | Append the observation. No order, bed, or quantity change. |
| `miss` | `order_id`, `patient_id`, `episode_id`, `slot_id` | nurse | 0 | Order is live at `t` and the ids match. Slot belongs to the order. Episode is `open`. No dose for the `slot_key` is `administered`. No miss for the `slot_key` is already applied. | Record one omission for the `slot_key`. No quantity change. The dose, if `dispensed`, stays `dispensed`. A later `administer` of that dose remains legal. The miss does not count toward the exit predicate. |
| `release_bed` | `episode_id`, `patient_id`, `bed_id` | prescriber | 0 | Episode is `open`, patient matches, and it occupies `bed_id`. Custody resolved. `slots_met_and_stable` is true. | Bed becomes empty, occupants null. Episode state becomes `bed_released`. Episode is not closed. No quantity change. |
| `close_episode` | `episode_id`, `patient_id` | prescriber | 0 | Episode state is `bed_released` (the bed is already empty). Patient matches. Custody resolved. `slots_met_and_stable` is true. | Episode state becomes `closed`. Beds and quantities unchanged. |
| `restock` | `drug_id`, `qty` | pharmacist | 0 | An unused `restock_schedule` entry equals this `t`, `drug_id`, and `qty`. | Consume that entry. Shelf +`qty`. Bedside unchanged. Hospital total +`qty`. |
| `shift_change` | none | any roster actor | 0 | `t` = 720. No `shift_change` is already applied. | `shift_closed` becomes true. No second crew. No bed, order, or quantity change. Every later event is illegal. |

`waste` as an event type is illegal. Shelf destruction is only `waste_shelf`. Bedside destruction of a dose is only `waste_bedside`.

**Flow rules, all mandatory.**

1. Entry fails closed. Zero free beds makes `admit` illegal. The only legal record of that arrival is `refuse_entry` with `reason` = `no_bed`. A missing event is not an admission.
2. `dispense` requires a live verified order for that patient and that drug. `administer` requires a live verified order, the correct patient, and a `dose_id` in `dispensed` at that patient's bedside, bound to that slot.
3. One `slot_key` has at most one `administered` dose and at most one `dispensed` dose. A slot whose doses are all `wasted` or `returned` may be dispensed again as a new `dose_id`.
4. Allergy, dose ceiling, and therapeutic duplicate are verify-time rules only. They are not re-checked at `dispense` or `administer`. Ceiling and duplicate ignore any override. There is no `reject_verify` event. The checker does not invent a `hold`.
5. High-alert is not a flag. The live-verified-order gate is the only verify gate on `dispense` and `administer`.
6. `release_bed` does not close the episode. Between an applied `release_bed` and the later `close_episode`, every clinical-on-episode event for that episode is illegal. `admit` of another patient onto the freed bed is legal in that gap. `close_episode` while the episode is still `open` is illegal.
7. A `dispensed` dose blocks `release_bed`. A false exit comparison blocks `release_bed`. A held bed blocks `admit`. The legal arrival record is then `refuse_entry`.
8. `restock` is legal only for an unused scheduled triple. Omitting a scheduled restock is invariant-legal. It fails the Normal scenario contract in section 6.

## 4. Conservation

Per drug, every term is a nonnegative integer summed over the **applied** log. `opening` is the shelf qty in `opening.json`. Bedside opening is 0.

```text
shelf   = opening + restock - dispense + return - shelf_waste
bedside = dispense - administer - bedside_waste - return
shelf + bedside = opening + restock - administer - shelf_waste - bedside_waste
```

`dispense` and `return` are transfers. Each leaves the hospital total unchanged. `administer`, `waste_shelf`, and `waste_bedside` are destruction at the pool that currently holds the units. Destruction cuts the total by the qty destroyed. No legal event both transfers and destroys. No event sets `shelf`, `bedside`, or `total` by documentation.

| event | shelf | bedside | total |
| --- | ---: | ---: | ---: |
| `restock` qty | +qty | 0 | +qty |
| `dispense` 1 | −1 | +1 | 0 |
| `administer` 1 | 0 | −1 | −1 |
| `waste_shelf` qty | −qty | 0 | −qty |
| `waste_bedside` 1 | 0 | −1 | −1 |
| `return` 1 | +1 | −1 | 0 |
| every other legal type | 0 | 0 | 0 |

After every applied event, for every drug, shelf ≥ 0, bedside ≥ 0, bedside equals the count of that drug's `dispensed` doses, and the three equations hold.

**Proof trace for one drug.** These six movements are the conservation proof. They are not a clinical scenario. Opening is 10. Final shelf is 7, bedside is 0, total is 7. In the event grammar, `dispense`, `administer`, `waste_bedside`, and `return` each have qty 1, so the rows "dispense 6" and "administer 4" are the nets of six and four successive qty-1 events. `restock` 4 and `waste_shelf` 2 are single legal events. `waste_bedside` 1 and `return` 1 are single qty-1 events. Each unit step applies the same delta as the table, so the identity holds after every unit as well as after every net.

RHS means `opening + restock − administer − shelf_waste − bedside_waste`.

| step | movement | shelf | bedside | total | RHS | shelf+bedside = RHS |
| --- | --- | ---: | ---: | ---: | --- | --- |
| 0 | opening | 10 | 0 | 10 | 10+0−0−0−0 = 10 | 10 = 10 |
| 1 | restock 4 | 14 | 0 | 14 | 10+4−0−0−0 = 14 | 14 = 14 |
| 2 | dispense 6 | 8 | 6 | 14 | 10+4−0−0−0 = 14 | 14 = 14 |
| 3 | administer 4 | 8 | 2 | 10 | 10+4−4−0−0 = 10 | 10 = 10 |
| 4 | bedside waste 1 | 8 | 1 | 9 | 10+4−4−0−1 = 9 | 9 = 9 |
| 5 | return 1 | 9 | 0 | 9 | 10+4−4−0−1 = 9 | 9 = 9 |
| 6 | shelf waste 2 | 7 | 0 | 7 | 10+4−4−2−1 = 7 | 7 = 7 |

Row arithmetic: 10+4 = 14; 14−6 = 8 and bedside 0+6 = 6; 6−4 = 2 and total 14−4 = 10; 2−1 = 1 and total 10−1 = 9; shelf 8+1 = 9 and bedside 1−1 = 0; shelf 9−2 = 7 and total 9−2 = 7.

Closed form from the same totals: shelf = 10 + 4 − 6 + 1 − 2 = 7. Bedside = 6 − 4 − 1 − 1 = 0. Hospital = 10 + 4 − 4 − 2 − 1 = 7. The two transfers leave the total unchanged. Each destruction cuts the total by the amount destroyed in that pool.

## 5. Invariants

Each rule is evaluated on the proposed event and the current state. The event is illegal when the offending condition is true. The message is the fixed sentence stored in the rejection.

**INV-01 Identity immutable.** Message: `identity fields differ from the applied binding`. Offends when an existing `dose_id`, `order_id`, `episode_id`, or `patient_id` is named together with an `order_id`, `patient_id`, `episode_id`, `drug_id`, or `slot_id` other than its stored binding, or when a second `admit` reuses a `patient_id` with different `allergen_keys` or `baseline`. Gates: `admit`, `order`, `override`, `dispense`, `administer`, `waste_bedside`, `return`, `observe`, `miss`, `release_bed`, `close_episode`.

**INV-02 Time monotonic.** Message: `timestamp is not an in-window integer in file order`. Offends when `t` is not a JSON integer, or `t` is less than `max_accepted_t`, or a non-`shift_change` has `t` outside `[0, 720)`, or `shift_change` has `t ≠ 720`, or any event has `t > 720`. Gates: every event.

**INV-03 One episode per patient.** Message: `patient already has an episode record`. Offends when `admit` or `refuse_entry` names a `patient_id` that already has an episode in any state. Gates: `admit`, `refuse_entry`.

**INV-04 One patient per bed.** Message: `bed is already occupied`. Offends when `admit` names a bed whose `occupancy` is `occupied`. Gates: `admit`.

**INV-05 Entry fails closed.** Message: `admit with zero free beds`. Offends when `admit` is proposed and the count of empty roster beds is 0. Gates: `admit`. Silent success is illegal: that arrival is recorded only by `refuse_entry`.

**INV-06 Qualifying need.** Message: `refusal reason does not match beds and problem`. Offends when `admit` has an empty `problem`, or `refuse_entry` violates the reason rule in section 3, or `refuse_entry` is used while a bed is free and `problem` is nonempty. Gates: `admit`, `refuse_entry`.

**INV-07 Actor on duty and in scope.** Message: `actor is not the roster role for this event`. Offends when `actor_id` is not on the roster, or the role is not the role map's role for the type. Gates: every event.

**INV-08 Interval and canonical duration.** Message: `hands-on interval is outside the shift or overlaps this actor`. Offends when `duration_min` is not the canonical integer, or a positive interval is not inside `[0, 720)`, or it overlaps an applied positive interval of the same `actor_id`. A rejected interval does not count. A canonical zero duration never overlaps. Gates: every event.

**INV-09 Dispense requires a live verified order.** Message: `dispense without a live verified order for this patient and drug`. Offends when the named order is not live at `t`, or patient, episode, or drug differs from the order. Gates: `dispense`.

**INV-10 Administer gate.** Message: `administer without live order, bedside dose, and exact patient match`. Offends when the order is not live at `t`, or `dose_id` is not `dispensed`, or the event's patient, episode, drug, slot, dose, or route differs from the dose binding and the order, or `bed_id` is not the episode's occupied bed. A wrong-patient administration offends this rule. Gates: `administer`.

**INV-11 Allergy.** Message: `verify allergy match without an applied override for this order`. Offends when a verify's drug matches the patient's `allergen_keys` and no applied `override` exists for that `order_id` and `patient_id`. Gates: `verify`.

**INV-12 Dose ceiling.** Message: `verify dose is above the ceiling or the unit or route differs`. Offends when `dose > dose_ceiling`, or `dose_unit` differs, or `route` differs from the formulary item. `dose = dose_ceiling` is legal. An override does not waive this rule. `dose_unit` and `route` are checked only at `verify`, not at `order`. Gates: `verify`.

**INV-13 Therapeutic duplicate.** Message: `verify while another standing verified order shares duplicate_group`. Offends when another order for the same patient has `state` = `verified` and the same `duplicate_group`, whatever its time window. The order being verified is not yet standing. A `discontinued` or `held` order does not block. An override does not waive this rule. Gates: `verify`.

**INV-14 Shelf nonnegative.** Message: `shelf would become negative`. Offends when `dispense` has shelf &lt; 1 or `waste_shelf` has shelf &lt; `qty`. Gates: `dispense`, `waste_shelf`.

**INV-15 Bedside nonnegative.** Message: `bedside would become negative`. Offends when `administer`, `waste_bedside`, or `return` names a drug whose dispensed count is 0. Gates: `administer`, `waste_bedside`, `return`.

**INV-16 Conservation.** Message: `quantity identity would break or quantity is set by documentation`. Offends when the event contains any of `shelf`, `bedside`, `total`, `on_hand`, `total_delta`, `shelf_delta`, `bedside_delta`, or when the prospective pools after the section 4 delta would break either equation or either nonnegative bound. Gates: every event. A clean legal quantity event has a prospective state that satisfies section 4 and does not offend.

**INV-17 Dose binding and one terminal state.** Message: `dose_id is unknown, rebound, or already terminal`. Offends when a terminal dose is named by `administer`, `waste_bedside`, or `return`, or a `dispense` reuses a `dose_id`, or the event's binding differs from the dose. Gates: `dispense`, `administer`, `waste_bedside`, `return`.

**INV-18 Schedule-slot uniqueness.** Message: `slot already has a dispensed or administered unit`. Offends when `dispense` finds a `dispensed` or `administered` dose for the `slot_key`, or `administer` finds an `administered` dose for the `slot_key`. A second administered unit for the same slot is rejected. Gates: `dispense`, `administer`.

**INV-19 Close episode.** Message: `close_episode before release, with unresolved custody, or with a false exit comparison`. Offends when the episode is not `bed_released`, or any of its doses is `dispensed`, or `slots_met_and_stable` is not true. `close_episode` of an `open` episode is the bed-still-held violation. Gates: `close_episode`.

**INV-20 Release bed and the clinical gap.** Message: `release_bed is early, or a clinical act names an episode that is not open`. Offends when `release_bed` finds the episode not `open`, the wrong bed, unresolved custody, or a false exit comparison, or when a clinical-on-episode event names an episode whose state is not `open`. Gates: `release_bed` and every clinical-on-episode type.

**INV-21 Restock schedule.** Message: `restock does not match one unused scheduled triple`. Offends when no unused `restock_schedule` entry has the same `t`, `drug_id`, and `qty`. Gates: `restock`.

**INV-22 Unique event_id.** Message: `event_id is missing, duplicated, or not a legal id`. Offends when `event_id` is absent, fails the id pattern, or equals an earlier event's `event_id` in the file. Gates: every event.

**INV-23 Opening purity.** Message: `opening is not the t=0 empty hospital`. Offends when `opening.json` or `formulary.json` is not the section 2 shape: `t≠0`, shift not `[0, 720)`, roster not the four beds and four actors, any bed occupied, any patient or episode or order or dose present, bedside present, shelf drug set unequal to the formulary, a schedule entry illegal, or a formulary row missing a required field. Gates: the opening load, before events. A bad opening applies no events.

**INV-24 Closed schema.** Message: `event type or payload is outside the legal schema`. Offends when `event_type` is not one of the 18 types in section 3 (including `reject_verify`, `waste`, `refuse`, `discharge`, and `transfer`), or a required field is missing, or a JSON type is wrong, or a duplicate JSON key appears, or a line is blank or unparseable, or an extra field other than `expect_reject` and other than the INV-16 documentary names is present. Gates: every line.

**INV-25 Clinical state.** Message: `clinical belief was rewritten by something other than observe`. Offends when an event other than `admit` or `refuse_entry` carries `allergen_keys` or `baseline`, or when an event other than `observe` carries `stable`, or an `observe` is not the append defined in section 3. Gates: `observe`, and any other event that carries those fields.

**INV-26 Order lifecycle.** Message: `order transition is not one of the legal edges`. Offends when `verify`, `hold`, or `override` finds a state other than `pending_verify`; `verify` has `t ≥ stop_min`; `discontinue` violates the role-and-state split; a second `override` names an order that already has one; `override`'s patient differs from the order; or `order` reuses an existing `order_id` or violates the slot and window shape in section 3. Gates: `order`, `verify`, `hold`, `discontinue`, `override`.

**INV-27 Miss.** Message: `miss is not a single omission of a live unadministered slot`. Offends when the order is not live, the slot is absent, a dose for the slot is `administered`, or a miss for the slot is already applied. Gates: `miss`.

**INV-28 Shift change.** Message: `shift_change is not the single marker at t=720, or an event follows it`. Offends when a second `shift_change` is proposed, or any event is proposed after an applied `shift_change`. Gates: `shift_change` and every event after an applied one.

**INV-29 References resolve.** Message: `the event names an id that applied state does not contain`. Offends when a required `order_id`, `dose_id`, `episode_id`, `patient_id`, `bed_id`, `drug_id`, or `slot_id` is unknown in applied state, except for the newly introduced id(s) on `admit`, `refuse_entry` (`patient_id`, `episode_id`), `order`, `dispense`, and `observe`. A rejected event's ids stay unknown. Gates: every event that names an existing id.

**INV-30 Quantity grammar.** Message: `qty is not the canonical integer for this type`. Offends when `dispense`, `administer`, `waste_bedside`, or `return` has `qty ≠ 1`, or `waste_shelf` or `restock` has `qty < 1`, or `waste_shelf` carries a `dose_id`. Gates: those six types.

**INV-31 Exit predicate.** Message: `exit predicate is not the one stored comparison`. Offends when `admit` or `refuse_entry` carries any predicate other than the section 2 object, or when any other event contains `exit_predicate` or `required_slot_count`. Gates: `admit`, `refuse_entry`, and any other event that carries those fields.

**INV-32 Co-location.** Message: `drug move is not on the open episode's bed`. Offends when `dispense`, `administer`, `waste_bedside`, or `return` names a `bed_id` other than the bed occupied by that `open` episode. Gates: those four types.

An event can offend several invariants. All of them are recorded. An invariant that does not gate the event does not fire.

## 6. Replay and reject-and-continue semantics

`check.py` does not exist yet. When it is written, it does only what this section says.

State is a pure function of `opening.json`, `formulary.json`, and the applied prefix. The checker reads no clock, no random source, and no network. Two replays of the same files produce the same applied state and the same rejection log.

Algorithm:

1. Load opening and formulary. If INV-23 fails, write no applied state, report INV-23 FAIL, and stop.
2. Start from the section 2 opening projection. Applied ledger empty. Rejection list empty. `max_accepted_t` is `0`.
3. Read `events.jsonl` strictly in file order, one JSON object per line.
4. For each line, remove `expect_reject` if present and keep it only as annotation. Judge the stripped event against **every** invariant on the current state.
5. If one or more invariants fail: do not apply the event. Append one rejection record. Add no actor interval. Change no quantity, bed, order, dose, or clinical fact. Continue to the next line, which is judged against that same unchanged state.
6. If none fail: append the event to the applied ledger, set `max_accepted_t` to that event's `t`, and apply the section 3 transition. The prospective section 4 identity already held, because INV-16 passed.
7. A rejected event consumes no actor time and no quantity, and does not change `max_accepted_t`. Later events cannot treat it as applied. A rejected `override` does not license `verify`. A rejected `dispense` creates no `dose_id`. A rejected positive interval does not block a later interval.

Rejection record, one JSON object per line, keys in this order, `invariant_ids` sorted lexicographically:

```json
{"index":0,"event_id":"evt.1","t":0,"invariant_ids":["INV-04"],"reason":"INV-04: bed is already occupied"}
```

`index` is the 0-based file line. If `event_id` or `t` is missing or the wrong type, that field is JSON `null`. `reason` is the fired messages joined by `"; "` in invariant-id order. The rejection log is `rejections.jsonl` in the same directory as the events file being checked. It is not part of the ledger and not part of clinical state. State is computed. It is not stored as an authority.

End-of-run report, one line per invariant, in id order: `INV-01 PASS` or `INV-01 FAIL` followed by a comma-separated list of offending `event_id` values (or `index:N` when `event_id` is null). Then `REJECTIONS` and the count. Then a scenario line.

**Scenario verdict** is selected by filename.

- `normal.jsonl` passes only when every invariant is PASS, the rejection log is empty, and all of the following hold: exactly six applied `admit` events and zero `refuse_entry`; peak occupied-bed count ≤ 4; every `restock_schedule` entry applied once; every episode `closed` before `shift_change`; exactly one `shift_change` and it is the last event at `t=720`; at least one drug has Normal dispense count &gt; opening qty, and that drug's Normal restock qty makes `opening + restock ≥ dispense`; the section 7 exercises are present; the six arrival payloads match section 7.
- `stress.jsonl` passes only when every invariant is PASS, the rejection log is empty, and all of the following hold: zero `restock` events; exactly one `shift_change` as the last event at `t=720`; the six arrival payloads match Normal except that attempts 1 through 4 are `admit`, and at least one of attempt 5 or attempt 6 is `refuse_entry` with `reason` = `no_bed` while every non-refused attempt is `admit`; for at least one short drug S (a drug with Normal dispense count &gt; opening qty), Stress restock of S is 0, Stress dispense count of S is &lt; Normal's, an applied `miss` names an order for S, and that miss's patient still has an episode in `open` on an occupied bed whose exit comparison is false. A below-zero dispense is absent. The scenario fails if Normal is not in the same `scenarios/` directory, because S is defined from Normal.
- `illegal.jsonl` passes only when every planted illegal event is rejected and the expected id is in that event's `invariant_ids`. Planted events are those that carry `expect_reject`. Every event without `expect_reject` is applied. The file contains at least these four planted events: an `administer` whose `patient_id` differs from the dose's patient, with `expect_reject` = `INV-10`; a `dispense` that would drive shelf below 0, with `expect_reject` = `INV-14`; a `close_episode` while the episode is `open`, with `expect_reject` = `INV-19`; an `admit` onto an occupied bed, with `expect_reject` = `INV-04`. Extra fired ids do not fail the scenario. An applied planted event fails it. A rejected unplanted event fails it.
- Any other filename has no scenario line. Invariants still report. Fixtures are in this class.

A Normal or Stress file that rejects any event fails that scenario. An Illegal file that applies any planted event fails that scenario.

## 7. The three scenarios and the fixtures contract

Layout the later steps will write. This step writes none of these files. `check.py` is not among them yet.

```text
hospital/
  opening.json
  formulary.json
  invariants.md
  scenarios/normal.jsonl
  scenarios/stress.jsonl
  scenarios/illegal.jsonl
  fixtures/
```

`opening.json` is the shared t=0 file from section 2. Both care scenarios and Illegal use it and the same `formulary.json`. Opening has no arrivals.

`formulary.json` has no fixed drug count and includes all four of: one allergy-trap drug (`allergen_keys` nonempty); one duplicate-therapy pair (two `drug_id`s, one shared `duplicate_group`); one dose-ceiling drug (`dose_ceiling` a positive integer); and one short drug whose opening qty is below the qty Normal's applied dispenses will move. No high-alert field exists.

**Shared arrival contract.** Normal and Stress each contain exactly six arrival events (`admit` or `refuse_entry`), ordered by `t` then file order. Attempt i in Normal and attempt i in Stress carry the same `patient_id`, `t`, `episode_id`, `bed_id`, `problem`, `allergen_keys`, `baseline`, and `exit_predicate`. Event type may differ only where Stress records `refuse_entry` and Normal records `admit`.

**Shared demand.** For every `patient_id` admitted in both logs, the multiset of `order` payloads is identical: `order_id`, `patient_id`, `episode_id`, `drug_id`, `dose`, `dose_unit`, `route`, `start_min`, `stop_min`, `slots`, `t`, `actor_id`. Orders for a patient refused only in Stress appear only in Normal. Staffing, shift, formulary, and these arrival and order payloads do not differ. The only supply difference is that Normal applies every `restock_schedule` entry and Stress applies none. After the first slot that Normal dispenses and Stress cannot, later custody, miss, release, close, and refusal events may differ.

**Normal content.** Restock covers the short drug. Stays are staggered so all six attempts `admit` and peak occupancy stays ≤ 4. For each patient: order, verify, dispense, administer, an `observe` with `stable` = true that makes the stored comparison true, every dose terminal, then `release_bed`, then `close_episode`, with no applied clinical-on-episode event between those two. Also present, so the gates are exercised on legal paths: one allergy match with an applied `override` then an applied `verify`; one order with `dose > dose_ceiling` that ends `held` or `discontinued` and is never verified; one duplicate pair of which the later order ends `held` or `discontinued` and is never verified. The three equations hold. Every hands-on interval sits inside the shift and overlaps no other hands-on interval of that actor.

**Stress content.** Same attempts, no restock. The log is legal. At least one `miss` records the short-drug omission. That patient's comparison stays false, so `release_bed` is illegal and the bed stays occupied. Attempt 5 or attempt 6, or both, is `refuse_entry` with `reason` = `no_bed`. No below-zero dispense appears.

**Illegal content.** The four planted events in section 6, each left unapplied, plus whatever legal setup events they need. Later lines are judged against the unchanged state.

`invariants.md`, when written, matches section 5 one for one and names one minimal failing fixture per invariant. Each fixture is the shortest file that makes that invariant fire, on a legal opening except the INV-23 fixture, which is a bad opening. Every id below needs exactly one fixture:

`INV-01`, `INV-02`, `INV-03`, `INV-04`, `INV-05`, `INV-06`, `INV-07`, `INV-08`, `INV-09`, `INV-10`, `INV-11`, `INV-12`, `INV-13`, `INV-14`, `INV-15`, `INV-16`, `INV-17`, `INV-18`, `INV-19`, `INV-20`, `INV-21`, `INV-22`, `INV-23`, `INV-24`, `INV-25`, `INV-26`, `INV-27`, `INV-28`, `INV-29`, `INV-30`, `INV-31`, `INV-32`.

Paths: `fixtures/INV-01.jsonl` through `fixtures/INV-32.jsonl`, except `fixtures/INV-23-opening.json`. The INV-16 fixture is a otherwise legal `dispense` that also carries `"total_delta": -1`.

## 8. Open choices made

| topic | choice |
| --- | --- |
| Durations | `verify` 10, `dispense` 5, `administer` 15, `waste_shelf` 5, `waste_bedside` 5, `return` 5. Every other legal type is 0. |
| Waste | Two types only. `waste` is illegal. |
| Names | Allergy event is `override`. Refusal event is `refuse_entry`. |
| Discharge scope | Only the prescriber may `release_bed` and `close_episode`. |
| Hold | Pharmacist only, and only from `pending_verify`. A verified order cannot be held. No resume event exists. |
| Discontinue | Pharmacist only from `pending_verify`. Prescriber from `pending_verify`, `verified`, or `held`. |
| Other scopes | Pharmacist: `verify`, `dispense`, `return`, `waste_shelf`, `restock`. Nurse: `administer`, `waste_bedside`, `miss`. Observe: prescriber or nurse. |
| Failed verify | Author writes `hold` or `discontinue`. The checker writes nothing. |
| Override | Per `order_id`, one applied event, does not expire, waives only INV-11. |
| Duplicate | Any other standing verified order in the same group blocks `verify`. The time window is ignored. `discontinued` clears the block. |
| Dose versus qty | `dose` is a positive integer. Ceiling is an inclusive upper bound. Pools move in units. `dose` is not a pool delta. |
| Allergy | Nonempty exact `allergen_keys` intersection. No class hierarchy. |
| Baseline | Stored, immutable, gates nothing. |
| Late | `t > due_t` is legal and sets `late`. It still counts as the slot's administration. |
| Slot again | A new `dose_id` is legal only when every earlier dose for the slot is `wasted` or `returned`. |
| Episodes | At most one episode record per `patient_id` per log. |
| Refusal | Illegal when a bed is free and `problem` is nonempty. `no_bed` outranks `no_need` when both could apply. |
| Restock | Schedule lives in `opening.json`. Any unused subset is invariant-legal. Normal must apply every entry. Stress must apply none. |
| Short drug | Derived: Normal dispense count &gt; opening qty. Not a separate opening flag. |
| Predicate | One stored comparison, `slots_met_and_stable eq true`, formula in section 2, count ≥ 1. No non-medication exit. |
| Trace versus grammar | Section 4 rows are the required totals. Unit events are qty 1. Dispense 6 and administer 4 are nets. |
| Zero versus hands-on | Zero-duration events never overlap anything, including a hands-on interval that covers their `t`. |
| Rejected events | No time, no quantity, not referable. They do not update `max_accepted_t`. |
| Tie at equal `t` | Earlier file order is already applied state. |
| Documentary fields | The seven names in INV-16 fail INV-16. Other extra fields fail INV-24. |
| Annotation | `expect_reject` is stripped before checks. |
| Rejection log | `rejections.jsonl` beside the events file. |
| Schema | Blank lines, comments, floats, duplicate keys, and unknown types fail INV-24. |
| Roster | The four bed ids and four actor ids are fixed. Events do not name a stock id. |
| `shift_change` | Any one roster actor, only at `t=720`, and it blocks every later event. It starts no second crew. |
| Gap | Clinical-on-episode events are illegal while the episode is `bed_released`. Another patient's `admit` onto the freed bed is legal. |
| Miss | At most one per slot. Moves nothing. Does not block a later administer. Does not satisfy the exit count. |
| Checks at administer | Patient, drug, dose, route, slot, live order, bedside custody. Allergy is not re-checked. |
| Co-location | One stock, one unit. Custody is shelf versus bedside, not a travel time. |
| Staffed-minute | Not a resource. No balance exists. |
| Checker | `check.py` is specified here and is not written yet. |
