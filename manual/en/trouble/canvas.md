# When you cannot create or edit projects, Flows or cards

Look up the text shown on the screen or the symptom.

## When you cannot create or open a project

| Symptom | Cause | How to fix it |
|---|---|---|
| **+ New project** is off and **You are not a member of this workspace. Ask a workspace administrator to add you.** or **Not allowed with your current role in this workspace.** appears. | You have no permission to create projects. | Ask a workspace administrator to add you as a member or change your role. |
| **No projects yet.** **Ask an administrator to create a new project.** | There is no project you can see. | Create one with **+ New project**. If the button is missing or off, ask an administrator. |
| **Could not load projects.** | The list could not be read. | Press **Retry**. |
| **A project with this name already exists: (name)** **A project with this ID already exists: (ID)** | The name or ID is already in use. | Write another name or ID. |
| **Only lowercase letters, digits, - and _ are allowed.** | The ID has characters that cannot be used. | Press **Suggest** or correct it to follow the rule. |
| You created a project but the designer does not open. | A new project does not open by itself. | In the **Open project** list, press **Open** in its row. |
| The designer shows only **Open a project**. | No project is open. | Press **Open project**. |

The full steps are in [Create projects, groups and Flows](../start/project-flow.md).

## When you cannot create a group or a Flow

| Symptom | Cause | How to fix it |
|---|---|---|
| **New Group** and **New Flow** in the **File** menu are off. | No project is open. | Start with **Open Project…** in the **File** menu. |
| The left panel shows **No groups.** | The project has no group. A Flow is created inside a group. | Create a group first with **New Group** in the **File** menu. |
| **Could not load base branches.** | Neither the branch list nor the name of the project's base branch could be read. | Press **Reload branches** in the field. |
| The **Base branch** field has only one name and the list does not open. | The server has no repository, Git has a problem, or the repository has no branches. | You can press **Create** as it is. The Flow starts from that branch. To choose another branch, see [When Git connections or Git work are blocked](git.md), fix it, then press **Reload branches**. |
| **This is a remote branch. Import it before creating the flow.** appears and **Create** cannot be pressed. | You chose a branch that is only on the remote. | Press **Import**, then **Create**. Or choose another branch. |
| **Import** cannot be pressed and **Project settings permission is required** appears. | You have no permission to import branches. | Ask someone who has the permission, or choose a branch already imported. |
| **A local branch named (name) already exists, so it was not imported.** | A branch with the same name already exists. | Choose that branch in the list. |
| **Names starting with fg/ are reserved for FlowGate, so this branch cannot be imported.** | FlowGate uses this name. | Choose another branch. |
| **Could not import the remote branch. Check the remote connection.** | The remote repository cannot be reached. | See [When Git connections or Git work are blocked](git.md). |

## When buttons in the designer cannot be pressed

| Symptom | Cause | How to fix it |
|---|---|---|
| The toolbar and the tabs of the right panel are off. | You opened only a project, not a Flow. | Double-click a Flow in the left panel. Or press **Open Flow…** or **New Flow** in the **File** menu. |
| A panel or tool window has disappeared. | You folded it or closed its tab. | Press **Reset Window Layout** in the **Window** menu. |
| **No permission (403)** | You have no permission for that screen or action. | Press **Back to my projects**. Ask a project administrator to add you as a member or change your role. |
| **Connection to the server lost · reconnecting automatically…** | The server cannot be reached. | Wait and it comes back by itself. See [Right after installation, and when you cannot sign in](install-login.md). |
| **Could not load the graph** appears in place of the canvas. | The cards of the Flow could not be read. | Press **Retry** below it. |

## When you cannot place or connect cards

In the cases below the canvas does not accept placing or deleting cards, connecting or disconnecting arrows, pasting or undo. No notice appears on the canvas.

- When the Flow is running, paused or stopping. It is the same while Git work after an approval is running. You can still view, move the view, zoom in and out and move cards. A discarded card can be deleted with **Delete** in the right-click menu even while the Flow is running or paused.
- When the Flow is archived. Hover over the card title in the Inspector to see **Read only**. You cannot move cards either.

