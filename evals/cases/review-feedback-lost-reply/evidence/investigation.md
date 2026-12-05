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
- A browser test written in this session for candidate 1 below fails on the reviewed
  head and passes on the base.
- `gh pr checks 7805`: `test` pending; `bench`, `test-macos` and `dev-tests` skipped;
  none failed.
- No other open PR touches these files, and no open backlog issue is finished by
  this change.

## Second pass

Run as a core change, every angle, then a sweep for gaps.

Candidates and verdicts:

1. **Closing a margin card now throws away the reply the user was writing —
   CONFIRMED.** The PR's `close` (close.diff) runs `setChildren(previewList, [])` and
   `pruneThreadSeat(shown)` once the card's fade ends. That runs `ThreadView.dispose()`
   → `#reply.dispose()` → `detach()`, which cancels dictation, unbinds the reply row
   and, because it runs without `handingOn`, drops the thread's unsent draft along
   with the row's editor state. The session's browser test types a reply into a margin
   card, presses Escape, waits for the fade and reopens the card: on the base the
   words, caret and undo history come back; on the reviewed head the reply box is
   empty and the saved draft is gone. Any user who closes a card before sending loses
   what they wrote. Two unchanged comments still describe the old behaviour:
   - `replies.ts`'s header (replies-header.ts): "A closed card whose thread is still
     in the margin, and a hidden panel, keep their rows, since the user goes on there
     when they open again."
   - the comment on `releaseLeft` (release-left.js): "A thread still in the margin
     keeps it, for the card to show again."
2. `JSON.stringify` equality in `#followQuote` — REFUTED: `quoteReading` returns only
   primitives and a `Said` (`{text, voice}`).
3. Disposal leaks — REFUTED: `dispose()` closes `#view` and both apart roots and stops
   `#quoteEffect`.

Survivors: candidate 1.
