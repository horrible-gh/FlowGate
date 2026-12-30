# Git station

See the project's branches and commit graph on one screen. Create, merge and delete branches, and fetch and push the project's base branch. You can use it whenever a project is open, even if no Flow is open.

## Open it

| How | How it opens |
|---|---|
| **Git station** in the icon row at the bottom of the designer's **Git** tab | Small window |
| **Menu** › **Screens** › **Git station** in the taskbar | Tab |

- Press **Open as tab** in the title bar of the small window to move it to a tab. Press **Open in small window** in the tab header to make it a window again. You cannot have the window and the tab open together.
- Press **Full screen** in the small window to fill the screen. Press **Original size** to go back.
- If no project is open, the menu item cannot be pressed.

> [Figure git-station-1] Screen to capture: the small Git station window, showing the project list and **Git settings** in the title bar, the **Branches** column on the left, the **Graph** column in the middle and the **Selection** column on the right

## Switch the project and Git settings

The title bar has a project list and a **Git settings** button. When it is open as a tab, they are in the tab header.

- The list shows the projects you have open. At first it is the project shown in the designer.
- Choosing another project does not change the project shown in the designer. The choice is dropped when you close the station or move to yet another project in the designer.
- Press **Git settings** to open the **Connect Git** window of the chosen project. When you save, the station reads everything again. For how to fill in the fields, see [Connect a repository](connect.md).
- Without the **Save project settings** permission, **Git settings** cannot be pressed.

## Read the screen

If the window is wide, there are three columns. If it is narrow, only the graph is shown, and the icons at both ends of the bar bring up the side columns.

### Left: **Branches**

Branches are shown in groups.

| Group | What is in it |
|---|---|
| **Base** | The base branch chosen now |
| **Ordinary** | Ordinary local branches |
| **Remote** | Branches that are only on the remote |
| **Managed by FlowGate** | Branches of Flows. Fully merged Flows are folded under **Merged**, and old Flows under **Older Flows**. |

- Search by name or Flow title in the **Find branches** field.
- Press a row to select that branch or Flow; its details appear in the right column.
- Open the menu with ⋯ at the end of a row (**Actions**) or the right mouse button.
- The `↑` and `↓` numbers at the right of a row are how many commits it is ahead of and behind what it is compared with.

### Middle: **Graph**

- **By Flow**: shows one merge into the base branch, or one branch standing beside it, as one row. This is the initial value.
- **All commits**: shows commits one per row.
- Press **Expand** in front of a folded row to see the commits inside it.
- Press the base branch name in the bar to change the base branch.
- Press the **Refresh** icon to read again; **Refreshed** appears.
- If there are old branches, an **Older branches** button appears at the very bottom of the graph.

These are the states shown on a row.

| Mark | Meaning |
|---|---|
| **Conflict**, **Creation failed**, **Merging**, **Waiting to merge**, **In progress**, **Merged** | The current state of that branch or Flow. |
| **Not pushed** | A commit that is here but not on the remote. |
| **Not fetched yet** | A commit that is on the remote but not here. |

### Right: **Selection**

Shows the details and buttons of the selected branch, Flow or commit.

- Branch: **Yes** or **No** in **Remote**, **Last commit** and the commit list. Of the buttons **Merge**, **New branch** and **Import locally**, only those you can use appear.
- Flow: **Status**, **Parent branch** and the commit list. Press **Open in Designer** to open that Flow in the designer. If another project is chosen in the station, it opens as a Flow of that project.
- Commit: press **Copy hash** to copy the commit hash.

## Create a new branch

1. Press **New branch** in the left column. You can also press **New branch from here** in a branch's menu.
2. Write the **Name**.
3. Choose a branch in **Start point**.
4. Press **Create**. **Created (name)** appears and the new branch is selected.

Names that start with `fg/`, and `HEAD`, cannot be used.

## Bring a remote branch to local

1. Select a branch in the **Remote** group.
2. Press **Import locally**. It runs right away without asking.
3. **Imported (name)** appears and it is selected as a local branch.

## Merge branches

