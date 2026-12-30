# When a push is rejected

This is when the merge was done but could not be uploaded to the remote. What you see depends on where you pushed from.

A push in the Git tab or the Git window does not upload only this Flow's merge. It uploads everything up to the current end of the local target branch, that is, every commit that is not on the remote. The push may have been rejected not because of this Flow's changes but because of another commit going up with them.

| Where you pushed from | What appears |
|---|---|
| Approving a Confirm card (**Method** is **Merge**) | A **Git operation failed** card in the Git tab |
| The run box of the Git tab | The stopped line and buttons of the run box |
| The **Base apply** tab of the Git window | A notice line below the buttons |

## After approving a Confirm card: the **Git operation failed** card

The Confirm card's state becomes **Recovery required**, the right panel switches to the Git tab, and a **Git operation failed** card appears.

1. Read the one-line reason on the card.
2. If you have fixed the cause, press **Apply again**.
3. To see the details, press ! at the right of the card (tooltip **Error details**). The **Git operation failed** window shows **Error code** and **Phase**. This window also has **Retry** and **Cancel**.
4. To give up this approval, press **Cancel** in the details window. If the card shows a **Cancel this approval** button, you can press that too. When a **Re-approval** card appears, press **Go to the check card** and press **Approve** on the Confirm card again.

| Reason text | Meaning |
|---|---|
| **Remote update rejected · local changes preserved** | The remote rejected the push. The local merge remains |
| **Remote is ahead and refused the push · bring in the remote changes, then retry** | The remote has new commits |
| **Protected branch refused the push** | The remote repository blocks pushes to this branch |
| **Remote authentication or permission denied** | The credentials or permissions are not right. Check the authentication in [Connect a repository](connect.md) |
| **Remote push outcome unknown** **Remote status unavailable** | The result or state of the remote could not be checked |
| **Merge target needs checking** | The merge target branch cannot be used |
| **Merge stopped** | The merge was stopped |
| **Unknown error (see details)** | Press ! to see the details |

If it fails again after you press **Apply again**, one of these appears.

- **Retry was accepted but failed again for the same reason**: the cause is still there. Pressing it again gives the same result. Check the cause in the details, or cancel and approve again on the Confirm card.
- **Retry was accepted but failed for a different reason**: check the new cause in the details.

If **Apply again** is off, the text below is the reason.

| Text | What to do |
|---|---|
| **Cannot retry now · cancel from the [!] details** | Cancel it in the details window |
| **Waiting for conflict resolution review to finish. The job then resumes automatically; status is checked every 5 seconds.** | Finish [Resolve conflicts](conflict.md) |
| **This approval cannot be applied again. Its merge session is already closed.** | Press **Cancel this approval**, then press **Approve** on the Confirm card again |

Sometimes the details window shows an **I reviewed the phase evidence and remaining effects** checkbox and a **Resolution reason** field. You must check it and write a reason before **Confirm effects** and **Abandon recovery** can be pressed.

A red **Auto-approval failed** card means that **Automatic approval** of a Confirm card stopped. Read the reason on the card, go to the Confirm card and press **Approve** yourself.

> [Figure git-push-failed-1] Screen to capture: the **Git operation failed** card in the Git tab, showing the one-line reason, the **Apply again** button and the ! button on the right

## In the run box of the Git tab

The run stops at the push step and shows a reason and buttons.

| Stopped text | Cause | Button to press |
|---|---|---|
| **Push rejected · remote has new commits** | The remote target branch has new commits that are not local | **Sync remote and push**. It merges the remote's new commits into the local target branch and pushes again. If there is a conflict in that merge, a conflict card appears; when you resolve it, the push goes on. [Resolve conflicts](conflict.md) |
| **Push failed · connection lost** | A network problem | **Retry** |
| **No push permission** | The credentials or permissions are not right | Fix the authentication in **Git settings**, then **Retry** |
| **Push rejected · protected branch** | The remote blocks pushes to this branch | Read the lines the remote sent with **View error**, fix it on the remote side, then **Push again** |
| **Push rejected · repository rule violation** | It broke a rule of the remote repository | Same as above |
| **Push rejected · file size limit exceeded** | A large file is included | Same as above |
| **Push rejected · token lacks the Workflows permission** | The token's permissions are not enough | Turn on the Workflows permission of the token, then **Push again** |
| **Push rejected · rejected by the remote** | The remote rejected it for another reason | Read the reason with **View error** |

