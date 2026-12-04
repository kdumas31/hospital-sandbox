# Synthetic Single-Hospital Model — First Principles

## 0. Verdict

Build it, small, as a replayable state model of one synthetic hospital. The thing worth having is an event log plus a checker that can fail a day of care. Plain files. One unit. One pharmacy stock. No interface.

Stop if a front end, a second department, or a second hospital appears before that checker has passed a coherent day and rejected an impossible one. A model that cannot fail is a toy with extra files. A diagram of the same ideas is cheaper and no weaker.

The practice should treat the model as a test oracle for operational claims. A log in which the same arrival attempts, minus restock, keep a bed occupied and refuse a later arrival is evidence. A picture of a hospital is not.

## 1. Why a hospital exists

A living body keeps a few variables inside narrow ranges: oxygenation, perfusion, volume, temperature, glucose, and enough consciousness to protect the airway. It does this with its own organs.

Those ranges sometimes fail faster than the body can restore them. Separately, some warranted interventions — major surgery, a high-risk delivery — deliberately suspend the body's ability to self-maintain for a bounded time. In both cases an outside agent has to watch and correct, continuously, or the person dies or is permanently damaged.

The corrections that matter here need skilled people, drugs, blood, sterile procedure, devices, and overnight presence. Those inputs are scarce and some are dangerous. They cannot sit in every home or in a clinic that closes. They also have to land on one body, in sequence, inside a window. Delay is a mechanism of harm, not a service-quality issue. Splitting the body, the skill, and the material across sites reintroduces the delay physiology will not absorb.

So the body, the people who can act, and the material they act with are brought to one place for the duration of the failure or the planned interruption, then released. That time-bounded concentration is a hospital.

Buildings, departments, records systems, and bills are ways of running the concentration, or rules imposed on it after it exists. They are not why it exists. Regulatory duties — licensure, narcotic control, a legal record of what was done — attach because hazardous capacity was concentrated. Starting from those duties produces a compliance machine that can satisfy an audit and still miss the window.

The hospital does not produce "health" in general. Prevention, chronic disease management, and social support are adjacent systems. Pulling them into the definition makes the object unbounded. Birth and elective surgery stay inside it: they are planned, time-bounded suspensions of self-maintenance that use the same concentration.

### Inputs

- Bodies that cannot currently self-maintain, or that will be unable to during a planned intervention.
- Actors with finite hours and limited authority to decide or to touch the body.
- Physical resources: drugs, blood, devices, oxygen, a staffed place. Finite, sometimes expiring, sometimes hazardous.
- A shared clock.
- Identity of the body, plus the current belief about it, the intents already committed, and what has already been done. Without that record the physical inputs cannot be applied safely a second time.
- Constraints on who may act: scope of practice. Consent, and the emergency exception to consent, are deferred out of v1. They are not events, fields, or gates in this version. Payment is an external gate, not an input to physiology.

### Transformations

- Choose who enters the concentration, and who is refused or delayed because there is no staffed place or no qualifying need.
- Assign a place and a watch interval.
- Form an intent from the current belief.
- Move a resource from storage into custody at the body, then apply it, or send it back.
- Measure what the body did in response.
- Repeat until the body can leave for a lower level of watch, must go elsewhere, or dies.
- Restore stock before it runs out, and end the shift. If the stock was not restored, a body that cannot leave keeps the place, and a later arrival is refused.

### Constraints

- Conservation. One body occupies one place. For each drug, shelf quantity and bedside quantity obey the coupled equations in section 3. Dispense and return move quantity between those locations. Administer and waste destroy quantity in the location that currently holds it. Staff time is not a countable stock. Creating quantity or occupancy by documentation is a broken model.
- Co-location and custody. Patient, actor, and resource have to line up in time and place. A dose on a pharmacy shelf is not at the bedside.
- Irreversibility and timing. Some acts cannot be undone. Some are useless or harmful if late or repeated.
- Incomplete knowledge. Action happens on the belief held at that minute. Later results do not rewrite what was known then.
- External rules. Law and licensure bound action. Reimbursement bounds what is sustainable. It does not change the physiology loop, and it is not part of the core.

### Outputs

- A disposition for each body: left able to self-maintain under less watch, transferred, or dead.
- Remaining capacity: open places, shelf and bedside quantities, and the gaps left in each actor's shift.
- A history that can be replayed: who it was, what was believed, what was intended, what was applied, what was then observed.
- Harm and delay, as real events. They consume the same beds, stock, and hands-on intervals as successful care. Hiding them forces the books to balance by fiction.

