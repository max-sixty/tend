# max-sixty/leaf PR #7805: Draw a thread's card with Effect UI, its transcript a child of its view

Author: max-sixty, the repository's maintainer (a person). Base: `main`. Marked ready
for review after an earlier draft review. 49 files changed, 2334 additions, 1305
deletions, of which 2072 lines are the TypeScript sources and their compiled `.js`
twins. Reviewed head: `b187f95b9c569469a04565249ac91509a2721521`.

## Body

A thread view now mounts one Effect UI view, `ThreadCardView` (records/thread/thread-view.ts), into `.lf-page-thread`. It draws the view's own box, `.lf-thread-view` (`display: contents`), holding the jumps, the quote, the thread's messages as a child component, the held-news notice, the settlement, the reply's room and the reply box. The Lit card, its quote, Next unread and `commandsOn` go.

The margin card's head line is drawn by the same view: its title from main's `threadHeadingWords` and `viewHeadingNodes`, and the notice, Next unread and the settlement as children among the card's own controls. The floating panel's head keeps its parts apart: its notice is main's `newsNotice()`, and its settlement and Next unread are `ChromeView`s until the panel's threads view ports. A closed margin card's view is disposed when its fade ends.

What it made easier: the card draws from props its owner sets, once per publication, and each press is an event. A draw that takes the control the user is on hands them on through the view's `keep` stand-in, so the card holds no focus of its own.

What a user sees differently: a held-news notice stands only while news waits, so help no longer lists "show what is waiting" on a thread with nothing waiting.

Reviewed by Codex over three rounds. Runtime tests the card touches pass, and its reply, glide, fit, quote, held-news, margin-title and shared-drafts browser tests pass by function.

> _This was written by Claude Code on behalf of max-sixty_

## Files

```
.../annotation-overlay/annotation-chrome.css       |  21 +-
.../annotation-overlay/thread-preview.js           |  75 +--
browser/runtime/dom/keyboard/AGENTS.md             |   5 +-
browser/runtime/dom/keyboard/scopes.{js,ts}        |  70 +-- each
browser/runtime/records/thread/held-news.{js,ts}   | 141 ++++- each
browser/runtime/records/thread/primary-reader.{js,ts}, reply-continuity.{js,ts},
  reply-landing.{js,ts}, selectors.{js,ts}         | 13–23 each
browser/runtime/records/thread/thread-card.{js,ts} | 627, 631
browser/runtime/records/thread/thread-view.{js,ts} | 485 ++++ each (new)
browser/runtime/records/thread/transcript.{js,ts}  | 121, 125
browser/styles/components/{controls,response,surfaces}.css
tests/browser/** (21 files, selector updates and test_seated_threads.py +69)
tests/runtime/command-controls.test.mjs            | 207 ------- (deleted with `commandsOn`)
tests/runtime/thread-card.test.mjs                 |  16 +-
tests/runtime/thread-view-story.test.mjs           |  78 +++ (new)
```

`close.diff` is the PR's change to the margin card's `close` in `thread-preview.js`.
`replies-header.ts` is the header comment of `records/thread/replies.ts` at the
reviewed head, which this PR does not change, and `release-left.js` the comment on
`releaseLeft` in `thread-preview.js`, also unchanged.
