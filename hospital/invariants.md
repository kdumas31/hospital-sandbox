# Invariants

## INV-01 Identity immutable

Message — `identity fields differ from the applied binding`

Gates — `admit`, `order`, `override`, `dispense`, `administer`, `waste_bedside`, `return`, `observe`, `miss`, `release_bed`, `close_episode`.

Fixture — [INV-01](fixtures/INV-01.jsonl)

## INV-02 Time monotonic

Message — `timestamp is not an in-window integer in file order`

Offends when `t` is not a JSON integer, or `t` is less than `max_accepted_t`, or a non-`shift_change` has `t` outside `[0, 720)`, or `shift_change` has `t ≠ 720`, or any event has `t > 720`.

`max_accepted_t` starts at `0` and is updated to the applied event's `t` only when that event is applied. A rejected event never changes `max_accepted_t`. Equal timestamps are legal.

Gates — every event.

Fixture — [INV-02](fixtures/INV-02.jsonl)

## INV-03 One episode per patient

Message — `patient already has an episode record`

Gates — `admit`, `refuse_entry`.

Fixture — [INV-03](fixtures/INV-03.jsonl)

## INV-04 One patient per bed

Message — `bed is already occupied`

Gates — `admit`.

Fixture — [INV-04](fixtures/INV-04.jsonl)

## INV-05 Entry fails closed

Message — `admit with zero free beds`

Gates — `admit`. Silent success is illegal: that arrival is recorded only by `refuse_entry`.

Fixture — [INV-05](fixtures/INV-05.jsonl)

Co-fires — INV-04. All beds are occupied, so the proposed bed also fires INV-04.

## INV-06 Qualifying need

Message — `refusal reason does not match beds and problem`

Gates — `admit`, `refuse_entry`.

Fixture — [INV-06](fixtures/INV-06.jsonl)

## INV-07 Actor on duty and in scope

Message — `actor is not the roster role for this event`

Gates — every event.

Fixture — [INV-07](fixtures/INV-07.jsonl)

## INV-08 Interval and canonical duration

Message — `hands-on interval is outside the shift or overlaps this actor`

Gates — every event.

Fixture — [INV-08](fixtures/INV-08.jsonl)

## INV-09 Dispense requires a live verified order

Message — `dispense without a live verified order for this patient and drug`

Gates — `dispense`.

Fixture — [INV-09](fixtures/INV-09.jsonl)

## INV-10 Administer gate

Message — `administer without live order, bedside dose, and exact patient match`

Gates — `administer`.

Fixture — [INV-10](fixtures/INV-10.jsonl)

## INV-11 Allergy

Message — `verify allergy match without an applied override for this order`

Gates — `verify`.

Fixture — [INV-11](fixtures/INV-11.jsonl)

## INV-12 Dose ceiling

Message — `verify dose is above the ceiling or the unit or route differs`

Gates — `verify`.

Fixture — [INV-12](fixtures/INV-12.jsonl)

## INV-13 Therapeutic duplicate

Message — `verify while another standing verified order shares duplicate_group`

Gates — `verify`.

Fixture — [INV-13](fixtures/INV-13.jsonl)

## INV-14 Shelf nonnegative

Message — `shelf would become negative`

Gates — `dispense`, `waste_shelf`.

Fixture — [INV-14](fixtures/INV-14.jsonl)

Co-fires — INV-16. A negative shelf also violates the nonnegative bound in INV-16.

## INV-15 Bedside nonnegative

Message — `bedside would become negative`

Gates — `administer`, `waste_bedside`, `return`.

Fixture — [INV-15](fixtures/INV-15.jsonl)

Co-fires — INV-16, INV-17, INV-29. The shortest setup has an open bed assignment and no dispensed doses. The missing dose also fails binding and reference checks, and the negative prospective bedside pool fails conservation.

## INV-16 Conservation

Message — `quantity identity would break or quantity is set by documentation`

Gates — every event. A clean legal quantity event has a prospective state that satisfies section 4 and does not offend.

Fixture — [INV-16](fixtures/INV-16.jsonl)

## INV-17 Dose binding and one terminal state

Message — `dose_id is unknown, rebound, or already terminal`

Gates — `dispense`, `administer`, `waste_bedside`, `return`.

Fixture — [INV-17](fixtures/INV-17.jsonl)

Co-fires — INV-15, INV-16, INV-29. The shortest setup tries to return an unknown dose from an empty bedside pool. The reference check and both pool checks fire as well.

## INV-18 Schedule-slot uniqueness

Message — `slot already has a dispensed or administered unit`

Gates — `dispense`, `administer`.

Fixture — [INV-18](fixtures/INV-18.jsonl)

## INV-19 Close episode

Message — `close_episode before release, with unresolved custody, or with a false exit comparison`

Gates — `close_episode`.

Fixture — [INV-19](fixtures/INV-19.jsonl)

## INV-20 Release bed and the clinical gap

Message — `release_bed is early, or a clinical act names an episode that is not open`

