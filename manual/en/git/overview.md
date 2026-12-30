# A tour of the Git screens

Git work is done in three places. First see what you do in each one.

| Place | What you do there | How to open it |
|---|---|---|
| Git tab | Commit the changes of the open Flow, bring in changes of the base, merge into the target branch and push to the remote. You also connect the repository here. | The **Git** tab in the designer's right panel |
| Git window | Stage files one by one, compare changes and choose the merge target. | **Diff** in the icon row at the bottom of the Git tab |
| Git station | View the project's branches and commit graph, and create, merge and delete branches. Fetch and push the base branch. You can also switch to another project and change **Git settings**. | **Git station** in the icon row at the bottom of the Git tab |

> [Figure git-overview-1] Screen to capture: the **Git** tab open in the designer's right panel, with the header, the run box and the icon row at the bottom all visible

## Open the Git tab

1. Open a project and a Flow in the designer.
2. Press the **Git** tab in the right panel. You can also press **Window** › **Git** in the menu.

If you closed the tab, **Window** › **Git** in the menu opens it again.

From the top, the Git tab shows the following.

- Header: the name of the work branch and the base branch. Read it again with the **Refresh** icon on the right.
- Notice cards: appear when the base has uncommitted changes or there is a conflict.
- Work area: the run box, **Individual actions** and the icon row. It appears only when a repository is connected and a Flow is open.

If no repository is connected yet, only **Git not connected** and the **Connect Git** button appear. See [Connect a repository](connect.md).

## Open the Git window

Press **Diff** in the icon row at the bottom of the Git tab. A window titled **Git** opens. It has four tabs.

| Tab | What you do there |
|---|---|
| **Files** | View changed files, stage, revert, commit |
| **Base apply** | Choose the merge target, refresh remote information, merge and push |
| **Diff** | See the list of changes against the target branch and compare file by file |
| **Status** | See the number of changed files, staged files and unmerged commits |

This window closes when you switch the Flow or project. For details see [Commit, update and push](commit-sync.md).

## Open the Git station

- Press **Git station** in the icon row at the bottom of the Git tab. It opens as a small window.
- Press **Menu** › **Screens** › **Git station** in the taskbar. It opens as a tab.

A project must be open. A Flow does not have to be. For details see [Git station](station.md).

**Git** in the left menu is not ready yet.

## Names in each place

Most work has the same name everywhere. Taking in new changes has a different name in each place.

| What it does | Git tab | Git window | Git station |
|---|---|---|---|
| Put the commits of one branch into another | **Merge** | **Merge** | **Merge** |
| Upload to the remote repository | **Push** | **Push** | **Push** |
| Only read the remote information again | — | **Fetch** | — |
| **Update** in the Git tab, **Fetch** in the Git station | Puts new changes of the base into the Flow's work branch. | — | Takes new commits of the remote into the project's base branch. It only moves forward and does not merge. |

There are two things to know.

- **Push** in the Git tab does not upload the work branch as it is. It uploads the result merged into the target branch to the target branch on the remote. If the local target branch has other commits not uploaded yet, they go up too.
- **Fetch** in the Git window only refreshes the remote information. Work files and local branches do not change.

## Who can do what

This is by the default permissions of the project roles. Without the permission, the button is off or does not appear.

| What | Permission needed | Administrator | Developer | Reviewer | View only |
|---|---|---|---|---|---|
| View Git status, changes and the graph | **View Git** | O | O | O | O |
| Stage, commit, update, **Fetch** | **Git work branch** | O | O | — | — |
| Merge, push, merge in the Git station | **Git merge** | O | — | O | — |
| Connect a repository and **Git settings**; new branch, import and delete in the Git station | **Save project settings** | O | — | — | — |

- Without write permission, the **Run**, commit and update buttons in the Git tab are off without any text. **Files** in the Git window shows **Read-only**.
- Without merge permission, the merge and push rows show **No merge permission** or a sentence that tells you your role.
- If you choose **Through merge** or **Through push** as the scope in the run box, **Run** is on only if you also have the **Git merge** permission.

## On a phone

- Press **Git** in the bottom menu. The **Git station** row is at the very top, and below it is the same Git tab content as on a PC.
- If no Flow is chosen, **Open a flow first.** appears.
- The Git window and the **Connect Git** window cover the whole screen.
- The run box, **Individual actions** and the Git window work the same as on a PC.

## Related pages

- [Connect a repository](connect.md)
- [Commit, update and push](commit-sync.md)
- [Git station](station.md)
- [Merge after approval](merge.md)
- [When Git connections or Git work are blocked](../trouble/git.md)