In the **View error** window you can copy the lines the remote sent. If there is a link, **Open link** appears.

### Roll back the local merge

Use this when the push was rejected because of a remote rule and you need to fix it in the Flow. The icon appears only when it stopped with **protected branch**, **repository rule violation**, **file size limit exceeded**, **token lacks the Workflows permission** or **rejected by the remote**.

**Despite its name, it does not take out only this Flow's merge.** It puts the local target branch back to the same position as the remote. Every commit not uploaded to the remote is taken out of the local target branch. Merges other Flows made but have not pushed, and commits made directly on the target branch, are taken out too. Read the list to the end before you press it.

The icon can be pressed only if you have both the **Git merge** permission and Git write permission (**Git work branch**).

1. Press the **Roll back local merge** icon in the row of buttons below the stopped line.
2. Read the **Merges taken out** list. All commits in this list are taken out. If the list is long and **Only the first (count) are listed · rolling back also removes the commits not shown** appears, commits you cannot see are taken out too.
3. If **Merges of other Flows removed with them** appears, the merges of those Flows are taken out too, and those Flows go back to not being merged into the target branch.
4. Read **Left as is**. The Flow's work branch does not change. The remote does not change either.
5. Press **Roll back**.
6. When **Local merge rolled back · (target) = remote** appears, fix it in the Flow, then run **Through push** again. It starts again from the merge.

If it does not work, **Not rolled back · (reason)** appears.

| Reason | Meaning |
|---|---|
| **The local branch changed after the preview · open again** | The target branch changed after the list was shown. Press the icon again to read the list anew |
| **The remote has new commits too, cannot roll back** | The remote has commits that are not local |
| **Another Flow already took these commits, cannot roll back** | Another Flow's work branch has already taken in the commits that would be removed |
| **Local is not ahead of the remote** | There is nothing to take out |
| **The remote has no such branch** | The remote does not have the target branch |
| **The target branch worktree has changes** **Untracked files are in the way** | The work folder of the target branch has files that are not cleaned up |
| **Another Git operation running** | Try again in a moment |

> [Figure git-push-failed-2] Screen to capture: the run box of the Git tab stopped at the push step, showing **Push rejected · remote has new commits** and the **Sync remote and push** button

## In the **Base apply** tab of the Git window

| What you did | Text shown | What to do next |
|---|---|---|
| **Merge + Push** | **Local (target) still has a merge not pushed to the remote. Merge + Push can push the same merge again (no new merge).** | Press **Merge + Push** again |
| **Merge + Push** | **This merge is not in (target). Check the remote state (Fetch), then try again.** | Press ⟳ (Fetch), then do it again |
| **Push** | **Remote update rejected · local changes preserved** | The local merge stays as it is. Bring the remote in line, then press **Push** again |
| **Push** | **The record changed and was read again. Check, then push.** | Press **Push** again |

If **Push** is off and **Remote state unknown — Fetch, then try again** appears, press ⟳ (Fetch) first. If it shows **Already on the remote**, there is nothing to upload.

## On a phone

**Apply again**, **Cancel this approval** and ! on the **Git operation failed** card also work on a phone. **Go to the check card** appears only on a PC.

## Related pages

- [Merge after approval](merge.md)
- [Resolve conflicts](conflict.md)
- [Connect a repository](connect.md)
- [Commit, update and push](commit-sync.md)
- [When a merge, conflict or publish is blocked](../trouble/merge.md)
