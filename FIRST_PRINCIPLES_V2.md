# Synthetic Single-Hospital Model — First Principles

## 0. Verdict

Build it, small, as a replayable state model of one synthetic hospital. The thing worth having is an event log plus a checker that can fail a day of care. Plain files. One unit. One pharmacy stock. No interface.

Stop if a front end, a second department, or a second hospital appears before that checker has passed a coherent day and rejected an impossible one. A model that cannot fail is a toy with extra files. A diagram of the same ideas is cheaper and no weaker.

The practice should treat the model as a test oracle for operational claims. A log in which a stockout keeps a bed occupied and refuses the next admission is evidence. A picture of a hospital is not.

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
- Constraints on legal action: consent or an emergency exception, and scope of practice. Payment is an external gate, not an input to physiology.

### Transformations

- Choose who enters the concentration, and who is refused or delayed because there is no staffed place or no qualifying need.
- Assign a place and a watch interval.
- Form an intent from the current belief.
- Move a resource from storage into custody at the body, then apply it, or send it back.
- Measure what the body did in response.
- Repeat until the body can leave for a lower level of watch, must go elsewhere, or dies.
- Restore stock and replace the shift, or the next arrival has nothing to enter.

### Constraints

- Conservation. One body occupies one place. Drug quantities, blood units, and staff minutes add up. Creating them by documentation is a broken model.
- Co-location and custody. Patient, actor, and resource have to line up in time and place. A dose on a pharmacy shelf is not at the bedside.
- Irreversibility and timing. Some acts cannot be undone. Some are useless or harmful if late or repeated.
- Incomplete knowledge. Action happens on the belief held at that minute. Later results do not rewrite what was known then.
- External rules. Law and licensure bound action. Reimbursement bounds what is sustainable. It does not change the physiology loop, and it is not part of the core.

### Outputs

- A disposition for each body: left able to self-maintain under less watch, transferred, or dead.
- Remaining capacity: open places, remaining stock, remaining staff time.
- A history that can be replayed: who it was, what was believed, what was intended, what was applied, what was then observed.
- Harm and delay, as real events. They consume the same beds, stock, and minutes as successful care. Hiding them forces the books to balance by fiction.

## 2. Why build a synthetic model of one hospital, and the goal of having one

Isolated tools answer a question inside one function. A static diagram freezes a moment and cannot be contradicted by running it. A slide asserts that pharmacy affects throughput. None of these can conserve a bed, a vial, and a patient across the same hour, or refuse an act that breaks those books.

A single-hospital model is a state you can step. An order, a dispense, a dose given, a missed dose, a discharge, and a refused admission are transitions on one shared state. If a medication failure does not move the bed or the front door, the claimed coupling is verbal. If an impossible act becomes the new state, the model is decorative.

What makes it useful: claims about flow, delay, stock, and staffing become scenarios with a pass or a fail. Later software can be checked against the same oracle. Scenarios stay internally consistent without anyone importing a real chart.

What makes it a toy: entities that do not change one another; a visual layer in front of unenforced state; realism scored by how many EHR fields were copied; every department present while one closed loop has never balanced; a demo that always succeeds and must then be defended to a client.

**Primary goal:** one inspectable synthetic hospital-day, replayed from an append-only log, conserves patient identity, bed occupancy, drug quantities, and staff time, and a script rejects a wrong-patient dose, an overdraw of stock, a double-booked bed, and a discharge that leaves a bed occupied.

**Failure test.** It has failed if the checker accepts any of those impossible acts, if two replays of the same log disagree, or if a stockout or a missed dose leaves bed occupancy and the next admission unchanged. It has also failed if a person must interpret a screen to know which of those happened. The files and the script are the result.

All patients, names, times, and counts are invented. Public drug-label facts may supply dose limits. A file derived from a real hospital extract is a failed v1 even if someone calls it de-identified. Destroy it and rewrite from the schema.

## 3. First-principles anatomy of a single hospital

Any department is a parameterization of the same objects: which places, which actors, which resource types, which order classes. A department that needs a new kind of object means the core is wrong. Add the object to the core, or refuse the department. Do not bolt on a side state machine.

### Physical primitives

**Patient identity.** A stable id for one body. Load-bearing because every intent, custody change, and act binds to a specific body. If it is missing, wrong-patient harm cannot be represented; actions are merely untargeted.

**Clock.** A single monotonic time base for arrivals, expirations, shifts, drug timing, and delay. If it is missing, late and repeated are inexpressible, and a delay looks like ordinary care.

