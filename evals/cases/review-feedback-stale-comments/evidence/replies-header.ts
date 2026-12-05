/* One reply draft and send lifecycle shared by every view of a thread.

   A reply send draws its turn in the gesture that makes it. Its provisional result
   masks the words while the session still owes a refusal; acceptance finishes editing,
   and the session begins again when the user comes back to the box or types in it.
   A session is the user writing, so only their own act begins one: words typed, a
   press in the box, a Tab into its row, or a command that takes them there (`c`, Enter
   on a thread; `beginReplyAt`, landing.js). A caret alone is not that act: the one an
   opening places (records/thread/focus.js, `openingPart`) or a pass carries begins nothing, so
   a thread settled meanwhile leaves the margin as it would for a reader. A caret
   landing on words the box already holds does begin one, since those words are the
   user's draft. Everything that asks whether the user is writing reads the session
   (`replyIsEditing`), a margin card's news as a margin's entry
   (annotations/annotation-overlay/thread-preview.js, `endNewsMoves`); the line the card keeps
   asks only whether the user is typing words in its reply box (`keptLine`), not the
   session, which stands through a send until the server accepts it. Rejected:
   beginning on every `focusin`, which made an opening's caret a session nobody began
   and kept a resolved thread's card standing over its empty box.
   The send preserves the panel's narrowing and, whichever control sent it, leaves the
   box for the conversation's card, seat or view (`landSent`, landing.js, which
   says why the user chose that over keeping the caret in the box): `c` or Enter on
   the thread opens the box again for the next message. A refusal gives the words back
   to the box, and the user with them while they have done nothing since the send
   (records/drafts.js, `sendMessage`). A saved draft preserves words independently of the
   editor. External settlement retains a reply the user is
   editing; deliberate Resolve leaves that editing place and closes the editor. Native
   Tab preserves the row's session independently of focus. The complete presentation
   carries its detached native owner through a complete commit, then hands the
   session to the current same-key route. The owner's row is the session's, not its
   view's, so the editor moves with the thread, its caret and undo history with it. A
   view that can draw the thread no more, a seat the thread left, a margin card whose
   thread left the margin, open or closed, or the floating panel's view of a thread the
   page takes from it, releases the row (`releaseReplies`): to a view that draws the
   thread now, or else to a parked place, connected and out of sight, until the next
   view drawing the thread claims it in place of its own row (`claim`). A thread pass releases and claims in one task, so a user writing in the
   row keeps focus throughout; a row left parked past it keeps its words, caret and
   history, but not the user. A route's view also puts the row in place of its own
   (`carry`), taking it from a view that holds it out of sight. A closed card whose
   thread is still in the margin, and a hidden panel, keep their rows, since the user
   goes on there when they open again. Every view draws whichever row it holds, a
   primary reader's reply part (primary-reader.js) as a card does. */