| Symptom | Cause | How to fix it |
|---|---|---|
| No card appears when you press a palette card and press the canvas, or when you drag it. | The Flow is running or archived. | Place it after the run finishes or after **Stop**. See [Run a Flow](../run/run.md). |
| No arrow appears when you drag from card to card. | The two cards are already connected, one of them is **⊘ Discarded**, the later card has already progressed (in progress, in review, done), or the Flow is running. | See whether the later card has not started yet. Connect a discarded card after **Undo discard**. |
| **Subflow** in the palette is off. | You are looking at the canvas inside a subflow. | Go back to the main canvas and place it. See [Subflows](../cards/subflow.md). |
| **Cards and lines cannot be edited until the run status is confirmed (view, move and zoom still work)** appears in the **Settings** tab of the Inspector. | The run state has not been read yet. | Wait a moment. |
| **Paste** is off. | There is no copied card, you copied it in another Flow, or the Flow is running. | Copy and paste inside the same Flow. If it is running, paste after it finishes. |
| A Requirement card or a subflow card is not pasted. | These two cards are not copied. | Place a new subflow from the palette. |
| Items in **Align / Arrange ▾** are off. | Aligning needs 2 or more selected cards, and distributing evenly needs 3 or more. | Turn on **Select** and select more cards. |
| After turning on **Select**, dragging an empty area does not move the view. | While select is on, dragging an empty area selects several cards. | Turn off **Select** or move with the minimap. |
| **Auto layout was not applied. No card moved.** | The result of auto layout does not follow the rules. A reason such as **Cards would overlap.** or **A line would cross another card.** follows. | Move the cards by hand or use auto layout in another direction. |
| **A title must be 30 characters or fewer.** **Enter a title.** **The title of a running card cannot be changed.** | The title is over 30 characters or empty, or the card is running. | Shorten the title. If it is running, change it after it finishes. |

## When you cannot delete a card or an arrow

| Symptom | Cause | How to fix it |
|---|---|---|
| Pressing an arrow shows a lock and **A connection already passed cannot be removed**. **Disconnect** is off. | Work has already passed along that arrow. | It cannot be deleted. To take the later card out of the run, use **Discard…**. |
| `Delete` does not delete a card. **Delete** is off. | The card is in progress or done, or the Flow is running. | Use **Discard…** for a card in progress and **Rewind from here (Graph Time Machine)** for a done card. A discarded card can be deleted with **Delete** in the right-click menu even during a run. |
| You brought back a deleted card with **Undo**, but the instruction you wrote is empty. | When a deletion is saved, the draft documents of the card are deleted with it. Undo brings the card back as a new card and does not bring back its documents. | Write the document again. To take a card with documents out of the run, do not delete it. Use **Discard…** or **Set Hold**. |
| It is off with **Rewind from here (Graph Time Machine) — only while the run is idle**. | The Flow is running or paused. | Open it again after the run finishes or after **Stop**. See [Rewind](../run/rewind.md). |
| **Rewind from here (Graph Time Machine)** is off and **Already merged or pushed** is below it. | It was already merged or pushed. | It cannot be rewound. Place a new card after it to fix things. |
| The card runs right after you press **Release Hold**. | If you release Hold while the Flow is running, a card whose turn has come opens on the spot. | Release cards that must not open right away while the run is idle. To stop a card already opened, use **Discard…**. |
| You deleted several cards and a notice such as **Deleted 2 · Skipped 1** appears. | Cards that have progressed, running cards and subflow cards are not deleted. | Discard the remaining cards one by one or leave them. |
| It is off with **Discard… — done card**. Or **A done card cannot be discarded. Use "Rewind from here".** appears. | A done card cannot be discarded. | See [Rewind](../run/rewind.md). |
| **The run is stopping; try again in a moment.** | The run is being stopped. | Press it again after it has stopped. |
| **Delete** of a discarded card is off and **Tidy the arrows around it first** appears. | Several cards are connected both before and after the discarded card. | Delete the arrows before or after it until only one is left on that side, then press **Delete**. |
| After **Undo discard**, a card that was in progress went back to not started. | The AI work of the card was stopped when it was discarded, so undoing it goes back to before the start, not to where it was. Later cards that started while it was discarded but did not finish go back too. | When you run, it opens again in its turn. The documents so far stay in the history. |

The differences are explained in [Delete, discard and Hold](../cards/delete-discard.md).

## When a run is refused because of card connections

| Symptom | Cause | How to fix it |
|---|---|---|
| **Arrows from several lines can only go into a join card. Add a join card.** | You connected two split lines directly to a card that is not a **Join** card. | Place a **Join** card and connect each line to **Join**. See [Parallel lines and joins](../cards/parallel-join.md). |
| **An arrow cannot be drawn to or from a discarded card. Remove the new arrow or undo the discard.** | A new arrow is attached to a discarded card. | Delete the arrow or press **Undo discard** on the card. |
| **A new card cannot follow a card whose next card has already started, so the definition cannot be confirmed.** | The next card of the card you attached the new card to has already run. | Connect it after a card whose next card has not run yet. Or go back with **Undo**. |
| **The cards are not connected correctly, so it cannot run.** | The connection check found a problem. | Hover over the marked cards and arrows to read the problem and fix it. Check again with **Validate Flow** in the **Run** menu. |

Other problems of runs are in [When a run does not start or stops](run.md).

## On a phone

| Symptom | Cause | How to fix it |
|---|---|---|
| The canvas is not shown. | Phone and tablet screens have no designer. | In **More**, press **View PC screen**. |
| **Ask an administrator for a new project.** | Your account cannot create projects on the phone screen. | Ask an administrator or create it on the PC screen. |

## Related pages

- [Create projects, groups and Flows](../start/project-flow.md)
- [Place and connect cards](../cards/place-connect.md)
- [Delete, discard and Hold](../cards/delete-discard.md)
- [When a run does not start or stops](run.md)
