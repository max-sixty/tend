          record,
          target,
          context: "pending",
          canvas: drawingThumbnail(drawn, target, (context) => {
            made.context = context;
            if (thumbnail === made) refresh();
          }),
        };
        // Pixels do not appear in markup. Give each new picture an identity so DOM
        // readers distinguish its changed ink.
        made.canvas.dataset.lfDrawingVersion = String(++thumbnailVersion);
        Equal.byReferenceUnsafe(made.canvas);
        thumbnail = made;
      }
      return {