## 2. Why build a synthetic model of one hospital, and the goal of having one

Isolated tools answer a question inside one function. A static diagram freezes a moment and cannot be contradicted by running it. A slide asserts that pharmacy affects throughput. None of these can conserve a bed, a vial, and a patient across the same hour, or refuse an act that breaks those books.

A single-hospital model is a state you can step. An order, a dispense, a dose given, a missed dose, a discharge, and a refused admission are transitions on one shared state. If a medication failure does not move the bed or the front door, the claimed coupling is verbal. If an impossible act becomes the new state, the model is decorative.

What makes it useful: claims about flow, delay, stock, and staffing become scenarios with a pass or a fail. Later software can be checked against the same oracle. Scenarios stay internally consistent without anyone importing a real chart.

What makes it a toy: entities that do not change one another; a visual layer in front of unenforced state; realism scored by how many EHR fields were copied; every department present while one closed loop has never balanced; a demo that always succeeds and must then be defended to a client.

**Primary goal:** one inspectable synthetic hospital-day, replayed from an append-only log, conserves patient identity, bed occupancy, and drug quantities under the coupled shelf and bedside equations, keeps each actor's hands-on intervals inside one shift and non-overlapping, and a script rejects a wrong-patient dose, an overdraw of stock, a double-booked bed, a second administration of the same schedule slot, and a close that leaves a bed occupied.

**Failure test.** It has failed if the checker accepts any of those impossible acts, if two replays of the same log disagree, or if withholding restock, on the same arrival attempts as the restocked day, leaves bed occupancy and the next arrival unchanged. It has also failed if a person must interpret a screen to know which of those happened. The files and the script are the result.

All patients, names, times, and counts are invented. Public drug-label facts may supply dose limits. A file derived from a real hospital extract is a failed v1 even if someone calls it de-identified. Destroy it and rewrite from the schema.

## 3. First-principles anatomy of a single hospital

Any department is a parameterization of the same objects: which places, which actors, which resource types, which order classes. A department that needs a new kind of object means the core is wrong. Add the object to the core, or refuse the department. Do not bolt on a side state machine.

### Physical primitives

**Patient identity.** A stable id for one body. Load-bearing because every intent, custody change, and act binds to a specific body. If it is missing, wrong-patient harm cannot be represented; actions are merely untargeted.

**Clock.** A single monotonic time base for arrivals, expirations, shifts, drug timing, and delay. Hands-on acts occupy a half-open interval on this clock, `[t, t+duration_min)`, with `duration_min` an integer number of minutes. A zero-duration event occupies nothing. If the clock is missing, late and repeated are inexpressible, and a delay looks like ordinary care.

**Place.** A slot with occupancy of one and a type (bed, bay, procedure room). The hospital's scarce product is time in a staffed place plus intervention. If place is missing, admission, transfer, discharge, and refusal have no physical meaning, and capacity is a label.

**Resource.** A countable thing with a quantity and a custody location: bulk drug on the pharmacy shelf, a dispensed dose at a bedside, a blood unit, a device. Staff time is not a resource. There is no staffed-minute stock. Dispense and return move drug quantity between shelf and bedside. Administer and waste destroy drug quantity in the location that currently holds it. If resource is missing, stockouts and substitutions cannot happen and every intent succeeds. If custody location is missing, a transfer looks like administration, and a dose that left the shelf and never reached the patient is invisible.

**Actor.** A person or role with a scope and a finite on-duty window. Prescribing, verifying, dispensing, administering, and discharging are different scopes. Discharging is the scope that may `release_bed` and `close_episode`. A hands-on act occupies `[t, t+duration_min)` inside that actor's window and does not overlap another hands-on interval of the same actor. If the actor is missing, every act is anonymous and fully staffed, so authority errors and labor collisions cannot occur.

### Informational primitives

**Episode.** The bounded reason this body is inside the concentration, with an entry condition and an exit condition. Identity persists across episodes; in v1 a body has one open episode. At open, the episode stores one exit predicate: a single comparison of one named field in replayed state against one operator and one value. The predicate is fixed at open. No later event rewrites it. If the episode is missing, length of stay has no denominator and discharge has no criterion, so bodies never leave for a reason. If the predicate is a narrative judgment, the close is not executable.

