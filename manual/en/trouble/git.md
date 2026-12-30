# When Git connections or Git work are blocked

Look up the text shown on the screen in the tables below. Merge conflicts and Git work that failed after an approval are in [When a merge, conflict or publish is blocked](merge.md).

## When a repository cannot be connected

These texts appear in the **Connect Git** window. The steps for connecting are in [Connect a repository](../git/connect.md).

| Symptom | Cause | How to fix it |
|---|---|---|
| The **Connect Git** button cannot be pressed. | Your project role has no Git write permission. | Ask a project administrator to connect it. |
| **Enter the repository URL and Base branch.** | One of the two fields is empty. | Fill in both fields and press it again. |
| **Check the repository URL format.** | The address does not start with `http://`, `https://` or `ssh://` and is not in the form `user@host:path`. | Correct the address. |
| **Authentication failed. Check the username and access token.** | The remote repository refused the login. | Correct the **Username** and **Access token** and press **Test connection** again. |
| **Could not reach the remote repository. Check the repository URL.** | The server could not reach that address. | Check the address. Ask an administrator whether the server can reach it. |
| **The connection test failed.** | It failed for a reason other than the two above. The screen does not show the details. | Check the values and press it again. If it continues, tell the server administrator. |
| **You do not have permission to change the Git settings of this project.** | You have no permission to save project settings. This applies to the developer role. | A project administrator connects it. |
| **The server did not accept the values. Check what you entered.** | The server refused the values. An address with an account or token inside it is refused. | Remove the account and token from the address and enter them in the **Username** and **Access token** fields. |
| **Could not reach the server.** | The browser could not reach the server. | Check the connection and press it again. |
| **Could not save the Git settings.** | The test passed but saving failed. | Press **Connect** again. If it continues, tell the server administrator. |
| **The settings were saved, but preparing the repository failed. Prepare the repository again.** | The settings were saved and only preparing the repository failed. | Press **Prepare repository again**. If a value is wrong, correct it and press **Connect**. |
| **The settings were saved, but other Git work is running, so the repository was not prepared. Try again shortly.** | Other Git work is using the repository. | Press **Prepare repository again** after a moment. |
| **The settings were saved, but you do not have permission to prepare the repository.** | You have no permission to prepare the repository. | Ask a project administrator. |
| **Could not load the existing Git settings. Enter the values yourself.** | The saved settings could not be read when the window opened. | Enter the values yourself, or close the window and open it again. |
| **Could not read Git status** in the Git tab | The Git state could not be read. | Press **Retry** on the card. |
| **Git is not configured** in **Git** of the project settings | There are no saved Git settings. | Connect with **Git settings** at the top of that screen. You can also use **Connect Git** in the **Git** tab of the designer. |
| **Git settings** in the project settings or the Git station cannot be pressed. | You have no permission to save project settings. | Ask a project administrator. |

## When the run box has stopped

One line of reason appears below the step that stopped. Hover over it to see the long sentence and the code. How to use the run box is in [Commit, update and push](../git/commit-sync.md).

> [Figure trouble-git-1] Screen to capture: the run box stopped at the update step, showing the red step, the one-line reason and the row of buttons at the bottom

### The commit step

| Symptom | Cause | How to fix it |
|---|---|---|
| **Uncommitted files present** | Uncommitted changes were left before the update or merge. | Press **Commit and continue**. To sort them one by one, use **View files**, then press **Retry**. |
| **Commit message required (AI writing off)** | You left the message empty but there is no AI to write it. | The stopped box has no message field. Press **Close** to go back to the normal box, write the message yourself and press **Run** again. |
| **No files selected**, **Nothing staged** | No file to commit is selected. | Press **Close** to go back to the normal box, check the files to commit in **Select files** and press **Run** again. What you select in the Git window opened with **View files** does not change the selection of the run box. |
| **Files changed during run** | Work files changed while it was running. | Check them with **View files** and press **Retry**. |
| **Commit failed · lock file left**, **Commit failed · branch lock left**, **Commit failed · Git timed out**, **Commit failed · Git error** | The commit failed in the repository on the server. | Press **Retry** after a moment. Check the state with **View status**. |

