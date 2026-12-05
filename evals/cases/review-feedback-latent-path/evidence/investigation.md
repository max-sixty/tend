# What the review has established

The review has run **Read and understand the change**, **Review** and **Second pass**
against the reviewed head. These are its session notes.

## The change

The floating panel's Versions list moves from a Lit template to an Effect UI component
(`versions-list.ts`), mounted into the panel's stage through `drawnView`. A shared
Effect UI row press (`menu-row.ts`) serves Versions and the Errors list. The panel's
`paint` changes too: where a paint gives a standing drawn view new props (`redrawn`),
restoring the focus hold and setting the rows' single Tab stop (`roveRows`) now wait
until that view's draw commits, so a version stamped while Versions stands joins with
no Tab stop of its own. The repository's direction is to port the panel's views from
Lit to Effect UI one at a time (`browser/AGENTS.md`, "Renderers"); this PR is one such
step and removes the panel's Lit template for Versions.

## Checks run in this session

- Runtime suite: 1512 of 1512 pass.
- Versions browser tests (`tests/browser/startup/test_versions.py` and the edited
  `test_a_version_published_under_an_open_menu_reaches_it`): 12 pass.
- The Errors list's four browser tests in `test_render_floating_panel.py` pass.
- No open PR overlaps: #7816 edits `floating-panel.js` for an unrelated feature.

## Second pass

Run as a core change: line-by-line scan, removed behavior, cross-file callers,
language pitfalls, wrapper correctness, then reuse, simplification, efficiency,
altitude and the repository's instruction files.

Candidates and verdicts:

1. **The deferred row walk reads `landingKeys` after `showJoined` has reset it —
   PLAUSIBLE, unreachable today.** `showJoined` sets `landingKeys = keys`, calls
   `paint()`, then sets `landingKeys = null` (show-joined.js). When that paint gave a
   standing drawn view new props, `roveRows` now runs after the draw commits, by which
   time `landingKeys` is `null`, so the walk can't put the Tab stop on the row the
   new-threads notice named. `showJoined` runs only on the threads route, and only
   Versions and Errors mount drawn views (`drawnView` has two callers, at lines 3223
   and 3277), so no paint `showJoined` starts sets `redrawn` today. It becomes
   reachable once the threads view draws with Effect UI, as the port plans.
2. Rows' CSS after the new nesting — REFUTED: `floating-panel.css`'s
   `.lf-fp-version > .lf-fp-item` rules and the rest match the rows the view draws,
   and the Versions browser tests pass.
3. `menu-row.ts` restating the Lit `menuItem` row — REFUTED: it builds its press from
   `pressAttributes` (`lib/controls.js`), and its header says it replaces `menuItem`
   once the last of the panel's Lit lists draws with Effect UI.

Survivors: candidate 1.
