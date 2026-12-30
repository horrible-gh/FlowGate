# Parallel lines and joins

Split the work after one card into several lines that run at the same time, then bring them back together in a **Join** card.

> [Figure cards-parallel-join-1] Screen to capture: a canvas where the Requirement card splits into two Research cards, both lines meet in a **Join** card, and the join leads to a Task card

## Split into several lines

There is no separate card for splitting. Drag two or more arrows from one card to different cards. How to connect cards is in [Place and connect cards](place-connect.md).

The split lines are drawn in different colors.

## Bring them back together

1. Place a **Join** card from the **Control** group of the palette on the canvas.
2. Draw an arrow from the last card of each line to the **Join** card.
3. Draw an arrow from the **Join** card to the next card.

Only **Join** can take arrows from several lines. If you connect two lines directly to another card, **Arrows from several lines can only go into a join card. Add a join card.** appears when you run.

## Highlight one line

In a Flow with split lines, press a card or an arrow to highlight only its line and dim the rest. Press an empty spot on the canvas to show everything again.

## Choose the original line

Of the arrows leaving the card where lines split, one continues the earlier card's line. To change it, right-click the arrow that should continue the line and press **Continue the original line**.

This item appears only when two or more arrows leave the earlier card. In the cases below it appears but is off.

- When that arrow already continues the line
- When the arrow you just drew is not saved yet. Open the menu again in a moment.
- When the Flow is running, paused or stopping, or is archived
- When the card after that arrow, or the card after the arrow that continues the line now, has already started

## Check the connections

Press **Validate Flow** in the **Run** menu. Cards and arrows with problems are marked. Hover over a mark to see what is wrong.

Connections that loop back are reported as errors by the validation.

## Bundle several cards into one

To handle several cards as if they were one, use [Subflows](subflow.md).

## Related pages

- [Place and connect cards](place-connect.md)
- [Subflows](subflow.md)
- [Run a Flow](../run/run.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
