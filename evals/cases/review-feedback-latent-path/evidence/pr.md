# max-sixty/leaf PR #7797: Draw the panel's Versions with Effect UI

Author: max-sixty, the repository's maintainer (a person). Base: `main`. Not a draft.
12 files changed, 593 additions, 125 deletions. Reviewed head:
`14961928e7657d84dc55a76b3aa07a72eec1331b`.

## Body

Versions (`panel/versions-list.ts`) is now one Effect UI component, mounted into the panel's stage with `mountChrome` once per opening. The panel hands it the versions as the picker reads them and runs what it asks: show a version, or compare with it or stop. Rows are `h.lazy`; the list and a failed save's block are keyed. The panel's row press gains an Effect UI form, `panel/menu-row.ts`, shared with the Errors list.

The paint restores its focus hold and roves its rows once: at once, or after the flush where it gave a standing drawn view new props. So a version stamped while Versions stands joins with no Tab stop of its own (a test counts one; two without it).

Made easier: rows, Showing, Compare and Hide, the failed save's block and what a press asks are under Scene tests; the panel keeps no Lit template for Versions.

Checked base beside head in Chromium and Firefox: where Versions opens, arrows, `v`, Hide, a row's travel, a stamp while it stands. Versions browser tests, runtime tests, `check:browser`, `interface --base` (no names). The new `versions` bench input is unrun.

> _This was written by Claude Code on behalf of max-sixty_

## Files

```
browser/runtime/features/version-picker.js |   4 +-
browser/runtime/features/version-picker.ts |   6 +-
browser/runtime/panel/errors-list.js       |  12 +-
browser/runtime/panel/errors-list.ts       |  12 +-
browser/runtime/panel/floating-panel.js    | 184 ++++++++++++-----------------
browser/runtime/panel/menu-row.js          |  16 +++
browser/runtime/panel/menu-row.ts          |  16 +++
browser/runtime/panel/versions-list.js     | 181 ++++++++++++++++++++++++++++
browser/runtime/panel/versions-list.ts     | 183 ++++++++++++++++++++++++++++
dev/leaf_dev/commands/_bench/inputs.py     |  12 ++
tests/browser/test_render_anchors.py       |  10 +-
tests/runtime/versions-list.test.mjs       |  82 +++++++++++++
```

The hunks of `browser/runtime/panel/floating-panel.js` the finding concerns are in
`floating-panel.diff`. `show-joined.js` is `showJoined` at the reviewed head
(lines 3412–3445), which this PR does not change.