### The update step: when it is skipped, not stopped

The run box does not stop for the reasons below. It skips only the update and goes on to the merge and push. At the end **Update skipped** appears, and hovering over that text or the update step shows the reason below. There is no **Retry** button. **The merge and push were done without the new changes of the base**, so fix the cause and update again.

When you pressed **Update** in **Individual actions**, it is not skipped and the same reason appears on the **Just now** line.

| Reason text | Cause | How to fix it |
|---|---|---|
| **Fetch failed · check credentials or network** | It could not fetch from the remote repository. | Fix the cause, then press **Update** in **Individual actions** or press **Run** again. For credentials see [Connect a repository](../git/connect.md). |
| **Remote authentication failed · check Git settings** | The remote refused the saved username or token. | Same as above |
| **Could not reach the remote · check the network**, **Remote did not answer (timeout) · failed after automatic retries** | The server could not reach the remote repository. The server has already tried again a few times by itself. | Check the network, then update again. |
| **Overlapped another fetch · retry**, **Lock file left · retry shortly** | Other work overlapped in the same repository. | Update again after a moment. |
| **Base has uncommitted edits** | The project base has uncommitted changes. | Press **Commit** or **Revert all** on the **Uncommitted changes** card of the Git tab, then update again. |
| **Base has commits not on remote** | The local base has commits that are not on the remote and the remote has new commits too, so the base cannot be moved up to the remote position. | See "When the base and the remote have diverged" below. |
| **Work base unconfirmed · admin check needed**, **Work base history mismatch**, **Work base reset or rewritten**, **Work base record failed** | The record of the base point where the Flow started has a problem. | Tell an administrator. |
| **Another Flow's conflict holds the base** | Resolving a conflict of another Flow is using the base. | Find the Flow marked **Conflict** in the Git station. Update again after that conflict is finished. |

### The update step: when it stops

| Symptom | Cause | How to fix it |
|---|---|---|
| **Unfinished update open** | An earlier update or conflict is still open. | If there is a conflict card above, finish it there. If there is no card, press **Close**, then press **Abort session** on the locked box and **Confirm abort · press again**. |
| **Workspace files block the update** | Files in the work folder overlap files to be received. | Commit or delete those files in **View files** and press **Retry**. |
| **Update conflict · pick an AI to resolve it and the run continues** | A conflict occurred in the update. The run has not stopped but is waiting. | Resolve it on the conflict card attached to the box. When everything is resolved, it is committed right away without approval and the merge and push continue. Read [Resolve conflicts](../git/conflict.md) first. |
| **Conflict** | A run stopped by a conflict is left. | If a conflict card is shown, resolve it there. If there is no card, press **Continue**. |
| **Conflict session aborted** | You aborted the conflict the run was waiting for without resolving it. | Press **Retry**. It checks again from the start. |

### The merge and push steps

| Symptom | Cause | How to fix it |
|---|---|---|
| **Fetch failed**, **Remote authentication failed**, **Could not reach the remote**, **Remote did not answer**, **Overlapped another fetch**, **Lock file left** | The remote state could not be read before the push. Unlike the update step, the push step stops instead of skipping. | For an authentication problem, press **Git settings**, enter the token again, press **Connect**, then press **Retry**. For the others, press **Retry** after a moment. |
| **Merge blocked now**, **Push blocked now** | A merge or push is not possible in the present state. | Press **Merge details** and see the reason in the **Base apply** tab. |
| **No merge result** | There is no merge record to push. | Run again from the merge. |
| **Update result unconfirmed**, **Commit result unconfirmed**, **Merge result unconfirmed**, **Push result unconfirmed** | The request was sent but the result could not be confirmed. | Check the real state with **View status** or **Merge details**, then press **Retry**. |
| **No push permission** | The token has no write permission or authentication failed. | Change the token in **Git settings** and press **Retry**. |
| A line beginning with **Push rejected · …** | The remote repository rejected the push. | See [When a push is rejected](../git/push-failed.md). |