**Clinical state.** The time-stamped belief sufficient to justify or withhold action: problems, allergies, a few measurements, what is already in flight. This is not a physiology engine. If it is missing, intents have no indication, and an appropriate act cannot be distinguished from noise. If it is replaced by a body simulator, the project has changed into a different and larger one.

**Order.** An intent by an authorized actor: apply this intervention to this patient, by this route or method, with a start and a stop. A medication order also names the schedule slots it will occupy. Intent is not the act. If the order is missing, deciding and doing collapse, and held, unverified, or discontinued plans cannot be represented. That gap is where most delay and a large share of harm live.

**Dose.** A `dose_id` bound immutably to one `(order_id, patient_id)` and to one schedule slot. It is created when dispense transfers a unit to that patient's bedside. It ends in exactly one terminal state: `administered`, `wasted`, or `returned`. Wasted and returned do not count as administered. A second administered unit for the same slot is rejected. If the dose is missing, a repeated administration of the same slot cannot be rejected, and bedside custody cannot be tied to a body.

**Action.** The event where an actor, a patient, a place, an interval, and usually a resource and an order meet. `duration_min > 0` only for hands-on acts: verify, dispense, administer, and, in v1, waste and return. `duration_min` is 0 for observe, refuse, restock, shift_change, order, admit, allergy_override, hold, discontinue, miss, release_bed, and close_episode. A zero-duration interval is empty and collides with nothing. If action is missing, the model is a plan. Nobody was treated, so nothing downstream is real.

**Observation.** A measurement or a recorded omission at a time: a vital, a stated effect, "not given," an adverse effect. Observations update clinical state. They do not rewrite the belief that was current when the earlier order was written. If observation is missing, the loop cannot legally stop, escalate, or discharge on evidence.

**Ledger.** An append-only history of actions and observations. Current state is a pure function of the opening balance plus the events the checker applied. A rejected event is left unapplied. The rejection is logged beside state, and later events are judged against that unchanged state. If the ledger is missing, only a snapshot remains, and a harm or a delay cannot be explained. If current state can be edited beside the ledger, the books will drift and the checker is theater.

**Invariant.** A rule that accepts or rejects a proposed event before it joins the applied ledger. Physics and the minimum safety rules live here: one body per place, the coupled conservation equations, actor on duty and in scope, hands-on intervals contained and non-overlapping, identity immutable, time monotonic, no dispense and no administration without a live verified order where an order is required. `check.py` is reject-and-continue: it logs the rejection beside state and keeps reading. If invariants are missing, contradictory files still look like a hospital, and the model cannot fail.

### The only flows

1. **Entry or refusal.** Identify the body, open an episode, store that episode's exit predicate, assign a place. No open place or no qualifying need yields a refusal or a wait, recorded as an event. Silent success is illegal. Arrivals are events. They are not part of the opening balance.
2. **Intent.** An actor in scope reads clinical state and writes an order bound to patient, episode, and time. Writing an order has `duration_min` 0.
3. **Custody.** Dispense transfers quantity from shelf to bedside and creates a `dose_id` bound to `(order_id, patient_id)` and one schedule slot. Return transfers that quantity from bedside back to shelf and sets the dose to `returned`. Neither transfer destroys quantity. Shelf waste destroys shelf quantity. Bedside waste destroys bedside quantity and sets the dose to `wasted`. Administration destroys bedside quantity and sets the dose to `administered`. A transfer that also cuts the hospital total is a broken invariant. A destruction recorded as a transfer is a broken invariant.
4. **Application.** An actor administers to that patient, in that place, on a hands-on interval, against a live verified order and a `dose_id` that is in bedside custody and bound to that patient and that slot. One slot accepts one administered unit.
5. **Feedback.** An observation updates clinical state. State may spawn, change, or stop orders. The exit predicate reads this state. It does not get a separate story.
6. **Exit.** Every `dose_id` for the episode is already terminal, so bedside quantity for that patient is zero. The stored comparison is already true on replayed state. Then `release_bed`. Then `close_episode`. No clinical act on that episode sits between those two events: no order, verify, dispense, administer, waste, return, or observation. `release_bed` frees the place and does not close the episode. `close_episode` is legal only when custody is resolved, the bed is already released, and the one stored comparison holds. Another body's entry may take the freed place. A clinical act on the departing episode may not.
7. **Replenishment.** Restock is a duration-0 supply event that adds quantity to the shelf. In the scenarios it is present only on the Normal day. `shift_change` is a duration-0 marker at the end of the single shift. It starts no second crew in v1. Without restock, the hospital loop starves the patient loop.

