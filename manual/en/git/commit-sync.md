# Commit, update and push

Commit the files changed in a Flow, bring in new changes of the base, and push the result merged into the target branch to the remote. You do all of it in the **Git** tab of the designer's right panel.

A repository must be connected and a Flow must be open. To connect one, see [Connect a repository](connect.md).

## Read the current state

Look at the header at the very top of the Git tab.

- Upper line: the name of the work branch
- Lower line: the Flow branch and the base branch. If there is no Flow, **Project base** and the branch name
- **Refresh** icon on the right: reads the Git status again. While reading, **Loading…** appears.

## Do it all at once with the run box

This is the box at the top of the work area. It runs in order up to the scope you choose.

| Scope | What it does |
|---|---|
| **Commit** | Commit |
| **Through merge** | Commit → update → merge |
| **Through push** | Commit → update → merge → push |

The initial value is **Through push**.

1. Choose the scope.
2. To commit only some files, press **Select files** to unfold the list and adjust the checks. If you do not touch the checks, all changed files are committed.
3. Write a commit message in the message field. The field shows **Commit message · AI writes if blank**. If you leave it empty, the AI writes the message.
4. Press **Run**. The button changes to **Running** and the steps go on in order.
5. A ✓ appears on each finished step. If it is finished but uncommitted files, unmerged commits or unpushed commits remain, **Done · changes remain** appears.

> [Figure git-commit-sync-1] Screen to capture: the run box of the Git tab, with the scope **Through push** chosen and the file and commit counts visible in the step row

Things to know:

- If the update step cannot be done, it does not stop; it is skipped. This happens when it could not fetch from the remote (including failed authentication or connection), when the base has uncommitted changes, when the base has commits that are not on the remote, or when a conflict of another Flow is using the base. **The run goes on to merge and push without the update.** When it is finished, **Update skipped** appears. Hover over that text or over the update step to see the reason. Each reason is explained in [When Git connections or Git work are blocked](../trouble/git.md).
- If there is a conflict in the update step, the run waits. When this conflict is fully resolved, it is committed right away without approval and the remaining steps go on. Read [Resolve conflicts](conflict.md) first.
- For **Through merge** and **Through push**, **Run** is on only if you have the **Git merge** permission. **Commit** needs only Git write permission.
- If other Git work is in progress or a conflict card is shown, the box is locked.

### When the run stopped

The step where it stopped turns red and a one-line reason appears below. Hover over it to see the full sentence and the code. The row of buttons below changes to fit the reason. While it is stopped, the scope, **Select files** and the message field do not appear. To change them, press **Close** to go back to the ordinary box, then press **Run** again.

| Button | What it does |
|---|---|
| **Retry** | Continues from the step where it stopped. The scope and target of the stopped run are used as they are. |
| **Continue** | Continues a run that stopped on a conflict. |
| **Commit and continue** | Commits all remaining changes, then continues. |
| **View files**, **View status**, **Merge details** | Open the **Files**, **Status** and **Base apply** tabs of the Git window. |
| **Git settings** | Opens the **Connect Git** window. |
| **Open Git station** | Opens the Git station. |
| **Close** | Closes the display of the stopped run and goes back to the ordinary box. |

How to fix each reason is in [When Git connections or Git work are blocked](../trouble/git.md). If the remote rejected the push, see [When a push is rejected](push-failed.md); for conflicts, see [Resolve conflicts](conflict.md).

## Do it one step at a time

Press **Individual actions** at the far left of the icon row below the run box. Four rows unfold: **Commit**, **Update**, **Merge** and **Push**. Each row has a status text and an action icon.

### Commit

1. Press the **Commit** icon at the right of the **Commit** row.
2. Check the files to commit.
3. Write a message in the **Commit message** field. Here you cannot leave the message empty.
4. Press ✓.

The row shows **Changed files** and a number. If there are no changes, it shows **Nothing to commit**.

### Update

Puts new changes of the base into the Flow's work branch.

It reads the remote again and then merges the Flow's base branch into the work branch. It is a merge, not a rebase. If the Flow's base is the project's base branch, that branch also moves up to the new commits of the remote.

1. If there are uncommitted changes, commit them first. If any remain, the icon is off. When the row shows **Base changes (count)**, **commit first** appears next to it.
2. Press the **Update** icon at the right of the **Update** row. It runs right away without a confirmation window.
3. Check the result in the line below.

| Result | Meaning |
|---|---|
| **Just now · Updated** | The base changes are in the work branch. |
| **Just now · Already up to date** | There was nothing to bring in. |
| **Just now · Conflict · resolve in the card above** | There is a conflict. See [Resolve conflicts](conflict.md). When an update conflict is fully resolved, it is committed to the work branch right away without approval. |

If anything was brought in, a finished Task card named **Pull (branch)** appears on the canvas. See [Card kinds](../cards/kinds.md).

You can press the icon even if the row shows **Nothing to update**. The number in the row is the last value read, and new commits on the remote are known only by updating.

If the update fails, the reason appears in the **Just now** line. Unlike the run box, it is not skipped here. Look up the reason in the update table of [When Git connections or Git work are blocked](../trouble/git.md).

### Merge

Puts the commits of the work branch into the target branch. It does not push.

1. Press the **Merge** icon at the right of the **Merge** row.
2. Choose a branch in **Target**. The work base has a **base** mark.
3. Press ✓. It merges right away without a confirmation window.

