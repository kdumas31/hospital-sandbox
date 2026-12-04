# Gap list

Normal (55 events), Stress (44), and Illegal (22) replay one med-surg day: six arrivals, three formulary drugs, four beds, one shift. Stress misses `order.002.01/slot.01`, keeps `pt.002` on `bed.ms.02` because the exit comparison stays false, and records attempt 5, `pt.005`, as `refuse_entry` with `reason` `no_bed`. That chain is expressible, and the invariants that enforce it are true. Every item below is an existing primitive or a closed exclusion. `fix the core` does not appear.

## Existing primitives

- A measurement collected at one minute and appended at a later minute. Every `observe` in the three logs is `name` `response`, a boolean `value`, and `stable`, known at its own `t`. Stress writes `pt.002` `stable: false` at t=101, and the exit comparison reads that boolean at once. The Observation primitive can carry a collection minute and a known minute, and append only when known. That is a lab result as a delayed observation. `add a parameterization later`
- A place other than the four med-surg beds. Opening `place_type` is `bed` only. The logs cannot move `pt.002` to a higher-watch place, seat an arrival in a bay, or run a procedure off the bed. Occupancy already fails closed on these beds. This is the Place primitive, a second place type, when a later scenario requires one. `add a parameterization later`
- A countable resource other than a formulary drug. Shelf and bedside move only `drug.short`, `drug.trap`, and `drug.premix`. A blood unit, oxygen, or a device has no custody pools. This is the Resource primitive, a new resource type, under the same transfer and destruction equations. `add a parameterization later`

## Closed on purpose

- Consent, and the emergency exception to consent. `ignore on purpose`
- Standby, surveillance, and isolation. `ignore on purpose`
- A second shift, and a staffed-minute ledger. `shift_change` at t=720 starts no second crew, and `pt.002` stays open on `bed.ms.02`. `ignore on purpose`
- A non-medication exit: died, transferred, or left with no filled slot. The only stored predicate is `slots_met_and_stable`. Stress already records the consequence as an open episode. `ignore on purpose`
- A second hospital, a visual layer, and a client demo. `ignore on purpose`
- Allergen class hierarchy, compounding, a high-alert flag, and witnessed waste. Exact `allergen_keys`, the premixed vial, the live-order gate, and single-actor waste are the v1 rules. `ignore on purpose`

Billing, a UI, a 3D view, and a lab department are omitted. None names an invariant that is currently false.

The core already contains `waste_shelf`, `waste_bedside`, `return` (Illegal returns the extra `drug.trap` dose), `administer` with `t > due_t`, `actor.nurse.02`, an order with more than one slot, `refuse_entry` with `no_need`, and a later `admit` of a `patient_id` that was only refused. The three logs leave those unused. They are not gaps.