**Place.** A slot with occupancy of one and a type (bed, bay, procedure room). The hospital's scarce product is time in a staffed place plus intervention. If place is missing, admission, transfer, discharge, and refusal have no physical meaning, and capacity is a label.

**Resource.** A countable thing with a quantity and a custody location: vial on the pharmacy shelf, dispensed dose at a bed, blood unit, device, staffed-minute. Application consumes it or an explicit waste/return event does. If resource is missing, stockouts and substitutions cannot happen and every intent succeeds. If custody location is missing, "sent" and "given" collapse, and a dose that left the pharmacy and never reached the patient is invisible.

**Actor.** A person or role with a scope and a finite on-duty window. Prescribing, verifying, dispensing, administering, and discharging are different scopes. If the actor is missing, every act is anonymous and fully staffed, so authority errors and labor bottlenecks cannot occur.

### Informational primitives

**Episode.** The bounded reason this body is inside the concentration, with an entry condition and an exit condition. Identity persists across episodes; in v1 a body has one open episode. If the episode is missing, length of stay has no denominator and discharge has no criterion, so bodies never leave for a reason.

**Clinical state.** The time-stamped belief sufficient to justify or withhold action: problems, allergies, a few measurements, what is already in flight. This is not a physiology engine. If it is missing, intents have no indication, and an appropriate act cannot be distinguished from noise. If it is replaced by a body simulator, the project has changed into a different and larger one.

**Order.** An intent by an authorized actor: apply this intervention to this patient, by this route or method, with a start and a stop. Intent is not the act. If the order is missing, deciding and doing collapse, and held, unverified, or discontinued plans cannot be represented. That gap is where most delay and a large share of harm live.

**Action.** The event where an actor, a patient, a place, a time, and usually a resource and an order meet. Verify, reserve, move custody, administer, waste, hold, and discharge are actions. If action is missing, the model is a plan. Nobody was treated, so nothing downstream is real.

**Observation.** A measurement or a recorded omission at a time: a vital, a stated effect, "not given," an adverse effect. Observations update clinical state. They do not rewrite the belief that was current when the earlier order was written. If observation is missing, the loop cannot legally stop, escalate, or discharge on evidence.

**Ledger.** An append-only history of actions and observations. Current state is a pure function of the opening balance plus the ledger. If the ledger is missing, only a snapshot remains, and a harm or a delay cannot be explained. If current state can be edited beside the ledger, the books will drift and the checker is theater.

**Invariant.** A rule that accepts or rejects a proposed event before it joins the ledger. Physics and the minimum safety rules live here: one body per place, conservation of quantity, actor on duty and in scope, identity immutable, time monotonic, no application without a live matching intent where an intent is required. If invariants are missing, contradictory files still look like a hospital, and the model cannot fail.

### The only flows

1. **Entry or refusal.** Identify the body, open an episode, assign a place. No open place or no qualifying need yields a refusal or a wait, recorded as an event. Silent success is illegal.
2. **Intent.** An actor in scope reads clinical state and writes an order bound to patient, episode, and time.
3. **Custody.** An actor reserves or moves the resource (shelf to dispensed, dispensed to bedside, or back). Quantity changes at one defined point in this chain. Pick the point and keep it. Decrementing twice is a broken invariant.
4. **Application.** An actor performs the act on that patient, in that place, at that time, against a live order and a resource now in the right custody.
5. **Feedback.** An observation updates clinical state. State may spawn, change, or stop orders.
6. **Exit.** A discharge or transfer intent is applied only after in-flight custody is resolved (given, wasted, or returned) and the place is released. The episode then closes.
7. **Replenishment.** A scheduled event restores stock toward par and rolls the shift. This is the hospital loop, not the patient loop. Without it the hospital is a single-use pile of stock and hours.

A queue is not a primitive. It is the set of live orders waiting on a finite actor or a missing resource, ordered by the clock. A care team is the set of actors bound to an episode. A pathway is a macro that emits ordinary orders. None of these gets its own state machine.

Coupling law, used as the constitution: a consuming action names one patient, one open episode, one actor in scope and on duty, one time, one place, and one resource in the required custody. An application names one live order. An observation is the only writer of clinical state after time zero. An episode cannot close while its place is held or while custody is unresolved. Entry fails closed when no place is free.

## 4. Where pharmacy fits

