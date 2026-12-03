# Inlet read: every inlet page (design)

Owner pick 2026-12-03: "Read every inlet page" (option A).

## Why
- A real plan set can list inlets on more than one sheet.
- Today only the best inlet page is read. Other pages get "not read (one sheet per job for now)".

## What changes
- Every page that passes the inlet page test is read, best first, up to 4 pages.
- One model call per page (about 4–5 cents a page).
- Pages past 4 keep a "not read" note, with the limit named.
- A page whose read fails reads nothing and says so. The other pages still count.

## Same inlet on two pages
- Same mark, same values: counted once.
- Same mark, different values (type, height, extras), or one reading unreadable: no rows, a note naming the pages. Nothing is picked. (Existing rule, now across pages.)
- Identical inlets with different marks still group into one structure with a count, even across pages. The count stays INFERRED (confirm in the Release panel).
- Known limit: two different inlets that share a mark and agree are counted once. The count is held for confirmation anyway.

## Pages downstream
- Each structure keeps the page it was read from (first page if its inlets span pages). Its rows carry that page.
- The count note names the pages.
- Unsolved notes carry the page of the inlet they describe.
- Double-count hold: "names an inlet on the inlet page" uses every read page.

## Not changing
- Trust rules, the G Inlet engine, release confirmation, the switch (`VISTA_INLET_READ`).
- No joining heights from profile or plan sheets (option B, later if needed).

## Tests (synthetic, fake client, no model calls)
- Two pages, different inlets: both solved, each with its page.
- Same mark on two pages, same values: counted once.
- Same mark, different heights: not solved, note names both pages.
- 5 inlet pages: 4 calls, page 5 noted as not read.
- One page fails: the other page's inlets still solved; failed page noted.
- Rows and review items carry their own page; the double-count hold covers every read page.
