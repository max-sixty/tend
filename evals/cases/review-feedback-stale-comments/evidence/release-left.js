  // The card's threads the margin no longer holds give up the reply being written in
  // them, whether the card is open or closed (records/thread/replies.js, `releaseReplies`). A
  // thread still in the margin keeps it, for the card to show again.
  /** @param {Set<string>} items */
  function releaseLeft(items) {
    for (const node of previewList.children)
      if (!items.has(node.getAttribute("data-lf-margin-entry") ?? ""))
        releaseReplies(node);
  }