For a large share of inpatients the intervention that moves physiology is a drug. The drug is a high-harm resource stored away from the body, under rules that stop the prescriber from also being the person who releases it. Pharmacy is the control function in the gap between intent and application. It is not a side system, and it is not the whole loop.

The coupling, in order:

- A medication order is an intent. It does not move stock and does not treat anyone.
- Verification is a pharmacist action: scope plus a few rules against clinical state. v1 rules are allergy, dose ceiling, and therapeutic duplicate. Verification is not dispensing. An automatic pass that ignores pharmacist time deletes pharmacy labor from the hospital.
- Dispense moves custody and quantity from pharmacy stock to a dose bound to that order and that patient. On-hand cannot go negative.
- Administration is a different scope, typically nursing. The dose in bedside custody meets the patient at a time in a place, against an order that is still live. Patient, drug, dose, route, and time are invariants, not a poster.
- Effect, omission, and adverse effect are observations. They update clinical state and may stop or create orders.
- Waste and return put quantity back or destroy it without implying administration. Drop them and the conservation invariant is false by the end of the day.
- A stockout or a saturated pharmacist blocks custody or verification. The dose is then missed or late. Clinical state does not meet the exit condition. The place stays occupied. The next entry is refused. That chain is the coupling. A pharmacy model that ends at "dispensed" hides the only consequence that reaches the hospital.

Pharmacy owns the drug ledger, the verification gate, and preparation. It does not own the decision to treat, the act on the body, the place, or the exit. Giving pharmacy those writes collapses the hospital into one department.

The same intent → custody → action → observation pattern covers oxygen, blood, a procedure, and a lab assay. Lab is an action whose observation is a result with a delay. It needs no new primitive. Medication looks special because the resource is regulated and stored apart from the bedside, so a distinct actor sits in the gap. That specialization emerges. It is not a second core.

Formulary policy, purchasing contracts, and prior authorization are replenishment policy and payment gates. v1 carries a simple par reset and nothing else. Controlled-substance witnessing and diversion detection stay out. One controlled drug under ordinary conservation is enough to prove the books. Waste is one event by one actor.

## 5. v1 irreducible foundation vs. later expansion

v1 is one invented hospital, one med-surg unit, one pharmacy stock location, one day, plain files, state derived only by replay.

Med-surg plus pharmacy is the smallest slice that still forces the full chain: enter, place, order, verify, dispense, give, observe, leave or stay, and face the next arrival with finite beds. An emergency department alone collapses medication to a few single doses. An operating room alone hides the multi-shift drug loop. Pharmacy alone has no body and no bed, so the coupling law cannot fail. The choice is reversible. If the first claim that actually matters is door-to-drug at arrival, swap the place type before writing scenarios, and still run one place type. Evidence for the swap is a concrete scenario the med-surg slice cannot express. Vague preference for the ED is not evidence.

I am less sure about staff-minute accounting. Pharmacist and nurse time must be finite or labor is fake. If the stress case's bed effect cannot be recounted by hand because the minute math dominates it, replace minutes with a crude concurrency cap (one verification in flight, two administrations in flight) and rerun. Keep whichever version a person can audit on paper.

### In v1

- Eight beds, six synthetic patients, so a free bed exists and contention is still possible. Walkable on paper. If the day needs more than a few hundred events, the slice is too big.
- Actors: one prescriber, one pharmacist, two nurses, with shift windows and scopes.
- A formulary of about twenty drugs. Include one allergy trap, one duplicate-therapy pair, one item whose on-hand quantity is below the day's demand, and one high-alert drug that must be verified. Oral solids and a few premixed injectables. Local ids (`drug.vancomycin`, `bed.ms.03`).
- Clinical state at entry: problem, allergies, and the few baseline values a dose rule needs. Later changes arrive only as observations. No lab department. No body simulator.
- Events: admit, refuse, order, verify, discontinue, dispense, administer, hold, miss, waste, return, observe, discharge, restock, shift change.
- Invariants, executable, each citing the event id on failure:
  - identity immutable; time monotonic; one open episode per patient
  - one patient per bed; bed released on discharge
  - actor on duty and in scope
  - no application without a live verified order for that patient and drug
  - allergy match rejected unless an explicit override event is in the log
  - no dispense above on-hand; conservation holds: opening + restock − dispense − waste + return = on hand, with custody locations summing to the same total
  - no second administration of the same scheduled dose
  - no discharge with the bed still held or with custody unresolved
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
    stockout.jsonl
    illegal.jsonl
