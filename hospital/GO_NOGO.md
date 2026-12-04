# Go / no-go

GO. Steps 3–5 passed, and the gap list names no missing core primitive.

`logs/verify-run-post-inv28.txt` is an exit-0 suite: fixtures 32/32, smoke and determinism, scenarios 3/3, mutations and conservation, the INV-02 `max_accepted_t` regressions, and the INV-28 regressions. `logs/review-gemini-recheck-2.txt` is APPROVE. INV-28 is `flag(28, s.shift_closed)`. The INV-02, INV-01, and INV-07 fixes still hold. The checker matches that reading: `max_accepted_t` advances only when an event is applied, a rejected `shift_change` leaves the shift open, and prospective shelf and bedside follow the section 4 equations. Normal and Stress share the six arrival payloads. The supply difference is Normal's restock of `drug.short` at t=60, qty 1, against opening qty 1.

Stress held the bed and refused arrival 5. `pt.002` misses `order.002.01/slot.01`, the applied observe is `stable: false`, and `bed.ms.02` is still `pt.002` at t=720. Attempt 5, `pt.005` at t=200, is `refuse_entry` / `no_bed`. Attempt 6, `pt.006`, admits onto the bed `pt.001` released. Peak occupied beds is 4. No Stress dispense is rejected. Determinism passed in the same suite line. Normal is one care chain repeated for six patients, and the stock arithmetic is the opening unit plus one restock minus two dispenses. The day does not need a shrink.

The gap list has no `fix the core` line. A return to Step 1 is not available.

The single next build is a lab result as a delayed observation on the existing `observe` event. Add a collection minute and a known minute. Clinical state appends the result at the known minute, and `slots_met_and_stable` reads it only after that. The event stays `observe`. The second place type stays on the gap list for a later round.
