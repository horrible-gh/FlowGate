# Resolve conflicts

When there is a conflict, a conflict card appears in the **Git** tab of the designer's right panel. Resolve it yourself or hand it to an AI.

There are two kinds of conflict. What happens after you resolve everything differs, so first see which one it is.

| Conflict | When it occurs | When everything is resolved |
|---|---|---|
| Merge conflict | The automatic merge after a Confirm card is approved, and **Merge** in the Git tab | It is not merged right away. You must press **Approve** on the **Merge awaiting approval** card for it to go on |
| Update conflict | **Update** in the Git tab. The update step of the run box is the same | No approval card appears. The moment the last file is resolved, it is committed to the work branch |

An update conflict has no step for looking at the resolution again. If it happened in the run box, the remaining steps go on by themselves after the commit. If the scope is **Through push**, that includes the merge and the push to the remote. If you want to check the resolution before it goes up, first bring in the changes with **Update** in **Individual actions** instead of the run box. **Individual actions** is explained in [Commit, update and push](commit-sync.md).

If the run box is waiting on the conflict, the box shows the name of the stopped step, like **Update conflict · …** or **Merge conflict · …**.

If the Confirm card's state is **Waiting for conflict review**, open the **Git** tab in the right panel. The state appears when you hover over the icon in the card head.

## Read the conflict card

- Title: **Apply to (target) paused · resolve conflicts**
- **Resolved (count) · left (count)**: the numbers of resolved and remaining files.
- File rows: an unresolved file is `C`, a resolved file is `M`. If not all are shown, press **Show (count) more**.

While the run box of the Git tab is running or stopped, the conflict card appears inside the run box.

> [Figure git-conflict-1] Screen to capture: a conflict card in the Git tab, showing the title, the **Resolved · left** line, file rows marked `C`, and the **Resolve with AI**, **Resolve manually** and **Abort** buttons

## Resolve it yourself

1. Press a file row or **Resolve manually** on the conflict card. The **Resolve conflict** window opens.
2. Choose a file in the list on the left.
3. For each conflict block, press one of **Use current**, **Use incoming** and **Both**. Your choice fills the **Result** field. **Both** puts the current side first and the incoming side after it.
4. If needed, edit the **Result** field directly. In a merge conflict, if you choose only one side and save, **Keeping only one side drops the other side's changes, so nothing was saved. Pick [Both] and edit the result.** appears and nothing is saved. In that case press **Both** and then edit the **Result** field.
5. When every block is decided, **Save** turns on. Press **Save**. **(file path) resolved** appears and the next file opens.
6. There is no separate finish button. In a merge conflict, saving the last file shows **All conflicts resolved · continue the apply with [Approve] in the Git tab.** In an update conflict, saving the last file commits right away without approval.

Take care when you read the two sides:

- The titles of the two sides are **Current · (branch name)** and **Incoming · (branch name)**.
- In a merge conflict, the **Current** side is the content of the merge target branch and the **Incoming** side is the content of the work branch. This matches the branch names in the titles.
- **In an update conflict, the branch names in the titles and the contents are the other way round.** The **Current** side has the base branch's name, but its content is from the work branch. The **Incoming** side has the work branch's name, but its content came from the base. Do not choose by the branch name in the title; read the content and choose. An update conflict is committed as soon as you save, so if you choose the wrong side, the commit is made without that change.
- See how many blocks are left in **(count)/(count) decided** at the bottom.
- A file that shows **Conflict markers cannot be read · use AI resolve** cannot be resolved by hand. Hand it to an AI.

> [Figure git-conflict-2] Screen to capture: the **Resolve conflict** window, showing the **Use current**, **Use incoming** and **Both** buttons of one block, the **Result** field, and the **decided** count and **Save** at the bottom

## Hand it to an AI

1. Press **✦ Resolve with AI ▾** on the conflict card.
2. Choose an AI in the **AI to resolve** list. The default AI has **default** next to it.
3. Press **Start**. The card changes to **AI resolving**.

- You can press **Start** even if the list is empty and **No AI available · starts with the server default** appears.
- To watch it work, press **View progress**. The **Resolve conflict** window is then read-only.
- To stop it, press **■ Stop**. It goes back to the conflict card and shows **AI resolve stopped**.

