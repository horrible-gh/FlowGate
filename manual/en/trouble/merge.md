# When a merge, conflict or publish is blocked

Look up the text shown on the screen. If you are blocked at connecting a repository, committing or updating, see [When Git connections or Git work are blocked](git.md).

## When **Approve** on a Confirm card cannot be pressed

| Symptom | Cause | How to fix it |
|---|---|---|
| **Approve** is off and **Conflict to resolve** is shown | An earlier approval stopped at a merge conflict | Open the **Git** tab of the right panel and follow [Resolve conflicts](../git/conflict.md) |
| **An earlier approval failed and is still held · cancel it first to approve again** | The Git work of an earlier approval failed and is still held | Press **Cancel earlier approval (Git tab)**. Cancel the approval on the **Git operation failed** card, then press **Approve** on the Confirm card again. [When a push is rejected](../git/push-failed.md) |
| **Earlier approval in progress** | The Git work is still running | Wait |
| **Check reflection settings in the Settings tab** | The Git settings are not right | In the **Settings** tab of the Confirm card, check **Merge target** and **Push to remote**. [Merge after approval](../git/merge.md) |
| **No Git work slot is available for this check** | The server is full with other Git work | Press it again after a moment |
| **The settings or check attempt changed. Review the latest values and try again** | The settings changed while you were pressing | Check the values and press **Approve** again |

Other conditions that turn **Approve** off are in [Confirm cards and approval](../run/approve.md).

## Conflict cards and the **Resolve conflict** window

| Symptom | Cause | How to fix it |
|---|---|---|
| **Merge ID missing · refresh Git status** **Conflict details unavailable · refresh Git status** | The conflict information has not been read yet | Refresh the Git tab |
| **Cannot resolve because conflict files could not be loaded · see the error below** | The conflict files could not be read | Read the error line below and refresh |
| **Conflict markers remain, so nothing was saved.** | Conflict markers are left in the **Result** field | Delete the markers in the **Result** field and press **Save** |
| **Keeping only one side drops the other side's changes, so nothing was saved. Pick [Both] and edit the result.** | The changes of one side would be lost | Choose **Both**, edit the **Result** field, then press **Save** |
| **The one-side declaration did not hold, so nothing was saved.** | Choosing only one side did not pass the check | Choose **Both** and edit the **Result** field |
| **The file changed meanwhile and was read again.** | The file changed while you were saving | Choose again and press **Save** |
| **This merge is already cleaned up. The resolution was not saved. Press [Abort merge] to close the session.** | The merge has already finished or been cleaned up | Press **Abort** on the conflict card |
| **Conflict markers cannot be read · use AI resolve** | The file cannot be resolved by hand | Press **✦ Resolve with AI ▾** on the conflict card |
| **Save** cannot be pressed | Some blocks are not decided | Look at the **decided** count at the bottom and decide the remaining blocks |
| **You have no permission to merge, so this cannot be used** **Read only** | You have no permission | Ask someone who has the **Git merge** permission |

## When you left it to an AI

| Symptom | Cause | How to fix it |
|---|---|---|
| **An AI run is already in progress.** | An AI is already resolving it | Wait until it finishes or press **■ Stop** |
| **AI failed · one side was dropped** **AI failed · conflict markers left** **AI failed · ended unresolved** | The AI's resolution was refused by the check, or the AI could not resolve everything | Press **✦ Another AI ▾** or **Resolve manually** |
| **AI resolve stopped** | A person stopped it | Start again with **✦ Resolve with AI ▾** or resolve it yourself |
| **(step) conflict · AI failed · (reason)** in the run box | The AI failed on a conflict the run is waiting for | On the conflict card attached to the run box, choose another AI or resolve it yourself |

## The **Merge awaiting approval** card