```

`check.py` replays a log from the opening balance and prints pass or fail per invariant. No database server, no containers, no accounts. Python is the v1 language because a single script replays and a person can read it. Current state is computed, never stored as an authority.

The v1 ledger is ground truth. A stale MAR or a missed scan is a later experiment that hides part of this ledger from an actor. Starting with a broken record means the checker has nothing true to judge against.

### Out of v1

- 3D, floor plans, AR, and any visual twin.
- A web app, inbox, or CPOE screen. A throwaway print of state is allowed only after the three scenarios pass, and it is not a deliverable.
- Second place types: ED, OR, ICU, imaging, infusion.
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

Each step blocks the next. A failed check stops the project or shrinks it. It does not open a redesign discussion that adds scope.

**1. Write the constitution.**
Deliverable: a short spec listing the primitives, the legal event types, the conservation rules, and every invariant, including the single point where quantity decrements.
Kill check: a second reader proposes one transition and the spec cannot classify it as legal or illegal. If the answer is "it depends" and the spec does not name the missing field, the spec is not done. No code in this step.

**2. Write the opening state from nothing.**
Deliverable: `opening.json` and `formulary.json` for eight beds, six patients, the actors, and about twenty drugs, matching the inclusions in section 5. Every patient has a problem, allergies, an arrival time, and an exit condition that this unit can meet or fail.
Kill check: any fact that needs a resource class excluded from v1 (chemo, dialysis, an operation, a real MRN, a real unit's census). Delete the case or the file. Also kill if a patient can leave without a medication event and without a defined non-medication reason already in the spec — those patients do not test the loop. Shrink until every remaining case is explainable from the constitution.

**3. Implement replay.**
Deliverable: `events.jsonl` and `check.py` such that current state is only the replay of opening plus log. Include admit through discharge for one patient as a smoke log.
Kill check: two replays differ, or any tool can change a bed, a quantity, or a clinical fact without appending an event. If state cannot be rebuilt from the log, stop. Do not add invariants yet beyond "the file parses and replays."

**4. Encode the invariants.**
Deliverable: `check.py` prints pass or fail per invariant with the offending event id. `invariants.md` matches the script one for one.
Kill check, both directions: a hand-written log that double-books a bed, overdraws stock, gives a drug to the wrong patient, or discharges with the bed held must fail. The smoke log from step 3, once legal, must pass. A checker that only passes, or only fails, is not a checker.

**5. Run three scenarios and save them.**
Deliverable: `scenarios/normal.jsonl`, `scenarios/stockout.jsonl`, `scenarios/illegal.jsonl`, plus the checker's output for each.

- Normal: admit, order, verify, dispense, give on schedule, observation meets the exit condition, discharge, bed free, inventory reconciles, staff time not exceeded.
- Stress: demand exceeds on-hand, or pharmacist saturation blocks verification. At least one dose is missed or late. At least one patient therefore fails the exit condition and keeps the bed. At least one later arrival is refused for lack of a place.
- Illegal: wrong-patient administration, dispense below zero, and discharge with the bed still held. Each is rejected. The applied log is unchanged by the rejected event. The rejection itself may be recorded beside the log, not inside the state.

Kill check: if the stress scenario does not change bed state and does not refuse an entry, pharmacy is uncoupled and the model is a toy. Stop and fix the chain. Do not add a department to make it look coupled. If an illegal event is blocked only by a person's reading of the files, and `check.py` returns pass, the step fails.

**6. Write the gap list and touch nothing else.**
Deliverable: one page. Each thing the three scenarios could not express is mapped either to an existing primitive (new place, actor, resource, or order class) or marked as a true missing primitive. Each line ends in one decision: fix the core, add a parameterization later, or ignore on purpose.
Kill check: any line that proposes a lab module, a billing flow, a UI, or a 3D view without naming an invariant that is currently false. That line is scope, not a gap. Remove it.

**7. Go or no-go, in writing.**
Deliverable: a short decision kept next to the scenario output.
Go only if steps 3–5 passed and step 6 named no missing primitive. The only legal next build is one parameterization on the same core — a second place type, or a lab result as a delayed observation — chosen from the gap list.
No-go, or shrink, if the stress case did not move a bed, if the checker is flaky, or if explaining the day takes longer than replaying it. On no-go the allowed moves are: fewer patients, fewer drugs, or coarser staff constraints. A second hospital, a visual layer, and a client demo are not allowed moves.
