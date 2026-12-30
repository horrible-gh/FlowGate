# Delete, discard and Hold

There are three ways to take a card out of a run. Choose by how far the card has gone.

| | Delete | Discard | Hold |
|---|---|---|---|
| What it does | Removes the card from the canvas. Its arrows disappear too. | Takes the card out of the run but keeps it. The instruction and report remain. | Keeps the card out of the run for a while. |
| When to use it | A card that has not started | A card that is not done. It may be running. | A card that is not done |
| Confirmation window | No | Yes | No |
| How to undo | **Undo**. The card returns as a new card, and documents written on it do not come back. | **Undo discard** | **Release Hold** |

A done card cannot be deleted, discarded or put on Hold. To redo a done card, use [Rewind](../run/rewind.md).

## Delete a card

Select the card and press `Delete` or `Backspace`. Right-clicking the card and pressing **Delete**, or pressing **Delete** in the **Edit** menu, does the same.

- It is deleted right away, without a confirmation window. The deletion is saved by itself after a moment.
- When it is saved, documents of the card that are still drafts (for example, an instruction you wrote) are deleted with it.
- Press **Undo** to bring back the card and its arrows. After it has been saved, however, it returns to the same place as a new card, and the deleted documents do not come back. New, empty documents are made. If you have written a document on a card, check once more before deleting it.
- Cards in progress or done cannot be deleted. **Delete** in the menu is off.
- Cards cannot be deleted while the Flow is running, paused or stopping. Only discarded cards are an exception. See "Delete a discarded card" below.
- If you select several cards and delete them, only those that can be deleted are deleted. If some were left out, the numbers deleted and left out appear, like **Deleted 2 · Skipped 1**.

Remove a subflow card with **Remove** in its right-click menu. See [Subflows](subflow.md).

## Discard a card

1. Right-click the card and press **Discard…**.
2. Read the text in the **Discard card** window. You can leave **Reason (optional)** empty.
3. Press **Discard**.

The card turns grey and shows **⊘ Discarded**. The window says the following.

- **The card is not deleted: it stays greyed as "Discarded", with its instruction and report kept.**
- **If it is running or waiting for review, its AI work stops; the cards below it and the Flow go on without it.**
- **Use "Undo discard" in the same menu to take it back.**

> [Figure cards-delete-discard-1] Screen to capture: the **Discard card** window with its text, the **Reason (optional)** field and the **Discard** and **Cancel** buttons

On a done card, the item is off and reads **Discard… — done card**.

### Undo a discard

Right-click the discarded card and press **Undo discard**. It is undone right away, without a confirmation window.

- A card that was discarded while in progress or waiting for review does not continue from where it was. It returns to a card that has not started, and its earlier documents remain as history.
- Later cards that started while it was discarded but have not finished also return to not started. Later cards that are done stay as they are.
- The run opens the returned cards again when their turn comes.
- If it cannot be undone, **Could not undo the discard.** appears.

### Delete a discarded card

Right-click the discarded card and press **Delete**. The card disappears and the cards before and after it are connected directly. If they are already connected by another path, no new line is made. Where lines split and join, deleting the only card on one line removes that line.

You can delete a discarded card even while the Flow is running or paused. **Delete** is off while the run is stopping, or while Git reflection after an approval is running.

If **Delete** is off and **Tidy the arrows around it first** appears, several cards are connected both before and after it. Delete arrows on one side until only one is left, then press it again.

> [Figure cards-delete-discard-2] Screen to capture: a grey card marked **⊘ Discarded** on the canvas, with its right-click menu (**Undo discard**, **Delete**)

## Hold

1. Right-click the card and press **Set Hold**.
2. A Hold icon appears at the head of the card. Hovering over it shows **Hold — a run does not open this card**.
3. To put it back in the run, right-click it and press **Release Hold**.

- Hold only keeps a card from opening. Setting it on a card that is already open and in progress does not stop that work. To stop a card in progress, use **Discard…**.
- The cards after a card on Hold wait for it too. Other lines go on as usual.
- If you release Hold while the Flow is running, a card whose turn has come opens right there, and its AI or command starts. If you release it while the run is stopped, it opens the next time you press **Next Step** or **Run All**. See [Run a Flow](../run/run.md).
- Hold remains until a person releases it. [Rewind](../run/rewind.md) does not release it.
- **Set Hold** and **Release Hold** are off while the run is stopping.
- On a done card, the item is off and reads **Set Hold — done card**.

## Several cards at once

Select several cards with **Select**, right-click and press **Delete**. Cards that cannot be deleted are left out, and the numbers deleted and left out appear, like **Deleted 2 · Skipped 1**.

The menu for several selected cards does not have **Set Hold**, **Release Hold** or **Discard…**. Right-click the cards one at a time.

If you use **Select All** and then delete, a **Requirement** card that has not started is deleted too, without asking. Look at the selected cards before you delete.

## Related pages

- [Move cards and view the canvas](canvas.md)
- [Rewind](../run/rewind.md)
- [Read the state of cards and Flows](../run/status.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