A queue is not a primitive. It is the set of live orders waiting on a finite actor or a missing resource, ordered by the clock. A care team is the set of actors bound to an episode. A pathway is a macro that emits ordinary orders. None of these gets its own state machine.

### Conservation

Per drug, with every term a non-negative total over the applied log:

```text
shelf   = opening + restock - dispense + return - shelf_waste
bedside = dispense - administer - bedside_waste - return
shelf + bedside = opening + restock - administer - shelf_waste - bedside_waste
```

Dispense and return cancel out of the hospital total because they are transfers. Administer, shelf waste, and bedside waste remain because they destroy quantity where it sits. The same identities hold after every applied event, not only at the end of the day. Shelf cannot go negative. Bedside cannot go negative.

Hand trace for one drug. These numbers are a proof of the equations, not a clinical scenario.

| step | shelf | bedside | total |
| --- | ---: | ---: | ---: |
| opening | 10 | 0 | 10 |
| restock 4 | 14 | 0 | 14 |
| dispense 6 | 8 | 6 | 14 |
| administer 4 | 8 | 2 | 10 |
| bedside_waste 1 | 8 | 1 | 9 |
| return 1 | 9 | 0 | 9 |
| shelf_waste 2 | 7 | 0 | 7 |

Closed form from the same totals: shelf = 10 + 4 − 6 + 1 − 2 = 7. Bedside = 6 − 4 − 1 − 1 = 0. Hospital = 10 + 4 − 4 − 2 − 1 = 7. After the two transfers, the total is unchanged. Each destruction cuts the total by the amount destroyed in that location.

Coupling law, used as the constitution: a consuming action names one patient, one open episode, one actor in scope and on duty, one half-open interval contained in that actor's shift and free of that actor's other hands-on intervals, one place, and, when a drug unit is involved, one `dose_id` in the required custody. Dispense and administer each name one live verified order. An observation is the only writer of clinical state after time zero. `release_bed` does not close the episode. `close_episode` is legal only when custody is resolved, the bed is released, and the episode's stored comparison is true. Entry fails closed when no place is free.

## 4. Where pharmacy fits

For a large share of inpatients the intervention that moves physiology is a drug. The drug is a high-harm resource stored away from the body, under rules that stop the prescriber from also being the person who releases it. Pharmacy is the control function in the gap between intent and application. It is not a side system, and it is not the whole loop.

The coupling, in order:

- A medication order is an intent. It does not move stock and does not treat anyone. It names the schedule slots.
- Verification is a pharmacist action with `duration_min > 0`: scope, plus the checker rules below, against clinical state. Verification is not dispensing. An automatic pass that ignores the pharmacist's occupied interval deletes pharmacy labor from the hospital.
- The executable checks on verify are allergy, dose ceiling, and therapeutic duplicate. Allergy fails verification unless an `allergy_override` for that order and that patient is already in the log. That override is allergy-only. It does not license a dose above the ceiling or a therapeutic duplicate. Dose ceiling compares the ordered amount to the limit on the formulary item. Therapeutic duplicate fails the later verify when the other item of a marked pair already has a live verified order for the same patient.
- A failed verification is recorded as `hold` or `discontinue` with a reason. Both have `duration_min` 0. There is no `reject_verify` event. A `verify` event that breaks allergy, dose ceiling, or duplicate is an illegal event: the checker leaves it unapplied and logs the rejection beside state.
- An order is live when it is verified, not held, not discontinued, and the acting timestamp falls inside its start and stop. Dispense is gated on a live verified order for that patient and that drug. So is administer. The old "high-alert must be verified" rule is this gate. High-alert is not a separate flag, list, or event.
- Dispense transfers quantity from shelf to bedside and binds a new `dose_id` to that order, that patient, and one slot of that order. It occupies the pharmacist. Shelf cannot go negative.
- Administration is a different scope, typically nursing, and a different hands-on interval. The dose in bedside custody meets the patient named on the `dose_id`, against an order that is still live. Patient, drug, dose, route, and slot are invariants. The act destroys bedside quantity and sets the dose to `administered`. A second administered unit for that slot is rejected. An administer timestamp after the slot's due time is late, and it is still that slot's one administration.
- Effect, omission, and adverse effect are observations with `duration_min` 0. They update clinical state and may stop or create orders. A miss is the recorded omission for a slot. It moves no quantity.
- Waste destroys quantity where it sits and, for a dispensed dose, sets that `dose_id` to `wasted`. Return transfers bedside quantity back to the shelf and sets that `dose_id` to `returned`. In v1 both are hands-on, so `duration_min > 0`. Drop them and the coupled equations are false by the end of the day.
- A stockout blocks dispense. The dose is then missed or late. Clinical state misses the stored comparison. `release_bed` does not happen. The place stays occupied. A later entry is refused. That chain is the coupling. A pharmacy model that ends at "dispensed" hides the only consequence that reaches the hospital.

