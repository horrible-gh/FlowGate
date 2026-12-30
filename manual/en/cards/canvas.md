# Move cards and view the canvas

Move cards, select several and align them, and zoom or move the canvas.

> [Figure cards-canvas-1] Screen to capture: the designer toolbar, showing **Undo**, **Redo**, **Select**, **Align / Arrange ▾**, **Layout density** and the zoom buttons

## Move cards

Drag a card to move it. The place where you drop it is saved. You can move cards even while the Flow is running. In an archived Flow, cards do not move.

Choose the step in which cards move while dragging with **Layout density** in the toolbar.

| Value | Movement |
|---|---|
| **Wide** | Moves in wide steps. |
| **Normal** | Moves in medium steps. |
| **Narrow** | Moves in narrow steps. |
| **Freeform** | Moves without steps. |

Changing the density does not move cards that are already placed.

## Select several cards

1. Press **Select** in the toolbar.
2. Drag over an empty area of the canvas so that the cards are inside the box. Press a card to add it to the selection or take it out.
3. Drag one of the selected cards to move them together.

- While **Select** is on, dragging an empty area does not move the view. To move the view, press **Select** again to turn it off.
- To select every card, press **Select All** in the **Edit** menu, or **Select all** in the right-click menu of an empty spot on the canvas.

## Align and auto layout

Select several cards, then press **Align / Arrange ▾** in the toolbar. **Align / Arrange** in the **Edit** menu does the same.

| Item | Condition |
|---|---|
| **Align Left**, **Align Center**, **Align Right**, **Align Top**, **Align Middle**, **Align Bottom** | 2 or more cards selected |
| **Distribute Horizontally**, **Distribute Vertically** | 3 or more cards selected |
| **Auto Layout (Horizontal)**, **Auto Layout (Vertical)** | Rearranges all the cards of the Flow. |

If auto layout cannot be applied, **Auto layout was not applied. No card moved.** appears with the reason. The cards stay as they are.

## Move the view and zoom

| What to do | How |
|---|---|
| Move the view | Drag an empty area of the canvas. Or drag while holding `Space`. |
| Zoom in, zoom out | Press **Zoom In** or **Zoom Out** in the toolbar. **Zoom In** and **Zoom Out** in the **View** menu do the same. |
| See all cards | Press **Fit**. |
| Return to 100% | Press **Actual Size** in the toolbar or **100%** in the **View** menu. |
| See another place | Press or drag the minimap at the bottom of the screen. |

The zoom level is between 25% and 200%. **Fit** never enlarges beyond 100%.

## Copy, cut and paste

1. Select cards.
2. Press `Ctrl+C` (copy) or `Ctrl+X` (cut). On a Mac, use `Cmd`.
3. Press `Ctrl+V`. New cards appear slightly off the original place.

**Cut**, **Copy** and **Paste** in the **Edit** menu, **Copy** in a card's right-click menu, and **Paste** in the right-click menu of an empty spot on the canvas do the same.

- You can paste only in the Flow you copied from. You cannot paste while the Flow is running.
- The card's kind, title and card settings (AI per role and run settings) are copied, along with the arrows between the selected cards. Documents, run results, card numbers, and Hold and discard marks are not copied.
- The Requirement card, subflow cards, and the **Start** and **End** cards inside a subflow are not copied.
- Cutting means copying and then deleting the card. Cards that cannot be deleted (in progress or done) are only copied and stay. Draft documents of the deleted cards are deleted with them and do not come along to the pasted cards. If you have written a document on a card, drag it to move it instead of cutting it. See [Delete, discard and Hold](delete-discard.md).

## Undo and redo

Press **Undo** or **Redo** in the toolbar or the **Edit** menu. On the canvas, `Ctrl+Z` is undo.

- Placing, deleting, connecting, disconnecting, moving and aligning cards are undone one step at a time, up to 100 steps.
- If you bring back a deleted card with undo, it returns as a new card. Draft documents deleted with it do not come back.
- Placing a subflow card is not removed by undo. See [Subflows](subflow.md).
- It cannot be used while the Flow is running, paused or stopping.
- Redo has no shortcut. Use the button or the menu.

## Right-click menu

When **Set Hold**, **Release Hold**, **Rewind from here (Graph Time Machine)** or **Discard…** is off, the reason is added after its name. Example: **Discard… — done card**. Only **Already merged or pushed** appears in small type below the name.

| Where you click | Items |
|---|---|
| An empty spot on the canvas | **Add card**, **Paste**, **Select all**, **Arrange · Layout** |
| One card | **View details**, **Copy**, **Copy ID**, **Set Hold** or **Release Hold**, **Rewind from here (Graph Time Machine)**, **Discard…**, **Delete** |
| A discarded card | **View details**, **Copy**, **Copy ID**, **Undo discard**, **Delete** |
| Several selected cards | **Edit shared settings**, **Copy**, **Arrange**, **Delete**. Hold and discard work one card at a time. |
| An arrow | **Disconnect**. An arrow at a split also has **Continue the original line**. |
| A subflow card | **Rename**, **Remove** |
| A card in the palette | **Add card** |

- **Rewind from here (Graph Time Machine)** appears on done cards. It can be pressed only when the Flow's run is stopped. While running or paused, it is off with **only while the run is idle** added. If the work was already merged or pushed, **Already merged or pushed** is shown and it cannot be pressed. See [Rewind](../run/rewind.md).
- **Continue the original line** appears only when two or more arrows leave the earlier card. See [Parallel lines and joins](parallel-join.md).
- For **Delete** on a discarded card, see "Delete a discarded card" in [Delete, discard and Hold](delete-discard.md).
- For **Set Hold**, **Discard…** and **Delete**, see [Delete, discard and Hold](delete-discard.md).
- Cards inside a subflow also have **Move out to main**, and **Remove** in place of **Delete**. See [Subflows](subflow.md).
- Archived Flows and cards not saved yet have no Hold, rewind or discard items.

> [Figure cards-canvas-2] Screen to capture: the menu opened by right-clicking one card on the canvas

### Edit shared settings

Select several cards and press **Edit shared settings** to open a window of the same name. Change **Run AI**, **Review AI**, **Instruction AI**, **Time limit**, **Restarts** and **Reviews** at once. Leave items you do not want to change at **—**. Press **Apply**.

## Related pages

- [Place and connect cards](place-connect.md)
- [Delete, discard and Hold](delete-discard.md)
- [Designer menu and toolbar](../start/designer-menu.md)
- [Keyboard shortcuts](../shortcuts.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