Gates — `release_bed` and every clinical-on-episode type.

Fixture — [INV-20](fixtures/INV-20.jsonl)

## INV-21 Restock schedule

Message — `restock does not match one unused scheduled triple`

Gates — `restock`.

Fixture — [INV-21](fixtures/INV-21.jsonl)

## INV-22 Unique event_id

Message — `event_id is missing, duplicated, or not a legal id`

Gates — every event.

Fixture — [INV-22](fixtures/INV-22.jsonl)

## INV-23 Opening purity

Message — `opening is not the t=0 empty hospital`

Gates — the opening load, before events. A bad opening applies no events.

Fixture — [INV-23](fixtures/INV-23-opening.json)

## INV-24 Closed schema

Message — `event type or payload is outside the legal schema`

Gates — every line.

Fixture — [INV-24](fixtures/INV-24.jsonl)

## INV-25 Clinical state

Message — `clinical belief was rewritten by something other than observe`

Gates — `observe`, and any other event that carries those fields.

Fixture — [INV-25](fixtures/INV-25.jsonl)

## INV-26 Order lifecycle

Message — `order transition is not one of the legal edges`

Gates — `order`, `verify`, `hold`, `discontinue`, `override`.

Fixture — [INV-26](fixtures/INV-26.jsonl)

## INV-27 Miss

Message — `miss is not a single omission of a live unadministered slot`

Gates — `miss`.

Fixture — [INV-27](fixtures/INV-27.jsonl)

## INV-28 Shift change

Message — `shift_change is not the single marker at t=720, or an event follows it`

Gates — `shift_change` and every event after an applied one.

Fixture — [INV-28](fixtures/INV-28.jsonl)

## INV-29 References resolve

Message — `the event names an id that applied state does not contain`

Gates — every event that names an existing id.

Fixture — [INV-29](fixtures/INV-29.jsonl)

## INV-30 Quantity grammar

Message — `qty is not the canonical integer for this type`

Gates — `dispense`, `administer`, `waste_bedside`, `return`, `waste_shelf`, `restock`.

Fixture — [INV-30](fixtures/INV-30.jsonl)

## INV-31 Exit predicate

Message — `exit predicate is not the one stored comparison`

Gates — `admit`, `refuse_entry`, and any other event that carries those fields.

Fixture — [INV-31](fixtures/INV-31.jsonl)

## INV-32 Co-location

Message — `drug move is not on the open episode's bed`

Gates — `dispense`, `administer`, `waste_bedside`, `return`.

Fixture — [INV-32](fixtures/INV-32.jsonl)

## INV-33 Lab time grammar

Message — `lab times are not a both-or-neither pair of in-window integers`

Gates — `observe` only.

Fixture — [INV-33](fixtures/INV-33.jsonl)

## INV-34 Collection clock

Message — `collection_t is not the event t, or collection_t is after known_t`

Gates — `observe` only.

Fixture — [INV-34](fixtures/INV-34.jsonl)

## INV-35 Pending result on an exit

Message — `exit comparison counts a lab result that is not known yet`

Gates — `release_bed` and `close_episode` only.

Fixture — [INV-35](fixtures/INV-35.jsonl)

Co-fires — INV-20. The visible exit comparison is false, so release_bed also fires INV-20.

## INV-36 Watch flag

Message — `watch flag is not a boolean`

Gates — `admit` and `refuse_entry` only.

Fixture — [INV-36](fixtures/INV-36.jsonl)

## INV-37 Wrong place

Message — `bed place_type does not match the required watch`

Gates — `admit` and `refuse_entry` when `same_episode` is false.

Fixture — [INV-37](fixtures/INV-37.jsonl) with [place opening](fixtures/place_opening.json)

## INV-38 Out of service

Message — `admit names a bed that is out of service`

Gates — `admit` only.

Fixture — [INV-38](fixtures/INV-38.jsonl) with [INV-38 opening](fixtures/INV-38-opening.json)

## INV-39 Transfer shape

Message — `transfer admit is not an open med-surg episode moving to icu after an unstable observation`

Gates — `admit` only.

Fixture — [INV-39](fixtures/INV-39.jsonl) with [place opening](fixtures/place_opening.json)

## INV-40 Resource unit

Message — `resource verify is not one packed red cell unit`

Gates — `verify` when the order exists and its `drug_id` is in the resource catalog.

Fixture — [INV-40](fixtures/INV-40.jsonl) with [resource opening](fixtures/resource_opening.json)

## INV-41 Namespace

Message — `resource id is not the catalog packed red cell unit`

Gates — `order` only.

Fixture — [INV-41](fixtures/INV-41.jsonl)

Co-fires — INV-29. An uncatalogued blood id is also an unknown drug_id.

## INV-42 Stockout miss

Message — `resource miss while a packed red cell unit is on the shelf`

Gates — `miss` only.

Fixture — [INV-42](fixtures/INV-42.jsonl) with [resource opening](fixtures/resource_opening.json)
