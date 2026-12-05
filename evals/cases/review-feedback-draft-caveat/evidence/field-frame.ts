export type SendProps = typeof SendProps.Type;

const FrameProps = Schema.Struct({
  editor: SameNode,
  send: Schema.NullOr(SendProps),
  // Whether the box holds words (`data-lf-words`).
  words: Schema.Boolean,
  // A rewrite's pictures stand in the frame under its words, as its message draws
  // them; a new draft's in a shelf over the frame.
  sentMedia: Schema.Boolean,
  // The microphone: where a dictation stands (dictation.js), and the error it last
  // failed with, if any, `no-speech` where it heard nothing, which the microphone says
  // no more of than Retry; the words it says meanwhile; whether it stands; and the keys
  // that press it.
  dictation: Schema.NullOr(
    Schema.Struct({
      phase: Schema.Literals(["idle", "starting", "listening", "stopping"]),
      failure: Schema.NullOr(Schema.String),
      status: Schema.String,
      hidden: Schema.Boolean,
      keys: DeclaredKeysSchema,
    }),
  ),
  error: Schema.NullOr(Schema.String),
  alternate: Schema.NullOr(
    Schema.Struct({
      word: Schema.String,
      disabled: Schema.Boolean,
      composing: Schema.Boolean,
    }),
  ),
  drawing: Schema.NullOr(
    Schema.Struct({
      strokes: Schema.Number,
      canvas: SameNode,
      context: Schema.Literals(["pending", "ready", "unavailable"]),
    }),
  ),
  media: Schema.Array(Schema.String),
  // The keys the frame answers while the user stands on it, which take its key as their