### At any step

| Symptom | Cause | How to fix it |
|---|---|---|
| **Conflict / update in progress** | A conflict or update is open. | Go on in the card above. |
| **Git unavailable on server** | Git cannot be used on the server. | Tell an administrator. |
| **Could not read Git status** | The Git state could not be read. | Press **Refresh** in the header, then **Retry**. |
| **Server unreachable** | The browser could not reach the server. | Check the connection and press **Retry**. |
| **No permission** | You have no permission for this action. | Ask a project administrator for the permission. |
| **Request failed**, **Unknown reason** | It is a failure the screen does not know. | Hover to check the code and press **Retry**. If it continues, tell an administrator the code. |

### When the run box is locked

| Symptom | Cause | How to fix it |
|---|---|---|
| **Running** on the box | Another Git action is in progress. | Wait until it finishes. |
| **Another Git operation running** on the box | Other Git work is running in the same project. | Wait. If this happens during a run, the run does not stop. It waits and continues by itself. If **Another Git operation running** or **Waiting for another Git operation** appeared on the **Just now** line, press it again after a moment. |
| **AI task in progress**, **AI run active · Git locked** on the box | An AI is working in this Flow, so Git is locked. | Wait until the AI run finishes. If this happens during a run, the run does not stop. It waits and continues by itself. |
| **Branch merge in progress** on the box | A merge in the Git station is in progress or stopped at a conflict. | Wait until the merge finishes. If it stopped at a conflict, press **Abort** on the red band of the station. The station has no screen for resolving conflicts. [Git station](../git/station.md) |
| **Resolving conflict** on the box | A conflict card is shown. | Resolve the conflict first. See [Resolve conflicts](../git/conflict.md). |
| **Open Git session** and **End this session to commit, update, merge or push** | An unfinished Git session is left. | Press **Abort session**, then **Confirm abort · press again**. You need the **Git merge** permission. |
| **Git actions unavailable now** | The server is blocking Git work now. | Tell an administrator the code that follows it. |

## When buttons in the Git window are off

The reason appears on one line below the button or in its tooltip.

