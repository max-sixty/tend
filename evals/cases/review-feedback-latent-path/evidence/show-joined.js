  function showJoined() {
    const { joined } = threadsListing();
    const drafts = draftsListing().joined;
    const keys = new Set([
      ...drafts.map(({ key }) => key),
      ...joined.map(({ thread }) => thread.key),
    ]);
    const carried = focused() === joinedNotice.node || inList();
    // Where only resolved threads joined, the row it lands on stands under Resolved,
    // which unfolds to show it (`settledHeading`).
    if (
      !drafts.length &&
      joined.every(({ now }) => now === "resolved") &&
      !unfolded.has("resolved")
    ) {
      unfolded.add("resolved");
      refit();
    }
    opening.drawnRows = null;
    opening.drawnDrafts = null;
    // The paint stands the list's walk on the row it lands on: a rove after it would
    // take back the stop the paint first gave another row, a write that changes nothing.
    landingKeys = keys;
    paint();
    landingKeys = null;
    const row = threadRows().find((candidate) => {
      const key = candidate.getAttribute("data-lf-key");
      return key !== null && keys.has(key);
    });
    if (!row) return null;
    scrollIntoView(row, { block: "nearest" });
    if (carried) focusDestination(row, "move");
    return null;
  }
