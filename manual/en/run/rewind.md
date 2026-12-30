# Rewind

To redo a done card, rewind from that card and then run. Use **Rewind from here (Graph Time Machine)** in the card menu.

## Steps

1. Check that the run is idle. If the toolbar shows **Next Step** and **Run All**, it is idle.
2. Right-click a done card on the canvas.
3. Press **Rewind from here (Graph Time Machine)**.
4. In the **Rewind from here** window, check the card name and **Rewinds this card and the cards after it. The run history is kept.**, then press **Rewind**. To stop, press **Cancel**.
5. When the window title changes to **Rewind complete** and **Rewound from the selected card.** appears, press **OK**.
6. Press **Next Step** or **Run All**. Rewind does not start a run.

> [Figure run-rewind-1] Screen to capture: the right-click menu of a done card showing **Rewind from here (Graph Time Machine)**

> [Figure run-rewind-2] Screen to capture: the **Rewind from here** confirmation window

## What goes back

- The card you chose and all later cards that used its result go back. This is decided by the actual run records, not by the lines on the screen.
- Example: cards A and B meet at a Join card and card C is after it. If you choose A, then A, the Join card and C go back. B stays as it is.
- If you choose a card inside a subflow, the inner cards after it, the end card and the cards after the subflow go back too.

| What goes back | What stays |
|---|---|
| Card states (back to **Ready**) | Document contents and the approval and rejection history |
| Document approvals | The run history |
| Changes the cards merged into the group branch (a revert commit is made) | Hold settings |

No document is deleted.

If a Join or a **Pull** is included, the group branch goes back to before that merge. The commits of cards that are not rewound are put back on top.

### If it is already merged or pushed

It cannot be rewound. The menu item is off and **Already merged or pushed** appears below it in small text. This happens in two cases.

- The Flow is already merged or pushed.
- The card, or a Join or **Pull** after it, is already in the target branch or has been pushed.

To fix it, place a new card after it. Rewind does not remove content already in the merge target branch or on the remote. For what happens in Git after approval, see [Merge after approval](../git/merge.md).

## When you run again after a rewind

| Card | When you run again |
|---|---|
| Ordinary card | It starts over as a new attempt |
| **Chat work** card | The commits that were taken back are put into the source again |
| **Pull** card | The base is pulled again as it is at that time |

**Chat work** and **Pull** cards finish without AI, review or approval. If there is a conflict, they stop and wait for it to be resolved. You can also give up with **Give up** in the merge window. If **The source changed meanwhile, so it cannot be given up.** appears, you must resolve the conflict. Both cards are described in [Card kinds](../cards/kinds.md).

## When the menu item is missing or cannot be pressed

| What you see | Cause | What to do |
|---|---|---|
| The item is not in the menu | The card is not done | Open the menu on a done card |
| The card is done but the item is not in the menu | The Flow is archived, or the card is a subflow card or a **Start** or **End** card inside one | For a subflow, open the menu on a card inside it |
| **Rewind from here (Graph Time Machine) — only while the run is idle** | Running, paused or stopping | Press **Stop**, and open it again after everything has stopped |
| The item is off with **Already merged or pushed** below it | It is already merged or pushed | It cannot be rewound. Place a new card after it to fix it |
| **Rewind from here (Graph Time Machine) — run status not confirmed yet** | The run state has not been read yet | Open it again in a moment |
| **Rewind from here (Graph Time Machine) — another request is being answered** | Another card action is being processed | Open it again in a moment |
| **The run changed after this opened. Check again.** in the window | The run state changed while the window was open | Press **Rewind** once more |
| **It cannot be rewound now. Close and try again.** in the window | It has become a state that cannot be rewound now | Close the window and open it again |
| **Commit attribution is missing for a target.** in the **Rewind failed** window | There is no record pointing to the commits that card made. Nothing changes | You cannot rewind from that card. Place a new card after it to fix it |
| The window title is **Rewind failed** | Usually the server judged it unsafe and refused; in that case nothing changes | Read the reason in the window and look it up in [When a run does not start or stops](../trouble/run.md) |
| **Graph Time Machine reverted Git but could not update the run state. It is recovered at the server restart; until then the flow cannot run.** in the **Rewind failed** window | This is not a refusal. Git was already taken back but the card states could not be recorded. This Flow cannot run until it is recovered | Do not press it again; ask an administrator to restart the server |

## When a conflict occurs during a rewind

If a file to take back has changed since the card's work went in, the window title changes to **Rewind — conflict to resolve**. Changed files are not overwritten; they go to the conflict window.

1. Press **Open conflict window**. The conflict window of the Git panel opens.
2. Resolve the conflict. When you do, the remaining files are taken back too. If you give up the conflict, everything returns to how it was before.

For how to resolve conflicts, see [Resolve conflicts](../git/conflict.md).

## Rejecting a document in its row rewinds the same way

If you reject an approved document of a done card, that card and the later cards go back in the same way. If the run records needed for this do not exist, ✗ is off. There is no confirmation window here. Unlike rewind in the menu, it can be pressed during a run. If **Run All** is running, the cards that went back may open again as their turn comes. Read [View and edit card documents](documents.md) before you press it.

## On a phone

The phone screen has no rewind. Do it on a PC.

## Related pages

- [Run a Flow](run.md)
- [View and edit card documents](documents.md)
- [Resolve conflicts](../git/conflict.md)
- [When a run does not start or stops](../trouble/run.md)