| Symptom | Cause | How to fix it |
|---|---|---|
| **Read-only** | You have no Git write permission or the Flow is read-only. | Ask a project administrator for the permission. |
| **Not allowed: your role in this project is (role) (Reviewer or higher is required).** or **No merge permission** | You have no permission to merge and push. | Ask a project administrator for the permission. |
| **No permission** | The server refused because you have no permission. After that all write buttons are off. | Check your permission. |
| **No workspace**, **No workspace (group cleaned up)** | The work folder of the Flow was cleaned up, or the Flow was created before the repository was connected. | In this Flow you can only use **Fetch** and a remaining **Push**. |
| **Conflict / update in progress — continue in the card above** | A conflict or update is open. | Finish it on the card in the Git tab. |
| **AI run active · Git changes locked**, **Held by an AI task**, **Graph run working** | This Flow is running. | Try again after the run finishes. |
| **Branch merge in progress** | A merge in the Git station is in progress or stopped at a conflict. | Wait until it finishes. If it stopped at a conflict, press **Abort** on the red band of the station. The station has no screen for resolving conflicts. |
| **Approval apply running** | The Git work after an approval is running. | Wait until it finishes. |
| **Git inactive** | Git of the project is off. | Connect a repository. |
| **Nothing staged** | There is no staged file. | Stage a file. |
| **Protected files that cannot be committed are staged — unstage all first** | A protected file is staged. | Press **Unstage all** and stage only the files you need again. |
| **Enter a commit message** | The message field is empty. | Write a message. |
| **No default AI set** | There is no AI to draft the commit message. | Write the message yourself. |
| **Could not read the merge judgment** | It could not be read whether a merge is possible. | Press **Refresh** in the header of the Git tab. |
| **No merge target** | There is no target branch to choose. | Check the branch list in the Git station. |
| **(count) uncommitted changes — commit or revert them first** | There are uncommitted changes. | Commit or revert them in the **Files** tab. If protected files are among them, ask an operator or administrator to clean them up, as the sentence says. |
| **No commits to apply** | There are no commits ahead of the target. | Nothing to do. |
| **Already merged — publish it with Push below** | The merge is done and only the remote does not have it yet. | Press **Push** below. |
| **Another Git operation is running** | Other Git work is running in the project. | Try again after a moment. |
| **A conflict of another group holds the Base** | A conflict of another Flow is using the base. | Try again after that conflict is finished. |
| **Approval apply result pending**, **Git operation needs recovery** | The Git work after an approval has not finished. | See [When a merge, conflict or publish is blocked](merge.md). |
| **Merge target unavailable** | The chosen target branch cannot be used. | Choose another target. |
| **Remote state unknown — Fetch, then try again** | The remote state could not be checked. | Press **Fetch**, then try again. |
| **Push possible after the running Git operation** | Other Git work of this Flow has to finish first. | Wait, then press **Refresh**. |
| **Unavailable** and a code | It is blocked for a reason the screen does not know. | Tell an administrator the code. |

## Notices after an action

They appear on the **Just now** line of the Git window and the Git tab.

| Symptom | Cause | How to fix it |
|---|---|---|
| **Connection failed** | The server could not be reached. | Press it again. |
| **The files changed and were read again. Check and run it again.** | The state of the files changed while you were pressing. | Check the list and press it again. |
| **A protected file cannot be handled. Read again.** | It is a protected file. | It cannot be handled on this screen. |
| **Use delete, not revert, for a new file.** | You pressed revert for a new file. | Press **Delete**. |
| **Use revert, not delete, for an existing file.** | You pressed delete for an existing file. | Press **Revert**. |
| **Protected files that cannot be committed are staged.** | A protected file is staged. | Press **Unstage all**. |
| **An unsupported change is staged; it cannot be committed.** | An unsupported change is staged. | Unstage that file. |
| **The AI did not answer in time.**, **The AI could not make a draft.**, **The AI answer could not be read.** | The draft of the commit message could not be made. | Press it again or write the message yourself. |
| **Another Git operation is running. Try again shortly.** | Other Git work is running. | Try again after a moment. |
| **Waiting for another Git operation · refresh to check** | The request is in line behind other work. | Do not press it again. Check the result with **Refresh**. |
| **The workspace state changed. Read again.** | The state changed meanwhile. | Check it again and press it. |
| **The judgment changed. Check again.** | The merge judgment changed after the confirmation window opened. | Press **Merge** again. |
| **Remote update rejected** | The remote rejected the push. | Follow the text after it. See [When a push is rejected](../git/push-failed.md). |
| **Remote update rejected · local changes preserved** | The remote rejected the push. The local merge is still there. | See [When a push is rejected](../git/push-failed.md). |
| **The record changed and was read again. Check, then push.**, **The record to push changed. Check again.** | The merge record you were about to push changed. | Look at the list again and press **Push**. |
| **There are no commits to merge.** | There is nothing to merge. | Nothing to do. |
| **Already merged — publish it with Push below.** | The merge is already done. | Press **Push** below. |
| **The Git operation failed.**, **Git is not available on the server.** | Git work failed on the server. | Try again. If it continues, tell an administrator. |
| **Conflict · resolve in the card above** | A conflict occurred in an update or merge. | See [Resolve conflicts](../git/conflict.md). |
| **The request failed.** and a code | It is a failure the screen does not know. | Tell an administrator the code. |