Pharmacy owns the drug ledger, the verification gate, and preparation. It does not own the decision to treat, the act on the body, the place, or the exit. Giving pharmacy those writes collapses the hospital into one department.

The same intent → custody → action → observation pattern covers oxygen, blood, a procedure, and a lab assay. Lab is an action whose observation is a result with a delay. It needs no new primitive. Medication looks special because the resource is regulated and stored apart from the bedside, so a distinct actor sits in the gap. That specialization emerges. It is not a second core.

Formulary policy, purchasing contracts, and prior authorization are replenishment policy and payment gates. v1 carries a simple restock and nothing else. Controlled-substance witnessing and diversion detection stay out. One controlled drug under the coupled equations is enough to prove the books. Waste is one event by one actor, destroying quantity in the location that holds it.

## 5. v1 irreducible foundation vs. later expansion

v1 is one invented hospital, one med-surg unit, one pharmacy stock location, one 12-hour shift, one day, plain files, state derived only by replay. `check.py` is specified here. It is not written yet.

Med-surg plus pharmacy is the smallest slice that still forces the full chain: enter, place, order, verify, dispense, give, observe, leave or stay, and face the next arrival with finite beds. An emergency department alone collapses medication to a few single doses. An operating room alone hides the order-to-restock drug loop. Pharmacy alone has no body and no bed, so the coupling law cannot fail. The choice is reversible. If the first claim that actually matters is door-to-drug at arrival, swap the place type before writing scenarios, and still run one place type. Evidence for the swap is a concrete scenario the med-surg slice cannot express. Vague preference for the ED is not evidence.

Staff time is not a stocked resource. The four actors share one 12-hour window and are on duty for all of it. Hands-on intervals sit inside that window and do not overlap for that actor. Zero-duration events do not occupy the actor. There is no second shift and no staffed-minute ledger. If a hand replay of the day is too long to audit, shrink patients or drugs. Do not replace the interval rule with a different labor model.

### In v1

- Four beds and six synthetic patients. Peak simultaneous occupancy is at most four because there are four beds. Normal is staggered so that peak stays at or below four and a bed is free in time for the later arrivals. Stress keeps one bed held long enough to refuse arrival 5 or 6. Walkable on paper. If a hand replay of the day is too long to audit, the slice is too big.
- Actors: one prescriber, one pharmacist, two nurses. One 12-hour shift. All four are on duty from the start of the window until `shift_change`. The two nurses are two actors; their hands-on intervals may share clock time. The pharmacist's verify, dispense, waste, and return intervals may not overlap one another. Scopes stay distinct.
- The shift window is `[shift_start, shift_end)`, twelve hours. Every hands-on interval is contained in that window. Every zero-duration event except `shift_change` has its timestamp inside that window. `shift_change` is the duration-0 marker at `shift_end`. It is not a hands-on act and it does not open another shift.
- A formulary with no fixed count. It must include an allergy trap, a duplicate-therapy pair, one item whose opening on-hand is below the quantity the day's filled slots will dispense, and one drug that trips the dose-ceiling check. No separate high-alert class. Oral solids and a few premixed injectables. Local ids (`drug.vancomycin`, `bed.ms.03`). Shrink the catalog only if a hand replay is still too long to audit after patients and extra drugs are cut. Keep the four inclusions unless the day is still too long with them.
- Opening state is the t=0 hospital: four empty beds, shelf quantities, the four actors, and the shift window. No arrivals, no occupied bed, no open episode. Problem, allergies, and the exit predicate arrive on the arrival that opens the episode. Later clinical changes arrive only as observations. No lab department. No body simulator.
- Events and durations:
  - `duration_min > 0`: verify, dispense, administer, waste, return.
  - `duration_min = 0`: admit, refuse, order, allergy_override, hold, discontinue, miss, observe, release_bed, close_episode, restock, shift_change.
