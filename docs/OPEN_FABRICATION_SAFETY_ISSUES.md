# Open fabrication-safety issues

Issues that are known, reproduced and NOT fixed. Each stays here until an engineering decision
or a code change closes it. Nothing in this file is a rule the software applies.

## 1. Printed bar length versus a markup that disputes it (open since 2026-11-12)

**Status: UNRESOLVED. Neither value is authoritative. Do not treat either as approved.**

**What the drawing shows.** The pole-base sheet prints the vertical callout
`4-NO.6 BARS 66" LONG AT QUARTER POINTS`. A PDF comment on the same sheet says
`Please make the Bars 48" long and NOT 66" long.` The printed depth dimension is `4'-0"`.
Three candidate lengths exist: 66" (printed, DESIGN), 48" (markup, no approval reference),
and depth less clearances (computed).

**What is already safe.** When the read captures the printed length, the cage row is withheld
(`unverified_dimension` on `vert_length_in`) and the review text quotes both the 66" callout and
the 48" comment. The generic calculator flags `pdf_comment_pending`.

**What is not safe.**
1. A read that does NOT capture the printed length on the cage's vertical entry (recorded on a
   GPT 5.1 pole-base read: only the plan callout `NO. 6 BARS 4 PLACES` was filed) has no printed
   value to compare, so the printed-versus-computed check does not run.
2. In that case the PDF comment, although listed on the structure as MARKUP evidence, does not
   by itself withhold the cage vertical: the comment is tied to a row only through a printed
   length it disputes.
3. Before the default-clearance policy (same date) this combination released a computed 3'-6"
   vertical. That release is now blocked, but only because both clearances happened to be
   defaults. With clearances stated on the drawing the same read would release
   `depth - clearances` while the sheet prints 66" and a comment asks for 48".

**Why it is not fixed here.** Deciding it needs an engineering answer, not a heuristic:
- whether a page-level comment that names a bar length must withhold every vertical on that
  detail, or only the callout it points at;
- how a comment is tied to a bar family when the read did not file the printed length;
- who may accept a markup length, and what record that leaves (the existing
  `reviewer_decisions` acceptance covers dimensions, not a printed bar length).

**Until then.** A markup never overrides a printed dimension, and a printed dimension a markup
disputes is not cut-ready. Where the software cannot connect the two, a person must.