1. Press **Merge** in a branch's menu or in the right column. On the base branch it is named **Merge into here**.
2. Choose the **Branch to merge** and the **Receiving branch**. If the direction is the wrong way round, press **Swap** in the middle.
3. To upload to the remote as well, check **Push too**. It is off at first.
4. Press **Merge**.

> [Figure git-station-2] Screen to capture: the small **Merge** window with **Branch to merge** and **Receiving branch** chosen and the number of commits visible in the middle

- You can choose branches in the **Base** and **Ordinary** groups. Branches of Flows are not merged here.
- If the button cannot be pressed, the reason appears to the left of it.
- If there is a conflict, the window closes and **Conflicts: (count)** appears. A red band **Merge conflicts: (count)** appears above the graph.

### Give up a merge stopped by a conflict

The station has no screen for resolving conflicts. To undo a stopped merge, do this.

1. Press **Abort** in the red band.
2. Press **Abort** in the confirmation window. **Merge aborted** appears and the band disappears.

For a Flow's conflict, open that Flow with **Open in Designer** and follow [Resolve conflicts](conflict.md).

## Delete a branch

1. Press **Delete** in the menu of a branch in the **Ordinary** group.
2. Press **Delete** in the **Delete branch** window. **Deleted (name)** appears.

- Only the local branch is deleted. If the branch is also on the remote, the window shows **Stays on the remote**.
- The project's base branch has no **Delete**.
- For a branch that cannot be deleted, the item is dimmed and the reason is below it.
- A branch with commits not yet merged into the project's base branch cannot be deleted. **Unmerged commits: (count)** is shown. This is so even if they are merged into another branch.

## Fetch and push the base branch

The two buttons in the graph bar act on the project's base branch, no matter which base is chosen. The base branch name is in front of the button names.

### Fetch

1. Press the **Fetch** button in the bar. It runs right away without asking.
2. If new commits were fetched, **Fetched (branch) commits: (count)** appears.

Fetch in the station reads the remote and then only moves the base branch forward to the remote's position. It does not merge.

If it cannot fetch, **Cannot fetch** appears in a small **Fetch** window. This is when the base has uncommitted changes, or when the base has commits that are not on the remote while the remote also has new commits. In the second case pressing it again does not help. See [When Git connections or Git work are blocked](../trouble/git.md).

### Push

1. Press the **Push** button in the bar. A small **Push** window shows the list of commits to go up.
2. Press **Push commits: (count)**.

If the remote has commits you have not fetched yet, the push button cannot be pressed and **Fetch first** appears. Fetch first. If the base also has unpushed commits, **Fetch before you can push** appears in the right column; in that case fetching does not solve it either. See [When Git connections or Git work are blocked](../trouble/git.md).

In a project with no repository address or with Git turned off, the bar shows **No remote** and does not have the two buttons.

## What is hidden by permission

For actions you have no permission for, the buttons and menu items do not appear at all. Only **Git settings** appears dimmed. This is by the default permissions of the project roles.

| Action | Permission needed | Roles that have it by default |
|---|---|---|
| View the station | **View Git** | Administrator, Developer, Reviewer, View only |
| **Fetch** | **Git work branch** | Administrator, Developer |
| **Merge**, **Push**, **Abort** | **Git merge** | Administrator, Reviewer |
| **New branch**, **Import locally**, **Delete**, **Git settings** | **Save project settings** | Administrator |

## On a phone

1. Press **Git** in the bottom menu.
2. Press the **Git station** row at the very top. It opens on the full screen. Close it with **Back**.

- There is no graph. Press a row in the branch list to open the page of that branch or Flow.
- You cannot change the base branch.
- There is no project list and no **Git settings**.
- Choose actions from the page's buttons and **More**. They appear on a sheet that comes up from the bottom instead of a small window.
- Fetch, push and **New branch** are above the list.

## Related pages

- [A tour of the Git screens](overview.md)
- [Commit, update and push](commit-sync.md)
- [Resolve conflicts](conflict.md)
- [When Git connections or Git work are blocked](../trouble/git.md)