- Invariants, executable, each citing the event id on failure. `invariants.md` matches the script one for one and names one minimal failing fixture per invariant.
  - Identity immutable. `dose_id`'s order, patient, and slot are immutable. Time monotonic. One open episode per patient.
  - One patient per bed. A second occupancy of a held bed is rejected.
  - Actor on duty and in scope. Each hands-on interval lies inside the shift window and does not overlap another hands-on interval of that actor. `duration_min` obeys the split above.
  - Dispense and administer each require a live verified order for that patient and that drug. High-alert adds no further gate.
  - Verify is rejected on an allergy match unless `allergy_override` for that order and patient is already applied. The override covers allergy only.
  - Verify is rejected when the ordered amount is above the formulary dose ceiling, and when the other item of a duplicate-therapy pair is already live and verified for that patient.
  - The legal record of a failed check is `hold` or `discontinue` with a reason. A `reject_verify` event is illegal because it is not an event type.
  - No dispense or shelf waste that drives shelf below zero. No administer, bedside waste, or return that drives bedside below zero.
  - After every applied event, per drug, the three conservation equations hold.
  - Each `dose_id` binds one `(order_id, patient_id)` and one schedule slot, and ends in `administered`, `wasted`, or `returned`. A second administered unit for the same slot is rejected. Administer to any patient other than that `dose_id`'s patient is rejected.
  - `release_bed` and `close_episode` are distinct. `close_episode` is rejected while the bed is held, while any `dose_id` for the episode is non-terminal, or while the stored comparison is false. A clinical act on that episode between `release_bed` and `close_episode` is rejected.
- Checker mechanics. `check.py` replays a log from the opening balance. A rejected event is left unapplied. The rejection is logged beside state, not written into the ledger and not folded into clinical state. Later events are judged against the unchanged state. The script prints pass or fail per invariant with the offending event id. Two replays of the same log agree on the applied state and on the rejections.
- Layout:

```text
hospital/
  opening.json
  formulary.json
  events.jsonl
  invariants.md
  check.py
  scenarios/
    normal.jsonl
    stress.jsonl
    illegal.jsonl
  fixtures/
```

`opening.json` is t=0 only. `invariants.md` points at one file in `fixtures/` per invariant, the shortest log that makes that invariant fire. Current state is computed, never stored as an authority. No database server, no containers, no accounts. Python is the v1 language because a single script replays and a person can read it.

The v1 ledger is ground truth. A stale MAR or a missed scan is a later experiment that hides part of this ledger from an actor. Starting with a broken record means the checker has nothing true to judge against.

### Out of v1

- Consent, and the emergency exception to consent.
- 3D, floor plans, AR, and any visual twin.
- A web app, inbox, or CPOE screen. A throwaway print of state is allowed only after the three scenarios pass, and it is not a deliverable.
- Second place types: ED, OR, ICU, imaging, infusion.
- A second shift, and any staffed-minute stock.
- A high-alert gate distinct from "dispense and administer require a live verified order."
- A `reject_verify` event.
- Billing, coding, prior auth, contracts, charging.
- HL7, FHIR servers, barcode hardware, user accounts, cloud.
- Compounding, clean rooms, IV admixture workflows.
- Order sets, clinical pathways, and decision support past allergy, dose ceiling, and duplicate therapy.
- Full terminologies. A later map to public drug identifiers is allowed once local ids are stable.
- A second hospital, a central pharmacy, a health system, forecasting, and machine learning.
- Witness workflows, diversion analytics, and consultation services.

### How expansion is allowed

v1 is proven only when the three scenarios in the next section pass. After that, a new department may be added as new places, actors, resource types, and order classes on the same event types. A proposed primitive is a stop: fix the core, or reject the addition. Do not ship the addition beside an exception.

A second hospital is a second opening balance and a second log under the same schema, with non-colliding ids. Transfer is a paired event: close the episode and release the place in A, open an episode and take a place in B, one body throughout. That pair is legal only after each hospital's checker already passes alone. A shared central pharmacy waits until a specific scenario requires stock that exists only at the other site. Until then it is a second system disguised as architecture.

## 6. Phase 1 action list

Each step blocks the next. A failed check stops the project or shrinks it. It does not open a redesign discussion that adds scope. The only backward move is the one in Step 7.

**1. Write the constitution.**
Deliverable: a short spec listing the primitives, the legal event types, the duration rule, the coupled conservation equations, the hand-worked numeric trace in section 3 (same events, same totals, shelf 7, bedside 0, hospital 7), the `dose_id` and schedule-slot rules, the exit predicate, and every invariant, including which events transfer quantity and which destroy it.
Kill check: a second reader proposes one transition and the spec cannot classify it as legal or illegal. If the answer is "it depends" and the spec does not name the missing field, the spec is not done. If the trace's shelf, bedside, and hospital total disagree, the spec is not done. No code in this step.

