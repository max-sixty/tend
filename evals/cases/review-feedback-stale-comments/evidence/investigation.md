# What the review has established

The review has run **Read and understand the change**, **Review** and **Second pass**
against the reviewed head. These are its session notes.

## The change

A thread's card, in the margin and on the page, now draws as one Effect UI view
(`ThreadCardView`, `thread-view.ts`) in place of the Lit card, and its transcript is a
child component of that view. `commandsOn` and its tests go. The repository's
direction is to port the runtime's views from Lit to Effect UI one at a time
(`browser/AGENTS.md`, "Renderers"); this PR is the thread card's step. The earlier
draft review's point about the owner table in `browser/runtime/AGENTS.md` is
unchanged on this head.

## Checks run in this session

- The card's runtime tests (`thread-card.test.mjs`, `thread-view-story.test.mjs`):
  9 of 9 pass.
- `gh pr checks 7805`: `test` pending; `bench`, `test-macos` and `dev-tests` skipped;
  none failed.
- No other open PR touches these files, and no open backlog issue is finished by
  this change.

## Second pass

Run as a core change, every angle, then a sweep for gaps.

Candidates and verdicts:

1. **Closing a margin card now disposes its view, and two comments still describe the
   old behaviour — CONFIRMED.** The PR's `close` (close.diff) runs
   `setChildren(previewList, [])` and `pruneThreadSeat(shown)` once the card's fade
   ends. That runs `ThreadView.dispose()` → `#reply.dispose()` → `detach()`, which
   cancels dictation and unbinds the reply row, leaving it off the document until a
   later view `claim`s it. Nothing the user typed is lost: the detached `leaf-text`
   keeps its `EditorState`, so the words, caret and undo history come back when the
   card reopens and claims the row. Two unchanged comments now describe the old
   behaviour:
   - `replies.ts`'s header (replies-header.ts): "A closed card whose thread is still
     in the margin, and a hidden panel, keep their rows, since the user goes on there
     when they open again."
   - the comment on `releaseLeft` (release-left.js): "A thread still in the margin
     keeps it, for the card to show again."

   Closing a card while dictating into its reply now stops the dictation. The PR body
   says the closed card's view is disposed but not that dictation stops.
2. `JSON.stringify` equality in `#followQuote` — REFUTED: `quoteReading` returns only
   primitives and a `Said` (`{text, voice}`).
3. Disposal leaks — REFUTED: `dispose()` closes `#view` and both apart roots and stops
   `#quoteEffect`.

Survivors: candidate 1.
