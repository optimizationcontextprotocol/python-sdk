# Specification feedback

Where the specification was unclear or seemed wrong while building this SDK against it. Each entry gives the page
and line, the text, what the SDK does in the meantime (marked "Interim" in a code comment that names the entry),
and suggested wording. Entries the specification has settled are removed.

The nine entries written against commit `1d07ca3` were settled by "Nine clarifications from building the Python
SDK" (2026-12-10). Five entries written against `75d8b90` of the branch `bases-and-parts` were settled at `d9eb18c`
(2026-12-19): which part reads a vendor data key (`definition.json`'s `vendorData`, with `readBy`), the gap
tolerances of a ranked objective ("Bound, gap and optimal"), soft instances in a conflict set (members must be hard),
the order of the selection fingerprint (UTF-16 code units) and a hard instance's rank (`INVALID_REQUEST`). The six
written against `d9eb18c` were settled at `2e7e3d2` (2026-12-19, "Gaps found by the SDK and the runner"):

- which side of the objective a proof's bound is on: the combined objective is minimized, so a bound is a lower
  bound, and every comparison of an optimality report allows the agreement tolerance (solve.mdx, "Statuses and
  proofs");
- declared presence and the input schema's required list: a field's path reaches its schema through `properties`
  and `items` alone, and it is required exactly when its object lists it (problem-definitions.mdx);
- combination cases leave parameter defaults out: a case's request writes out every default, and the definition
  check fails one that does not;
- which checks run when the input breaks its schema: validation runs in two steps, the definition's checks only
  when every schema passes (validate.mdx, "Rules");
- a number beyond the precision of a double: refused only when its nearest double is infinite, or when it is an
  integer literal beyond 2^53-1 (basic/index.mdx, "Message format");
- a ranked optimality report's objective at a bucket edge: a list agrees by the raw values it comes from, and a
  report carries the result's list (solve.mdx, "Ranked objectives", "Agreement").

The one entry written against `2e7e3d2`, whether the solve parameters' schema holds back the definition's checks,
was settled at `1d545ad` (validate.mdx, "Rules"): only the input, the selection and the selected parts' vendor data
keys hold back the second step, and for evaluate the solution's shape too; a refused solve parameter or time limit
holds back nothing.

The one entry written against `659e7f7` of the branch `bases-and-parts`, a selected objective whose metric is null,
was settled at `b2d6394` (problem-definitions.mdx, "Combined objective"; solve.mdx, "Statuses and proofs"): the
combined objective is then null, in either form, the metric's `reason` says why, and a result whose combined
objective is null is never `optimal`. Assembler 0.2.0 implements it; the SDK's interim message for that case is
removed, and its server and `ocp_sdk.testing` do not let such a result be `optimal`.

No entry is open.
