# max-sixty/leaf PR #7781: Compare a Mount's arg as itself with Effect's strict equivalence

Author: max-sixty, the repository's maintainer (a person). Base: `main`. **Draft.**
30 files changed, 237 additions, 143 deletions. Reviewed head:
`fd273418d00b711c7bbb6fc3d9ed218b80f7aa8f`.

## Body

Every Schema that compares a Mount's arg as itself now says so with Effect's own equivalence, `Schema.overrideToEquivalence(Equivalence.strictEqual)`, where each wrote `(a, b) => a === b` by hand or through Leaf's `itself` helper.

- The runtime: `SameNode`, `DeclaredKeysSchema`, and the transcript's, reaction strips' and Page Map's schemas. `itself` is deleted, so dom/keyboard imports nothing from readings for this.
- The packages: default (`lf-chart`, `lf-code`, `lf-sample`, `shot-component`), diff, playground and playwright.
- The references' two examples of an identity equivalence write it the same way.
- `sameDrawn` stays, since it compares drawn data rather than identity.

**Package interface:** the Effect UI bundle (`/vendor/effect-ui.js`, a public module) now exports `Equivalence`, so a package's widget can write the same form. `leaf-dev interface --base` reports that one name and nothing else.

What this made easier: one way to say "compare as itself", which Effect owns and documents, in place of a Leaf helper and nine hand-written copies.

Checked: `test:runtime` (1476), `check:browser` (type-checks every package), `interface --base`, pre-commit.

> _This was written by Claude Code on behalf of max-sixty_

## Evidence files

- `effect-root.diff`: the PR's change to `browser/runtime/readings/effect-root.ts`
  around `SameNode`, including the deleted `itself` and its docstring.
- `field-frame.ts`: `FrameProps` and the drawing's props in
  `browser/runtime/annotations/composing/field-frame.ts` (lines 76–115) at the
  reviewed head, unchanged by this PR.
- `input.ts`: where `browser/runtime/annotations/composing/input.ts` (lines 488–502)
  makes a drawing's canvas, unchanged by this PR.