| Symptom | Cause | How to fix it |
|---|---|---|
| You resolved every merge conflict but it is not merged | A person has to approve the resolution of a merge conflict | Press **Approve** on the **Merge awaiting approval** card |
| You resolved an update conflict but no **Merge awaiting approval** card appears | A conflict in the update step needs no approval. When you save the last file it is committed right away, and the remaining steps of the run box continue. If the scope is **Through push**, it goes on to the merge and the push | This is not a fault. To look at the resolution before the merge, first update with **Update** in **Individual actions**, check the result of the resolved conflict, then merge. [Resolve conflicts](../git/conflict.md) |
| **The target changed; please review again.** | What you were about to approve changed meanwhile | Look at it again and press **Approve** |
| **Not in the approval step; read again.** | The state changed | Follow the card as it is now |
| **Approval apply failed ((count))** | The resolution could not be applied | Have the AI do it again with **Reject**, or press **Abort merge** |
| **Enter a rejection reason of 1 to 4000 characters.** | The reason is empty or too long | Write a reason |
| **Reject** is off and **No default AI is set** is shown | The project has no default AI | Set a default AI, or do it again after **Abort merge** |
| **The conflict could not be restored.** | After a rejection, the conflict state could not be brought back | Check the result, then press **Abort merge** |
| A line beginning with **Checking the result —** | The server is matching up the result | Wait |

## When a merge cannot be aborted

| Symptom | Cause | How to fix it |
|---|---|---|
| **Aborting the merge failed. git refused:** and **Pressing it again gives the same result. Ask an administrator for [Force cleanup].** | git refused to abort | Ask a system administrator for **Force cleanup**. On a system administrator's screen the conflict card has a **Force cleanup** button |
| **The conflict review was closed but the earlier approval could not be cancelled** | The merge was closed but the approval was not cancelled | Press **Cancel this approval** on the **Git operation failed** card below |
| **The target HEAD is not the one the merge started from, so nothing was cleaned up.** **Another branch is checked out in the apply workspace, so nothing was cleaned up.** **This is a shared workspace, so it cannot be force-cleaned.** | Force cleanup is not possible in this state | It cannot be solved on the screen. Tell the person who manages the server |
| **Open Git session** and **End this session to commit, update, merge or push** in place of the run box | An unfinished Git session is left | Press **Abort session**, then **Confirm abort · press again** |
| **Conflict session aborted** in the run box | You aborted a conflict the run was waiting for | Press **Retry**, or close it and press **Run** again |

## When a merge or push does not start

| Symptom | Cause | How to fix it |
|---|---|---|
| **(count) uncommitted changes — commit or revert them first** | The work folder has uncommitted changes | Commit them, then try again. In the run box, press **Commit and continue** |
| **The Base has uncommitted changes; cannot apply.** or **The request failed. (base_dirty)**. In the Git tab, **Base has uncommitted edits** | The base has uncommitted changes | Follow how to handle uncommitted changes in [Commit, update and push](../git/commit-sync.md) |
| **New files in the Base collide; cannot apply.** | It overlaps new files in the base | Commit or delete those files |
| **A conflict of another group holds the Base.** or **Another Flow's conflict holds the base** in the run box | A conflict of another Flow has not finished | Resolve the conflict of that Flow first. Find it with **Open Git station** in the run box |
| **A Graph run is working; no merge now.** | The Flow is running | Do it after the run finishes |
| **An approval apply result is waiting to be processed.** **The Git operation needs recovery.** | The Git work of a Confirm card approval has not finished | On the **Git operation failed** card, press **Apply again** or cancel the approval |
| **A final approval is in progress; cannot apply.** | The Git work of an approval is running | Do it after it finishes |
| **The judgment changed. Check again.** | The state changed after the confirmation window opened | Press **Merge** again |
| **There are no commits to merge.** | There is nothing to merge | Nothing to do |
| **Already merged — publish it with Push below** **Already merged — publish it with Push below.** | It is already merged | Press **Push** below |
| **Another Git operation is running. Try again shortly.** | The server is doing other Git work | Try again after a moment |
| **The request failed. ((code))** | It is an error without its own text | Tell an administrator the code in the parentheses and the reason given by git |
| **Connection failed** | Communication with the server failed | Refresh the Git tab |

## When it could not be pushed to the remote

Look up the **Git operation failed** card, lines beginning with **Push rejected** and **Remote update rejected** by their text in [When a push is rejected](../git/push-failed.md).

## When a button is missing on a phone

Resolving conflicts by hand, aborting a merge, approving again, **Go to the card** and **Go to the check card** are not on phones and tablets. Do them on a PC.

## Related pages

- [Merge after approval](../git/merge.md)
- [Resolve conflicts](../git/conflict.md)
- [When a push is rejected](../git/push-failed.md)
- [Confirm cards and approval](../run/approve.md)
- [When Git connections or Git work are blocked](git.md)
