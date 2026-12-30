# Place and connect cards

Place cards on the canvas and connect them with arrows in the order they should run. Do this in the designer with a Flow open.

## Place a card

There are three ways. None of them shows a dialog.

| Way | What to press |
|---|---|
| Click to place | Press a card once in the **Palette** tab of the right panel. Then press an empty spot on the canvas. |
| Drag and drop | Drag a card from the palette and drop it on the canvas. |
| Right-click | Right-click an empty spot on the canvas and press the card's name in **Add card**. |

- To stop after choosing a card in the palette, press `Esc`.
- Right-clicking a card in the palette and pressing **Add card** also chooses that card. Then press an empty spot on the canvas.
- A card you placed is saved by itself after a moment. There is no save button.
- Cards cannot be placed while the Flow is running, paused or stopping.
- **Subflow** can be placed only on the main canvas. While you are looking inside a subflow, **Subflow** in the palette is off. See [Subflows](subflow.md).

> [Figure cards-place-connect-1] Screen to capture: a card just placed on an empty spot of the canvas, with **Task** chosen in the palette

## Enter the title and instruction after placing

1. Reload the page in the browser. A card you just placed has no number and its title is **Read only**. You can edit the title only after reloading.
2. Press the card once.
3. Press the title in the header row of the Inspector at the bottom of the screen, type a title and press `Enter`.
4. Open the document in the Inspector's **Documents** tab. How to write documents is in [View and edit card documents](../run/documents.md).

## Have the chat AI place cards

You can ask the AI in chat to place cards. The chat's mode must be **Edit** or **Edit once**. See [Read, Execute and Edit modes](../chat/modes.md).

## Connect cards

1. Start dragging from the edge of the earlier card. Any side works: top, right, bottom or left.
2. Drop it on the later card.

An arrow appears from the earlier card to the later card. The direction of the arrow is the order of running.

> [Figure cards-place-connect-2] Screen to capture: an arrow being dragged from the Requirement card to a Task card

In the cases below, dragging does not make an arrow. No message appears.

- When connecting a card to itself
- When the same two cards are already connected
- When one of them is a **⊘ Discarded** card
- When the later card is in progress, in review or done
- When the Flow is running, paused or stopping
- When drawing a line into **Start** or out of **End** inside a subflow. See [Subflows](subflow.md).

## Delete an arrow

1. Press the arrow once. A × button appears in the middle. Hovering over it shows **Remove connection**.
2. Press ×.

These ways do the same.

- Select the arrow, then press `Delete` or `Backspace`
- Double-click the arrow
- Right-click the arrow and press **Disconnect**

If a lock appears instead of ×, with **A connection already passed cannot be removed**, that arrow cannot be deleted. Deselect an arrow with `Esc`.

## On a phone

The phone and tablet screens have no canvas. Place and connect cards on the PC screen.

## Related pages

- [Card kinds](kinds.md)
- [Parallel lines and joins](parallel-join.md)
- [Delete, discard and Hold](delete-discard.md)
- [Run a Flow](../run/run.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