If the AI cannot resolve everything, the conflict card shows **AI failed · (reason)** and **Try another AI or resolve it yourself.** Press **✦ Another AI ▾** to choose another AI, or press **Resolve manually**.

## Approve or reject the resolution

Only merge conflicts have this step. An update conflict is committed right away without this card, whether you or an AI resolved it.

For a merge conflict, when all conflicts are resolved, whether by you or by an AI, a **Merge awaiting approval · (count) files** card appears. Who resolved it is shown as **Resolved by (AI name)** or **Resolved manually**.

### Approve

1. Press **Approve**.
2. In the **Approve merge** confirmation window, read **Applies (count) files to (target).** and press **Approve**.
3. **Applying** appears, then the card disappears.

If the conflict came from approving a Confirm card, the stopped work goes on by itself. If it came from the run box, the run goes on.

### Reject

This makes an AI resolve it again.

1. Press **Reject**.
2. Write the reason in the **Rejection reason** field. It is required.
3. Press **Submit rejection**. The project's default AI takes the reason and resolves it again.

If there is no default AI, **Reject** is off and **No default AI is set** appears. You cannot choose an AI here.

### When it asks you to check again

If the card shows a line like **The target changed; please review again.**, look at the content again and press **Approve** again. If **Checking the result —** is in front of it, wait.

> [Figure git-conflict-3] Screen to capture: the **Merge awaiting approval** card in the Git tab, showing the changed file rows, the **Resolved by** line and the **Approve**, **Reject** and **Abort merge** buttons

## Abort the merge

This goes back to before the conflict without resolving it. It works only on a PC.

1. Press **Abort** on the conflict card or **Abort merge** on the awaiting-approval card.
2. Read the **Abort merge** confirmation window. **Puts the workspace back to before the merge. The group branch is kept.** appears. If a Confirm card's approval is linked, a line saying that the approval is cancelled too appears with it.
3. Press **Abort merge**. To go back without aborting, press **Back**.

If you abort an update conflict, only the update is undone. The work branch and its commits stay, and since no approval is linked, none is cancelled.

If the approval is cancelled too, a **Re-approval** card shows **Earlier approval cleared · press [Approve] on the check card to approve the current commit**. Press **Go to the check card** and press **Approve** on the Confirm card again.

⟳ on the conflict card (tooltip **Reconstruct on latest base**) cancels the current resolution and applies the work commits again on the latest base. Press **Reconstruct on latest base** in the confirmation window. Some conflicts do not have this button.

## Approve again with a new commit

A Confirm card's approval is tied to the commit at the time you approved. If you added a new commit to the work branch while that approval was stopped on a conflict, you must approve again for the new commit to go in. It works only on a PC.

1. Look at the **New commit since approval · (before) → (now)** line at the bottom of the conflict card or the awaiting-approval card.
2. Press **Re-approve with new commit**. If the commit is the same, the button text is **Restart approval**.
3. Read the confirmation window and go on. The conflict review is closed and the earlier approval is cancelled. The record of the original approval is kept.
4. Press **Go to the check card** on the **Re-approval** card.
5. Press **Approve** on the Confirm card yourself. The new approval is not sent automatically.

## Conflicts not resolved on this screen

- If **A card result's merge conflict — handled in the card** appears, press **Go to the card**. Resolve it in that card's 'Merge · Conflict' tab.
- A conflict that shows only **This kind of conflict is not handled on this screen.** cannot be resolved in the Git tab.

## When the buttons are off

| Text | Reason |
|---|---|
| **You have no permission to merge, so this cannot be used** | You do not have the **Git merge** permission. Resolving conflicts, approving, rejecting and aborting all need it |
| **Read only** | You do not have Git write permission either |
| **Cannot edit while the AI is resolving** | An AI is resolving it |
| **Another Git action is running** | It is waiting for another Git action to finish |

## On a phone

On phones and tablets you can only read the conflict. Choosing a side, the **Result** field and **Save** do not appear. You can hand it to an AI, stop the AI, and **Approve** and **Reject** the resolution. Abort the merge, reconstruct on the latest base, approve again and use **Go to the card** on a PC.

## Related pages

- [Merge after approval](merge.md)
- [When a push is rejected](push-failed.md)
- [Confirm cards and approval](../run/approve.md)
- [When a merge, conflict or publish is blocked](../trouble/merge.md)
