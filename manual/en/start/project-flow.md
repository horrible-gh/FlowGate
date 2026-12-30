# Create projects, groups and Flows

A Flow is created in a group, and a group in a project. The order is project → group → Flow.

## Open a project

1. Open the **Open project** dialog. Any of these works.
   - **Projects** in the left menu of the home screen
   - **Open projects** on the **Projects** card of the dashboard
   - **File** › **Open Project…** in the designer
   - **Open project** in the taskbar
2. Press **Open** at the right of the project's row in the list. You can also double-click the row.
3. The dialog closes and you go to the designer. The project appears in the Project Explorer in the left panel.

> [Figure start-project-flow-1] Screen to capture: the **Open project** dialog with two or three example projects in the list, one row marked **Opened**

- Clicking a row once only selects it; it does not open it.
- Type in the search field to keep only the projects whose name, identifier or description contains that text. If there are none, **No matching projects.** is shown.
- Projects that are already open are marked **Opened** in their row.
- You can have several projects open at once.

## Create a project

1. In the **Open project** dialog, press **+ New project**. In the designer you can also press **File** › **New Project**.
2. Fill in the **New project** window.

   | Field | Required | How to fill it in |
   |---|---|---|
   | **Name** | Required | Enter the project name. |
   | **Identifier** | Required | Use only lowercase letters, digits, `-` and `_`. It is filled in automatically when you enter the name. Press **Suggest** to fill it in again from the current name. |
   | **Description** | Optional | Enter a description of the project. |
   | **Color** | Optional | Choose a color. |

3. Press **Create**.
4. Only the **New project** window closes; **Open project** stays open. The new project is selected in the list and the notice **Created project (name).** appears.
5. **The project you created does not open automatically.** Press **Open** on its row.

> [Figure start-project-flow-2] Screen to capture: the **New project** window with every field filled in. The name is "Example project"

| Text shown | Meaning |
|---|---|
| **Enter a name.** | **Name** is empty. |
| **Enter an identifier.** | **Identifier** is empty. |
| **Only lowercase letters, digits, - and _ are allowed.** | **Identifier** has a character that is not allowed. |
| **Discard your changes?** | You tried to close the window while filling it in. **Discard** closes it, **Keep editing** goes back. |

If **+ New project** is off, you do not have permission to create projects. The reason appears when you hover over it.

## Create a group

You need a group to create a Flow. If **No groups.** is shown under the project in the explorer, create a group first.

1. In the designer, press **File** › **New Group**. You can also right-click the project row in the Project Explorer and press **New group**.
2. In the **New Group** window, check **Project** and enter **Name** and **Identifier**. **Identifier** is filled in automatically when you enter the name, and follows the same rules as for projects.
3. Press **Create**.
4. The window closes, and the new group is selected and expanded in the explorer.

## Create a Flow

1. In the designer, press **File** › **New Flow**. If you right-click a group row in the Project Explorer and press **New flow**, that group is already chosen.
2. Fill in the **New Flow** window.

   | Field | How to fill it in |
   |---|---|
   | **Project** | Choose one of the open projects. |
   | **Group** | Choose one of the existing groups. Archived groups are not in the list. |
   | **Name** | **New Flow** is already filled in. Change it to a name you will recognize. |
   | **Base branch** | Shown only in projects that use Git. Choose the branch the Flow starts from. |

3. Press **Create**.
4. The window closes and the new Flow opens as a tab in the center. One **Requirement** card is already on the canvas.

> [Figure start-project-flow-3] Screen to capture: the **New Flow** window with **Group** and **Name** filled in and the **Base branch** list open

> [Figure start-project-flow-4] Screen to capture: the designer right after creating a Flow, with only one **Requirement** card on the canvas

### Base branch

- **Create** cannot be pressed until the base branch is set. In a project that does not use Git, this field does not exist and the button can be pressed right away.
- A Flow created before the repository was connected never had a base branch chosen. Such a Flow uses the branch entered in **Base branch** when the repository was connected as its base branch.
- Branches in the **Remote only** group at the bottom of the list are marked **Import required**. If you choose one, **This is a remote branch. Import it before creating the flow.** appears. Press **Import**, and press **Create** after **Imported.** appears.
- If **Project settings permission is required** appears next to **Import**, ask someone who has that permission.
- If the repository has not been fetched yet, Git has a problem, or the repository has no branches, the field is filled with the name of the project's base branch instead of a list. You cannot choose another branch, but **Create** can be pressed right away. To read the list again, press **Reload branches** in the field.

| Text shown | Meaning |
|---|---|
| **Select a Group.** | **Group** is not chosen. If there is no group, create one first. |
| **Enter a name.** | **Name** is empty. |
| **Select a base branch.** | The base branch is not chosen. |
| **Failed to create.** | The server could not create it. If other text appears with it, follow that text. |

## Close and reopen

| What you want to do | How |
|---|---|
| Close a Flow tab | **File** › **Close Flow** |
| Reopen a closed Flow | Double-click the Flow row in the explorer, or use **File** › **Open Flow…** or **Recent Flows** |
| Close a project | **File** › **Close Project**. The tabs of its Flows close too. |
| See archived Flows | Turn on **Include archived** in the explorer. |

## On a phone

You use the same windows to create things. However, only administrator accounts see **New project** and **New flow**. See [Use FlowGate on a phone](mobile.md).

## Related pages

- [Screen layout](screen.md)
- [Card kinds](../cards/kinds.md)
- [Start a chat](../chat/basics.md)
- [Connect a repository](../git/connect.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
