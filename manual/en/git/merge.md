# Merge after approval

How the work branch is merged after a Confirm card is approved is decided by **Method** on the Confirm card. Look at this value before you approve. How to approve is in [Confirm cards and approval](../run/approve.md).

## Set the method before approving

1. Press the Confirm card on the canvas.
2. Look at the **Git reflection** group in the **Settings** tab of the Inspector.
3. Choose the **Method**.

| **Method** | What happens when you approve | What to do next |
|---|---|---|
| **Merge** | The work branch is merged into the **Merge target** automatically. If **Push to remote** is on, it is then pushed to the remote | Nothing. If there is a conflict or failure, a card appears in the Git tab |
| **Commit only** | Only a commit is left on the work branch | To merge, merge it yourself in the Git tab |
| **Hold** | Git is not touched; only the confirmation passes | To merge, merge it yourself in the Git tab |

- The initial value of a new Confirm card is **Commit only**. A card made long ago without a saved value shows **Hold** as chosen.
- A new Confirm card has **Automatic approval** on in the same tab. If you leave it on, choose **Merge** and run, everything through the merge and the push to the remote happens without a person pressing anything. Turn it off to look at the result first.
- **Merge target** is chosen only for **Merge**. If you do not choose one, the group's work base branch is the target.
- If you turn off **Push to remote**, only the local merge is done. It is not uploaded to the remote. If the merge target is the project's base branch, upload it later with **Push** in the [Git station](station.md).
- A Confirm card inside a subflow has no **Git reflection** group.

> [Figure git-merge-1] Screen to capture: the **Settings** tab of the Inspector with a Confirm card selected, with **Method** in the **Git reflection** group set to **Merge** and **Merge target** and **Push to remote** visible

## When you approved with **Merge**

There is nothing to press. Hover over the state icon in the head of the Confirm card or in the Inspector head to see the texts below.

| Card state | Meaning | What to do |
|---|---|---|
| **Publishing** | The merge and the push to the remote are in progress. The Confirm card's settings are locked meanwhile | Wait |
| **Confirmed** | It is finished. No separate completion card appears in the Git tab | Nothing |
| **Waiting for conflict review** | There was a conflict during the merge | Open the **Git** tab in the right panel and follow [Resolve conflicts](conflict.md) |
| **Recovery required** | The merge or the push to the remote failed and stopped. The right panel switches to the Git tab and a **Git operation failed** card appears | Follow [When a push is rejected](push-failed.md) |

## Merge yourself in the Git tab

Use this when you approved with **Commit only** or **Hold**, or when you merge yourself regardless of approval. Do it in the **Git** tab of the designer's right panel. The basics of the Git tab are in [Commit, update and push](commit-sync.md).

### Do it all at once

1. In **Scope** of the run box at the very top of the **Git** tab, choose **Through merge** or **Through push**. The initial value is **Through push**.
2. If there are changed files, choose the files to include with **Select files** and write a commit message. If you leave it empty, the AI writes it. The scope also includes an update step. It puts new changes of the base into the work branch first, then merges.
3. Press **Run**. It starts right away without a confirmation window and the button text changes to **Running**.
4. When it finishes, each step gets a done mark.

If there is a conflict, **(step) conflict · pick an AI to resolve it and the run continues** appears and a conflict card is attached there. What happens depends on the step.

- Conflict in the merge step: after resolving everything, you must press **Approve** on the **Merge awaiting approval** card for the run to go on.
- Conflict in the update step: there is no approval step. The moment the last file is resolved, it is committed to the work branch and the run goes on by itself to the merge and, if the scope is **Through push**, to the push to the remote. You have no chance to look at the resolution again, so first read the cautions in [Resolve conflicts](conflict.md).

Without merge permission, **Run** is off for **Through merge** and **Through push**. **Commit** works.

### Only merge, or only push

1. Press **Individual actions** in the icon row below the run box. Four rows unfold: **Commit**, **Update**, **Merge** and **Push**.
2. Unfold the **Merge** row. Choose a branch with the **Target** button. The work base branch has a **base** tag.
3. Press ✓ in the row (tooltip **Merge**). It only merges, without a push. When it is done, **Just now · Merged into (target).** appears.
4. To upload it to the remote, unfold the **Push** row and press ✓ (tooltip **Push**). All unpushed commits on the local target branch go up. Look at the number of commits in the row before you press it.

### In the **Base apply** tab of the Git window

Press the **Merge details** icon in the **Merge** row to open the **Base apply** tab of the Git window. The buttons in this tab are **Merge** and **Push**.

1. Choose **Merge into**. The work base branch is shown as **(name) (default)**. If you choose another branch, **This target differs from the work base.** appears.
2. To upload to the remote as well, turn on **Push after merge**. The button text changes from **Merge** to **Merge + Push**.
3. Press **Merge** or **Merge + Push**.
4. In the confirmation window, read the number of commits to go up and the target, then press the button with the same name. To go back without merging, press **Back**.
5. When it is done, **Merged into (target).** or **Merged into (target) and pushed.** appears.

If a merged result has not been uploaded to the remote, **Not on remote · (target)** and **Push** appear lower in the same tab. Press **Push**, then press it once more in the **Push merge result** confirmation window.

Uncommitted files are not included in the merge.

> [Figure git-merge-2] Screen to capture: the **Base apply** tab of the Git window with **Merge into** chosen and **Push after merge** on, so that the **Merge + Push** button is visible

## See the changes before merging

The approval step of a Confirm card has no preview. Look in the Git tab before you approve.

1. Press **Diff** in the icon row at the bottom of the **Git** tab. The **Diff** tab of the Git window opens.
2. Press a file in the **(count) changes against (target)** list. The **(target) base ↔ working file** comparison appears.
3. Press **Back to list** to return.

If nothing has changed, **No changes** appears; if there is no target, **No merge target** appears.

## When the merge button is off

The reason is in the line below the button or in the tooltip.

| Reason text | How to fix it |
|---|---|
| **Not allowed: your role in this project is (role) (Reviewer or higher is required).** **No merge permission** | Ask someone who has the **Git merge** permission |
| **No merge target** | Choose a target |
| **(count) uncommitted changes — commit or revert them first** | Commit or revert them first |
| **Already merged — publish it with Push below** | Press **Push** lower in the same tab |
| **Graph run working** | Do it after the Flow's run ends |
| **Another Git operation is running** | Try again in a moment |
| **A conflict of another group holds the Base** | Resolve that Flow's conflict first |
| **Approval apply result pending** **Git operation needs recovery** | Handle it on the **Git operation failed** card. [When a push is rejected](push-failed.md) |

## On a phone

In the **Git** tab at the bottom you can use the run box and merge and push in Individual actions.

## Related pages

- [Confirm cards and approval](../run/approve.md)
- [Commit, update and push](commit-sync.md)
- [Resolve conflicts](conflict.md)
- [When a push is rejected](push-failed.md)
- [When a merge, conflict or publish is blocked](../trouble/merge.md)