**2. Write the opening state from nothing.**
Deliverable: `opening.json` and `formulary.json`. Opening is strictly t=0: four empty beds, shelf quantities, the four actors, and one 12-hour shift. No arrivals, no open episodes, no occupied beds. The formulary carries the four inclusions in section 5 and no fixed drug count. One item's opening on-hand is below what the day's filled slots will dispense. Patient identity, problem, allergies, arrival time, and the single exit comparison ride on the arrival attempt that opens the episode.
Kill check: any fact that needs a resource class excluded from v1 (chemo, dialysis, an operation, a real MRN, a real unit's census). Delete the case or the file. Kill if `opening.json` contains an arrival or an occupied bed. Also kill if a patient can leave without a medication event and without a defined non-medication reason already in the spec — those patients do not test the loop. Shrink until every remaining case is explainable from the constitution and a hand replay of the day is short enough to audit.

**3. Implement replay.**
Deliverable: `events.jsonl` and `check.py` such that current state is only the replay of opening plus the applied log. Events carry `duration_min`. Include admit through `release_bed` and `close_episode` for one patient as a smoke log, with verify and dispense on a live verified order. `check.py` is still the reject-and-continue script specified here; this step only has to replay.
Kill check: two replays differ, or any tool can change a bed, a quantity, a dose state, or a clinical fact without appending an event. If state cannot be rebuilt from the log, stop. Do not add invariants yet beyond "the file parses and replays."

**4. Encode the invariants.**
Deliverable: `check.py` prints pass or fail per invariant with the offending event id, leaves each rejected event unapplied, logs that rejection beside state, and judges later events against the unchanged state. `invariants.md` matches the script one for one and names one minimal failing fixture per invariant. Those fixtures live under `fixtures/`.
Kill check, both directions: a hand-written log that double-books a bed, overdraws stock, gives a drug to the wrong patient, administers a second unit for the same slot, or runs `close_episode` with the bed held must fail. The smoke log from step 3, once legal, must pass. A checker that only passes, or only fails, is not a checker. A fixture set that skips an invariant is not done.

**5. Run three scenarios and save them.**
Deliverable: `scenarios/normal.jsonl`, `scenarios/stress.jsonl`, `scenarios/illegal.jsonl`, plus the checker's output for each. Normal and Stress use the same `opening.json` and the same six arrival attempts: same patient, same time, same problem, allergies, and exit predicate. The single perturbation is supply-side. Restock is present only in Normal. Consequence events after the supply diverges may differ. The arrival attempts do not. Staffing, shift, formulary, and demand do not.

- Normal: restock is present and brings the short item up to cover the day. Stays are staggered so peak occupancy stays at or below four and all six attempts admit. Order, verify, dispense, and administer on the slot. An observation makes the stored comparison true. Custody is terminal. `release_bed`, then `close_episode`, with no clinical act between them. The three equations hold. Every hands-on interval sits inside the shift and overlaps no other hands-on interval of that actor.
- Stress: the same attempts, no restock. This log is legal; the checker accepts it. At least one dose is missed or late because the short item never covers the day. At least one patient therefore fails the stored comparison and the bed stays held. Arrival attempt 5 or 6 is recorded as `refuse` because no place is free. A below-zero dispense does not belong in this file.
- Illegal: wrong-patient administration, dispense that would drive shelf below zero, a double-booked bed, and `close_episode` while the bed is still held. Each is rejected and left unapplied. The rejection is logged beside state. Later events are judged against the unchanged state.

Kill check: if Stress does not hold a bed and does not refuse arrival 5 or 6, pharmacy is uncoupled and the model is a toy. Stop and fix the chain. Do not add a department to make it look coupled. If an illegal event is blocked only by a person's reading of the files, and `check.py` applies it, the step fails.

**6. Write the gap list and touch nothing else.**
Deliverable: one page. Each thing the three scenarios could not express is mapped either to an existing primitive (new place, actor, resource, or order class) or marked as a true missing primitive. Each line ends in one decision: fix the core, add a parameterization later, or ignore on purpose.
Kill check: any line that proposes a lab module, a billing flow, a UI, or a 3D view without naming an invariant that is currently false. That line is scope, not a gap. Remove it.

**7. Go or no-go, in writing.**
Deliverable: a short decision kept next to the scenario output.
Go only if steps 3–5 passed and step 6 named no missing primitive. The only legal next build is one parameterization on the same core — a second place type, or a lab result as a delayed observation — chosen from the gap list.
If step 6 names one missing core primitive because an invariant is false or cannot be expressed, loop to Step 1 and re-run Steps 1–5 with that primitive in the core. That is the only legal return to Step 1. Do not open a second loop for taste, realism, or a department.
No-go, or shrink, if Stress did not hold a bed and refuse arrival 5 or 6, if the checker is flaky, or if explaining the day takes longer than replaying it. A day that is merely too large shrinks. It does not loop back to Step 1. The allowed shrinks are fewer patients or fewer drugs. Keep the four formulary inclusions unless the day is still too long to audit with them. A second hospital, a visual layer, a second shift, a staffed-minute ledger, and a client demo are not allowed moves.

## Changes from V2

1. **Conservation.** The single on-hand formula is gone. Coupled shelf, bedside, and hospital equations, with dispense and return as transfers and administer and waste as destruction in the holding location, are in §1 Constraints, §3 Conservation (including the hand trace that ends at shelf 7, bedside 0, total 7), §4, §5 invariants, and §6 Step 1.
2. **Sizing.** Eight beds and a formulary of about twenty are gone. v1 is four beds, six patients, one 12-hour shift, one prescriber, one pharmacist, two nurses on duty the whole window. Normal is staggered so peak occupancy stays at or below four. Stress refuses arrival 5 or 6. The formulary keeps the allergy trap, the duplicate-therapy pair, one item below the day's demand, and one dose-ceiling drug, with no numeric cap. Landed in §5 and §6 Steps 2, 5, and 7.
3. **Time.** Staffed-minute is removed from Resource. Hands-on work is a half-open interval `[t, t+duration_min)` inside the shift, with no overlap per actor. Nonzero duration is only verify, dispense, administer, and hands-on waste and return. Observe, refuse, restock, shift_change, and order stay at duration 0, as do the other non-hands-on events. `shift_change` is the duration-0 end marker and starts no second crew. Landed in §1 Outputs, §3 Clock, Actor, Action, and flow 7, §5, and §6 Steps 3 and 5. The open question about replacing minutes with a concurrency cap is closed.
4. **`dose_id` and schedule slots.** A dose is tied immutably to `(order_id, patient_id)` and one schedule slot, with terminal state in `{administered, wasted, returned}`. A second administered unit for that slot is rejected. Landed in §3 Dose and flow 4, §4, and §5 invariants.
5. **Pharmacy gates and exit split.** Dispense, not only administer, requires a live verified order. That same gate replaces a separate high-alert rule. Allergy has an allergy-only override event. Dose ceiling and therapeutic duplicate are executable verify checks. A failed verification is `hold` or `discontinue` with a reason; `reject_verify` is not an event. `release_bed` and `close_episode` are split, with no clinical act on that episode between them. `close_episode` requires resolved custody, a released bed, and the one comparison stored on the episode. Landed in §3 Episode, flows 6 and the coupling law, §4, §5, and §6 Step 5.
6. **Counterfactual.** `opening.json` is t=0 only and contains no arrivals. Normal and Stress share the same six arrival attempts. The only perturbation is restock, present only in Normal. `scenarios/stockout.jsonl` is now `scenarios/stress.jsonl`. Landed in §0, §2 Failure test, §3 flow 1 and flow 7, §5, and §6 Steps 2 and 5.
7. **Checker.** `check.py` is specified and not yet written. It is reject-and-continue: the rejected event is unapplied, the rejection sits beside state, and later events see the unchanged state. `illegal.jsonl` adds a double-booked bed to wrong-patient administration, dispense below zero, and close while the bed is held. `invariants.md` requires one minimal failing fixture per invariant, under `fixtures/`. Landed in §3 Ledger and Invariant, §5, and §6 Steps 4 and 5.
8. **Scope of the loop, and what stays out.** Section 1 is not expanded into standby, surveillance, or isolation. Consent and its emergency exception are stated as deferred in §1 Inputs and §5 Out of v1. Step 7 may return to Step 1 only when Step 6 names one missing core primitive because an invariant is false or inexpressible; that re-runs Steps 1–5. A day that is only too large still shrinks. Landed in §1, §5 Out of v1, and §6 Step 7.