Uncommitted files are not included in the merge. The row shows **(count) uncommitted excluded**. If there is nothing to merge, it shows **Nothing to merge**.

### Push

Uploads the result merged into the target branch to the remote. It does not upload the work branch as it is.

**It is not only this Flow's merge that goes up.** It uploads everything up to the current end of the local target branch. If that branch has more commits that are not on the remote, they go up too. Examples are merges other Flows made but did not push, and commits made directly on the target branch. The push step of the run box and **Push** in the Git window are the same.

1. Press the **Push** icon at the right of the **Push** row.
2. Check the number of commits to upload in **Commits (count) → origin/(target)**. If there are more than you expect, other commits are mixed in.
3. Press ✓. It uploads right away without a confirmation window.

If there is nothing to upload, the row shows **Nothing to push**.

If the remote rejects it, see [When a push is rejected](push-failed.md). **Roll back local merge**, which takes out a local merge that could not be uploaded, is explained there too. It takes out not only this Flow's merge but every commit that is not on the remote.

The merge that follows an approval is in [Merge after approval](merge.md).

## Work with files in the Git window

Press **Diff** in the icon row of the Git tab to open the Git window. To choose files, stage and commit them, use the **Files** tab.

> [Figure git-commit-sync-2] Screen to capture: the **Files** tab of the Git window, with a few files in each of the **Changes** and **Staged** sections and the commit row visible at the bottom

### View changed files

- The **Changes** section shows changes in progress and new files, and the **Staged** section shows staged files, by folder.
- Filter the list with the **Search files** field and the **Change type** selection box. The types are **All**, **Modified**, **Added**, **New file**, **Deleted** and **Not operable**.
- Press a file name to go to the **Diff** tab and see a line-by-line comparison. Press **Back to list** to return.

### Stage and commit

1. Press **Stage** in the file's row. For several files, check them and press **Stage** at the top. For all of them, press **Stage all**.
2. If you staged one by mistake, press **Unstage** in the file's row.
3. Write a message in the **Commit message** field at the bottom.
4. Press **Commit**. The confirmation window **Worktree commit** opens.
5. Press **Commit** in the confirmation window. To go back, press **Back**.

This commits only the staged files. It does not merge or push.

Press the AI button next to the message field (tooltip **AI commit message draft — does not commit**) to put a draft message in the field. It does not commit.

### Revert changes and delete new files

- Existing file: press **Revert** in the file's row. Press **Revert** in the confirmation window **Revert file changes** to go back to the last commit. Your work in the file is lost.
- New file: press **Delete** in the file's row. Press **Delete** in the confirmation window **Delete new file** to delete the file. This cannot be undone.

### Files you cannot touch

| Mark | Meaning |
|---|---|
| 🔒 | A file managed by FlowGate. You cannot change it directly. |
| **Tool artifact** | A file left by a tool. It is not committed. |
| ⚠ | It could not be checked whether this is a managed file. |
| **Unsupported** | A change that is not supported. |

## Choose a merge target and push in the Git window

Do this in the **Base apply** tab.

1. Choose a branch in **Merge into**. The work base has **(default)** after its name. If you choose another branch, **This target differs from the work base.** appears.
2. To read the remote state again, press **Fetch**. **Remote information refreshed (working files unchanged).** appears.
3. To push as well, turn on **Push after merge**. It is off at first.
4. Press **Merge** or **Merge + Push**. The confirmation window shows the number of commits and the target.
5. Press the button with the same name in the confirmation window.

If a result was merged but not pushed, a **Not on remote** row and a **Push** button appear at the bottom of the tab. Press **Push**, then press **Push** in the confirmation window **Push merge result**. This **Push** also uploads all unpushed commits on the local target branch.

If a button is off, the reason is in the line below the button or in the tooltip. How to fix each reason is in [When Git connections or Git work are blocked](../trouble/git.md).

## Compare with the target branch

The **Diff** tab shows the list of files changed against the target chosen in the **Base apply** tab.

- Search with the **Search files** field. Turn pages with **Previous** and **Next**.
- Press a file to see a line-by-line comparison against the target.
- If there are no changes, **No changes** appears; if there is no target, **No merge target** appears.

The **Status** tab shows the numbers of **Changed files**, **Staged** and **Unmerged commits**, and **Worktree**, **Flow base**, **Merge target** and **State**. There is nothing to press.

## When the base has uncommitted changes

If the project's base work folder has uncommitted changes, an **Uncommitted changes** card appears below the header of the Git tab. If there are many files, unfold them with **Show (count) more**.

- To commit, write a message in the **Commit message** field and press **Commit**. There is no confirmation window.
- To discard, press **Revert all**, then press **Revert all** in the confirmation window. Changes go back to the last commit and new files are deleted. Deleted new files cannot be recovered.

The buttons on this card work only when your project role is administrator. For reviewers and view-only members the buttons are off. For developers the buttons are on, but pressing one shows **Permission denied**.

## On a phone

- Use the same run box and **Individual actions** in **Git** in the bottom menu.
- The Git window covers the whole screen. It works the same as on a PC.

## Related pages

- [A tour of the Git screens](overview.md)
- [Merge after approval](merge.md)
- [Resolve conflicts](conflict.md)
- [When a push is rejected](push-failed.md)
- [When Git connections or Git work are blocked](../trouble/git.md)
