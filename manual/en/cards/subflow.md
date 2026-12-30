# Subflows

A subflow is a card that bundles several cards into one. On the main canvas it is a single **Subflow** card, and it has its own canvas inside.

- The inner canvas always has one **Start** card and one **End** card.
- Only the cards on a path of lines from **Start** to **End** are run. Cards off the path are not run.
- You cannot put a subflow inside a subflow.
- You cannot draw a line directly between a card on the main canvas and a card on the inner canvas.
- A subflow card has no instruction or report.

> [Figure cards-subflow-1] Screen to capture: a subflow card on the main canvas (with the progress bar and the **Open** button visible)

## Create a subflow

Create one on the main canvas in either of these ways.

- Drag **Subflow** from the **Control** group of the **Palette** tab on the right and drop it on the canvas.
- Right-click an empty spot on the canvas and press **Add card** › **Subflow**.

A card titled **New subflow** appears. **Start** and **End** inside it are made automatically.

Placing a subflow card is not removed by **Undo**. To remove it, right-click the card and press **Remove**.

## Open the inside and return to main

| What to do | How |
|---|---|
| Open the inside | Double-click the subflow card, or press the **Open** button on the card |
| Open from the explorer | In **Project Explorer** on the left, press the subflow row below the Flow row |
| Return to main | Press the Flow name in the tab at the top |

While the inside is open, the tab shows the subflow's name after the Flow name.

> [Figure cards-subflow-2] Screen to capture: the inner canvas of a subflow (**Start**, two cards and **End** connected) and the names in the tab at the top

## Rename and remove

Right-click the subflow card on the main canvas to see **Rename** and **Remove**. The subflow row in the Project Explorer does not have this menu.

- Rename: press **Rename**, type a name in the **Rename subflow** window and press **Rename**. A name can have up to 30 characters.
- Remove: press **Remove**. If the inside is empty, it disappears right away. If there are cards inside, the window shows **Also deletes the cards inside: (count)**, and pressing **Remove** removes the cards inside as well. The cards before and after it are connected to each other.

If a card inside, or the card right after the subflow, has already started, **Remove** cannot be pressed. It also cannot be pressed while the Flow is running.

You can undo a removal with **Undo** in the toolbar. However, the subflow and the cards inside return as new cards. Draft documents written on the cards inside are deleted with the removal and do not come back. To keep the documents, take the cards out with **Move out to main** before removing the subflow.

## Place and connect cards inside

1. Open the inner canvas.
2. Drag cards from the palette, or right-click an empty spot and press **Add card**.
3. The first card placed in an empty subflow is connected automatically between **Start** and **End**.
4. Place more cards and connect them with lines. The last card on the path is connected to **End** automatically.

You cannot make a line into **Start** or out of **End**. You also cannot draw another line to **End** from a card that is already connected to another card.

If you disconnect a line to **End** yourself, that card is not connected to **End** automatically until you connect it to another card again.

To delete a card inside, right-click it and press **Remove**. As on the main canvas, the draft documents of a deleted card are deleted with it. See [Delete, discard and Hold](delete-discard.md).

## Move main cards in and out

| What to do | How |
|---|---|
| Put in | On the main canvas, drag a card onto the subflow card. You can also drop it on the subflow row in the Project Explorer |
| Take out | On the inner canvas, right-click a card and press **Move out to main**. You can also drag the card onto the Flow name in the tab at the top |

- You can select several cards and move them at once. Lines between cards moved together are kept.
- Moving does not change a card's number, documents or settings. The lines before and after are reconnected automatically.
- You can undo moving in and out with **Undo** in the toolbar. The cards and documents return as they were.

These cards cannot be moved.

- The Requirement card, subflow cards, and the **Start** and **End** cards
- Cards that have already started (in progress, in review, done, rejected)
- All cards, when the subflow is in progress or the card right after it has already started
- All cards, when editing is locked because of a run

When a card cannot be moved, no reason is shown. The menu is dimmed, or the card returns to its place when you drop it.

## See the progress

A subflow card shows a progress bar and **(done)/(total)**. Only the cards on the path from **Start** to **End** are counted.

Hover over the icon at the head of the card to see its state.

| Text | Meaning |
|---|---|
| (no icon) | It has not started |
| **In progress** | A card inside is running or in review |
| **Merging** | The **End** card is open and the lines are being merged |
| **Needs intervention** | A card inside needs a person. This includes cards stopped by an error or rejected, Confirm cards waiting for approval, and questions waiting for a person's answer |
| **Conflict** | A conflict arose while merging the results of the cards inside, or a merge failed. Press the **Merge conflict** button on the card to open the conflict handling of that card. If that card cannot be found, the inner canvas opens |
| **Done** | The **End** card is finished |

If several apply, only the first in this order is shown: **Conflict**, **Merging**, **Needs intervention**, **In progress**. Discarded cards do not count toward the state or the numbers.

The subflow row in the Project Explorer shows the same numbers, with an icon as well for **In progress**, **Merging**, **Needs intervention** and **Conflict**.

## Run only the inside

There is no separate button. If you press **Next Step** or **Run All** in the toolbar while the inner canvas is open, only the cards inside that subflow are opened. If you press it on the main canvas, it applies to the whole Flow.

The two buttons can be pressed only when all of these are true.

- The subflow is connected by lines from the Requirement card.
- All main cards before the subflow are finished.
- There is a card inside that can be opened now.

## Confirm cards inside a subflow

A **Confirm** card inside a subflow does not have the **Git reflection** group in the Inspector. Put the Confirm card that reflects to Git on the main canvas.

## On a phone

The phone screen has no subflows. Use them on a PC.

## Related pages

- [Place and connect cards](place-connect.md)
- [Parallel lines and joins](parallel-join.md)
- [Run a Flow](../run/run.md)
- [Rewind](../run/rewind.md)
- [When a run does not start or stops](../trouble/run.md)