## When the comparison of changes is not shown

| Symptom | Cause | How to fix it |
|---|---|---|
| **Work base needs checking — the work base diff of this file cannot be shown.** | The work base of the Flow could not be confirmed. | Only the comparison is missing. The screen also shows **Stage and commit still work.** |
| **File not found (already cleaned up, or a file that is not listed).** | The file is gone or is not listed. | Press **Back to list**. |
| **Cannot compare with this target.** | It cannot be compared with the chosen target branch. | Choose another target in the **Base apply** tab. |
| **Could not read** | The server could not be reached. | Press **Read again**. |
| **Binary file — the contents are not compared.**, **The file is too large to show.** | The contents of this file cannot be compared and shown. | This is not an error. |
| **Could not read the comparison list.** | The list of changes could not be read. | Press **Retry**. |

## When the **Uncommitted changes** card appears

| Symptom | Cause | How to fix it |
|---|---|---|
| The **Uncommitted changes** card below the header of the Git tab | The work folder of the project base has uncommitted changes. | Write a **Commit message** and press **Commit**. To throw them away, press **Revert all**. |
| Pressing **Commit** or **Revert all** on the card shows **Permission denied** | You have no permission to save project settings. | A project administrator handles it. |
| **Another AI run is cleaning up the Base changes** | Another AI run is sorting out the base changes. | Wait until that run finishes. |
| **There are 200+ new files, so the full list is not available** | There are too many new files to handle on the card. | Ask an administrator to clean them up. |
| **The new files changed since they were read. Please check again.** | The new files changed after the confirmation window opened. | Check the list again and press it. |
| **Some files could not be processed** | Some files could not be reverted. | Check the remaining files and press it again. |

## When you are blocked in the Git station

How to use the station is in [Git station](../git/station.md).

### Opening and reading

| Symptom | Cause | How to fix it |
|---|---|---|
| **Git station** in the taskbar menu cannot be pressed. | No project is open in the designer. | Open a project first. |
| **Permission denied.** | You have no permission to view Git of this project or to do that action. | Ask a project administrator for the permission. |
| **The repository has not been imported yet.** | The repository is not ready on the server. | Press **Git settings** in the title row and finish [Connect a repository](../git/connect.md). |
| **Could not complete. Please retry.** | It is a failure whose cause the screen does not tell. | Press **Refresh** and try again. If it continues, tell an administrator. |
| A button or menu item is not shown. | You have no permission for that action. | See the permission table in [Git station](../git/station.md). |

### Fetch and push

| Symptom | Cause | How to fix it |
|---|---|---|
| **No remote** | Git of the project is off or there is no repository address. | Connect a repository. |
| **Cannot fetch** in the **Fetch** window | The remote was read, but the base branch could not be moved up to the remote position. Fetch in the station only moves the base forward and does not merge. This happens when the base has uncommitted changes or has diverged from the remote. | For uncommitted changes, sort them out on the **Uncommitted changes** card of the Git tab, then press it again. If the number next to `↑` in the window is 1 or more, it has diverged. See "When the base and the remote have diverged" below. |
| The push button cannot be pressed and shows **Fetch first** | The remote base has commits not fetched yet. | Press **Fetch** first. If the fetch ends with **Cannot fetch**, see the row above. |
| **Fetch before you can push** in the right column | The base and the remote have diverged. There are both commits only on the local side and commits only on the remote. | Pressing **Fetch** does not solve it. See "When the base and the remote have diverged" below. |
| The push button is dimmed. There is no reason text. | There are no commits to push. | Nothing to do. |
| **Remote update rejected** | The remote rejected the push. The station does not show the detailed reason. | Read the state again with **Refresh**. If the push button shows **Fetch first**, fetch first. If it continues, tell an administrator. |
| **The Git operation needs recovery.** | There is unfinished Git work of an approval. | See [When a merge, conflict or publish is blocked](merge.md). |
| **The state changed and was read again.** | The state of the repository changed meanwhile. | Try again after **Refresh**. |
| **Waiting for another Git operation · refresh to check** | The request is in line behind other Git work. | Do not press it again. Wait, then check the result with **Refresh**. |

