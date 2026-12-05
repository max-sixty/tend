# What the review has established

The PR is a draft, so the review is the lighter draft review. It has run **Read and
understand the change**, **Review** (without the duplication scan) and **Second pass**
against the reviewed head. These are its session notes.

## The change

Every Schema that compares a value as itself now uses Effect's
`Schema.overrideToEquivalence(Equivalence.strictEqual)` in place of Leaf's `itself`
helper or a hand-written `(a, b) => a === b`, and `itself` is deleted.

## Checks

- In effect 4.1.6, `overrideToEquivalence` takes a function returning an
  `Equivalence`, which `Equivalence.strictEqual` is, and only annotates the Schema's
  `toEquivalence`, so the comparison each Schema makes is unchanged.
- Nothing in the PR's tree still uses `itself` or a hand-written `a === b`
  equivalence; only `sameDrawn`, which the PR keeps, remains.
- No tests were run in this session.

## Second pass

Run as a peripheral change: line-by-line scan, removed behavior, cross-file callers,
and the repository's instruction files.

Candidates and verdicts:

1. **`SameNode`'s new docstring drops the caveat `itself` carried — CONFIRMED.**
   `itself`'s docstring said that props never read a Schema's equivalence, since
   Effect UI compares props with `Equal.equals`, so an owner gives a prop holding
   such a value marked `Equal.byReferenceUnsafe` (effect-root.diff). The PR deletes
   `itself` and gives `SameNode` a docstring beginning "A node an arg or a prop
   holds, … compared as itself", which no longer says that a prop needs the mark.
   `FrameProps` holds `editor: SameNode` and `canvas: SameNode` as props
   (field-frame.ts), and the canvas compares as itself only because `input.ts`
   calls `Equal.byReferenceUnsafe(made.canvas)` (input.ts). A reader who takes the
   docstring at its word and adds another prop holding a node would leave the mark
   off, and that prop would not compare as itself.

The pass raised no other candidate.
