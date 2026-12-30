# Confirm cards and approval

A **Confirm** card is where a person looks at the result and lets it pass. If **Automatic approval** is off, the run stops when it reaches the Confirm card and waits for a person's approval. New Confirm cards have **Automatic approval** on, so turn it off first in the **Settings** tab described below.

There are two decisions on a Confirm card: **Approve** and **Cancel**. There is no reject.

## Find out whether it is time to confirm

- The run stops and the toolbar buttons go back to **Next Step** and **Run All**.
- Hovering over the icon in the head of the Confirm card on the canvas shows **Waiting for confirmation**.
- A ✓ icon (**Approve**) appears at the bottom of the Confirm card.

> [Figure run-approve-1] Screen to capture: a Confirm card at **Waiting for confirmation** on the canvas with the ✓ icon at the bottom of the card, together with the **Approve**, **Cancel** and **✎ Memo** buttons in the Inspector head

## What to look at before approving

1. Press the earlier cards one by one and open the **Report** in the **Documents** tab. See [View and edit card documents](documents.md).
2. Check whether the state icon of an earlier card is a warning color with an exclamation mark. That card used up its reviews and went on without review. Hovering over it shows **Done (Approved after reviews ran out · (count))**. A test card with broken cases left shows **Approved without review · Broken (count)**. Check the results of such cards yourself. See [AI review](review.md).
3. Press the Confirm card. Hover over the state icon in the Inspector head and check that it is **Waiting for confirmation**.

A Confirm card has no **Documents** tab. It has only a **Settings** tab, and you see how the confirmation is going from the state icons in the card head and the Inspector head.

## Approve

Press one of these. They do the same thing.

- **Approve** in the Inspector head
- The ✓ icon at the bottom of the Confirm card on the canvas

After approval, the card state changes like this.

| Case | Card state |
|---|---|
| No Git work follows the approval | **Confirmed** right away |
| Git work follows the approval | **Publishing**, then **Confirmed** when it is done |

When it is **Confirmed**, the **Approve** and **Cancel** buttons disappear. What the later cards do depends on how you ran the Flow.

- If the Flow was running with **Run All**, the later cards open next.
- If you ran it with **Next Step**, or after it was stopped with **Stop**, the later cards do not open. Press **Next Step** or **Run All** again.

For what happens in Git after approval, see [Merge after approval](../git/merge.md).

## Leave a memo

1. Press **✎ Memo** in the Inspector head.
2. Write your text.
3. Press **Save**.

## Stop without approving

1. Press **Cancel** in the Inspector head.
2. In the **Cancel this check?** window, press **Cancel**. To go back, press **Keep waiting**.

The window says: **Record this check as canceled without Git changes or archiving. Stop unfinished work in this flow and keep completed results. You can run it again.**

The card state becomes **Canceled**.

## The **Settings** tab

Select the Confirm card and press the **Settings** tab of the Inspector. Values are saved the moment you press them.

| Item | Description |
|---|---|
| **Automatic approval** | When on, approval is tried once when the card's turn comes, without a person pressing anything. It is on for new Confirm cards |
| **Git reflection** › **Method** | One of **Merge**, **Commit only** and **Hold** |
| **Git reflection** › **Merge target**, **Push to remote**, **Keep branch** | How the work goes into Git after approval |

- **To look at the result yourself before approving, turn off Automatic approval before you run.** If it is on, the run does not stop at the Confirm card, and if **Method** is **Merge**, the merge and the push to the remote also happen by themselves.
- The **Method** of a new Confirm card is **Commit only**.
- If automatic approval fails, it is not tried again. The card stays at **Recovery required**. Read the reason, fix it and press **Approve** yourself.
- A Confirm card inside a subflow has no **Git reflection** group.
- What each value of **Git reflection** does is in [Merge after approval](../git/merge.md).

> [Figure run-approve-2] Screen to capture: the **Settings** tab of the Inspector for a Confirm card, showing **Automatic approval** and the four items of **Git reflection**

## When **Approve** cannot be pressed

Hover over the button to see the reason.

| Reason | Meaning | What to do |
|---|---|---|
| **It can be checked when its turn comes** | An earlier card is not finished yet | Run until the Confirm card is **Waiting for confirmation** |
| **It can be checked while the flow runs** | The Flow has never run, or is paused or stopping | If paused, press **Resume**. If stopping, press it after everything has stopped. If it has never run, run it |
| **Working** | A request or a settings save is not finished | Wait a moment |
| **Earlier approval in progress** | The Git work of an approval you pressed earlier is running | Wait until it is **Confirmed** |
| **An earlier approval failed and is still held · cancel it first to approve again** | An approval you pressed earlier failed and remains | Press **Cancel earlier approval (Git tab)** next to it |
| **Conflict to resolve** | The merge stopped on a conflict | Open the conflict card in the **Git** tab of the right panel. See [Resolve conflicts](../git/conflict.md) |
| **Read only. Check the archive status or restore the Flow before making changes.** | The Flow is archived | Restore it, then approve |

## To go back after approving

**Cancel** exists only before approval. After approval, right-click the Confirm card on the canvas and press **Rewind from here (Graph Time Machine)**. See [Rewind](rewind.md).

If the approval already merged or pushed, it cannot be rewound. The menu item is off and **Already merged or pushed** appears below it. Place a new card after it to fix it. To remove content that went into the merge target branch or the remote, you must handle it separately in Git.

## On a phone

The phone screen has no approve, cancel or memo for Confirm cards. Do it on a PC.

## Related pages

- [Merge after approval](../git/merge.md)
- [View and edit card documents](documents.md)
- [AI review](review.md)
- [Rewind](rewind.md)
- [When documents, reviews or approvals are blocked](../trouble/review-approve.md)