#### When the base and the remote have diverged

The project base branch has both commits only on the local side and commits only on the remote. In the run box of the Git tab, **Base has commits not on remote** appears as the reason of **Update skipped**. In the station, **Fetch before you can push** appears, and **Fetch the base first** appears in the merge window.

- **Fetch** in the station does not solve it. Pressing it shows **Cannot fetch**.
- The station has no button that merges the commits of the remote into the base.
- If the commits only on the local side are ones a Flow merged into the base from the Git tab and did not push, open that Flow, set the scope to **Through push** in the run box of the Git tab and press **Run**. If the push step stops with **Push rejected · remote has new commits**, press **Sync remote and push**. It merges the new commits of the remote into the local base and then pushes, so they are no longer diverged. This button is only in the run box. [When a push is rejected](../git/push-failed.md)
- If there is no such Flow, you cannot use this method. **Sync remote and push** works only when that Flow has a record of merging into that branch. In that case, tell the person who manages the server.

### New branches and import

| Symptom | Cause | How to fix it |
|---|---|---|
| **A branch with this name exists.** | The name is taken. | Use another name. |
| **This name cannot be used.** | The name starts with `fg/` or cannot be used, like `HEAD`. | Use another name. |
| **Not a valid branch name.** | It does not follow the rules for branch names. | Correct the name. |
| **Could not import the branch.** | The remote branch could not be brought to the local side. | Try again after **Refresh**. |
| **Branch not found** | The branch disappeared meanwhile. | Press **Refresh**. |

### Merge and delete

| Symptom | Cause | How to fix it |
|---|---|---|
| **Choose the branches** | You have not chosen the branch to merge or the branch to receive it. | Choose both. |
| **This branch is being merged**, **Merge in progress** | That branch is held by an unfinished merge. | If it is in progress, wait until it finishes. If it stopped at a conflict, press **Abort** on the red band. In the station you cannot finish the merge by resolving the conflict. |
| **No commits to merge** | The branch to merge has no commits that the receiving branch lacks. | Check the direction with **Swap**. |
| **Fetch the base first** | The receiving branch is the project base and has diverged from the remote. | **Fetch** on the bar does not solve it. See "When the base and the remote have diverged" above. |
| **The target branch has diverged from the remote.** | The receiving branch has diverged from the remote. | It cannot be solved in the station. Tell an administrator. |
| **The target branch has uncommitted changes.** | The receiving branch has uncommitted changes. | Commit or revert those changes, then try again. |
| **Overlaps new files of the target branch.** | It overlaps new files in the work folder of the receiving branch. | Sort out the overlapping new files, then try again. |
| **In use** | Other work is using that branch. | Try again after that work finishes. |
| **Being applied; it cannot be aborted.** | The result of the merge is being applied. | Wait until it finishes, then press **Refresh**. |
| **Delete** is dimmed with **Has unmerged commits** or **Unmerged commits: (count)** | It has commits that are not in the project base branch. Even if they are merged into another branch, this stays as long as they are not in the base. | Merge it into the project base branch first. |
| **Delete** is dimmed with **Default merge target**, **Start point of other work**, **In use** or **Open in another work folder** | That branch is being used. | Delete it after that use ends. |
| **Another folder is in its place.**, **Could not clean up the work folder.** | The work folder could not be cleaned up on the server. | Try again. If it continues, tell an administrator. |

## Related pages

- [A tour of the Git screens](../git/overview.md)
- [Connect a repository](../git/connect.md)
- [Commit, update and push](../git/commit-sync.md)
- [Git station](../git/station.md)
- [When a merge, conflict or publish is blocked](merge.md)
