# Designer menu and toolbar

At the top of the designer are six menus and a toolbar. Press a menu title to open it. It closes when you choose an item, press `Esc` or press outside it.

> [Figure start-designer-menu-1] Screen to capture: the **File** menu open at the top of the designer, with the toolbar visible

## When an item cannot be pressed

Items are dimmed depending on the current state.

| Condition | Items you can press |
|---|---|
| Always | **New Project**, **Open Project…**, **Recent Projects**, **Preferences…**, **Close Designer**, the **Window** menu, the **Help** menu |
| When a project is open | **Close Project**, **New Group**, **Open Group…**, **New Flow**, **Open Flow…**, **Recent Groups**, **Recent Flows** |
| When a Flow is open | **Close Flow** and the items in the **Edit**, **Run** and **View** menus |

In a view-only Flow, such as an archived one, the whole **Run** menu and everything in the **Edit** menu except **Copy** and **Select All** cannot be pressed.

## **File**

| Item | Result |
|---|---|
| **New Project** | Opens the **New project** window on top of the **Open project** dialog. |
| **Open Project…** | Opens the **Open project** dialog. |
| **Recent Projects** | Opens the project you choose. If the list is empty, **No recent items** is shown. |
| **Close Project** | Closes the project. The tabs of its Flows close too. |
| **New Group** | Opens the **New Group** window. |
| **Open Group…** | The group you choose in the **Open Group** window is selected and expanded in the explorer. |
| **Recent Groups** | Selects and expands the group you choose in the explorer. |
| **Close Group** | Collapses the group selected in the explorer. It can be pressed only when a group row is selected. |
| **New Flow** | Opens the **New Flow** window. |
| **Open Flow…** | The Flow you choose in the **Open Flow** window opens as a tab. |
| **Recent Flows** | Opens the Flow you choose as a tab. |
| **Close Flow** | Closes the current tab. |
| **Preferences…** | Opens the preferences window. |
| **Close Designer** | Returns to the dashboard. |

The fields of the creation windows are in [Create projects, groups and Flows](project-flow.md).

## **Edit**

| Item | Result | Condition |
|---|---|---|
| **Undo**, **Redo** | Undoes or restores an edit made on the canvas. | There is something to undo and the Flow is not running |
| **Cut**, **Copy**, **Delete** | Applies to the selected cards. | One or more cards are selected |
| **Paste** | Pastes the copied cards. | There is something to paste |
| **Align / Arrange** › **Align Left**, **Align Center**, **Align Right**, **Align Top**, **Align Middle**, **Align Bottom** | Lines up the selected cards. | Two or more cards |
| **Align / Arrange** › **Distribute Horizontally**, **Distribute Vertically** | Evens out the spacing of the selected cards. | Three or more cards |
| **Align / Arrange** › **Auto Layout (Horizontal)**, **Auto Layout (Vertical)** | Arranges the whole Flow automatically. One **Undo** reverts it. | A Flow is open |
| **Select All** | Selects every card in the open Flow. | A Flow is open |

## **Run**

| Item | When it can be pressed |
|---|---|
| **Run Next Step**, **Run All** | The run is stopped |
| **Stop Run** | The run is running or paused |
| **Rerun** | Not available yet. It is always dimmed. To redo a finished card, use [Rewind](../run/rewind.md) |
| **Validate Flow** | The run is stopped and there are edits to validate |

How runs work is in [Run a Flow](../run/run.md).

## **View**

| Item | Result |
|---|---|
| **Fit to Screen**, **Zoom In**, **Zoom Out**, **100%** | Changes the view of the canvas. |
| **Layout Density** › **Wide**, **Normal**, **Narrow**, **Freeform** | Chooses the step in which cards move when you drag them. **Freeform** has no step. Choosing one does not move any cards. |

## **Window**

| Item | Result |
|---|---|
| **Left Panel** | Collapses or expands the left panel. |
| **Right Tool Panel** | Collapses or expands the right panel. If there are no tabs on the right, it opens the tool you used last. |
| **Inspector**, **Minimap** | Collapses or expands the Inspector and the minimap at the bottom of the center. |
| **Project Explorer** | Expands the left panel and shows the explorer. The item is dimmed if you turned it off in **Tab visibility** in **Preferences**. |
| **File Explorer** | Opens the **Source** tool. |
| **Palette**, **Conversation**, **Git** | Expands the right panel and shows that tab. If the tool is detached into a window, that window comes to the front. If the tab was closed, it opens again. |
| **Reset Window Layout** | Returns panel sizes, collapsed panels, tab order and detached windows to their initial state. It does so right away, without asking. |

## **Help**

| Item | Result |
|---|---|
| **Keyboard Shortcuts** | Opens the keyboard shortcuts page of the help in a new tab. |
| **User Guide** | Opens the tutorial of the help in a new tab. |
| **About FlowGate** | Shows the version and build of FlowGate. |

## Header

| What to press | Result |
|---|---|
| The search field (**Search the whole Project...**) | Searches the open project. Choose what to search with **All ▾** next to it. |
| The bell icon | Opens the notification panel. Its tabs are **Runs**, **AI** and **Q&A**. |
| **KO**, **EN**, **JA** | Changes the screen text to that language. |
| The user name | Opens the account menu. |

## Toolbar

Nothing can be pressed until a Flow is open. In a narrow window only the icons remain, without text. The name appears when you hover over one.

> [Figure start-designer-menu-2] Screen to capture: the whole toolbar with a Flow open and the run stopped, so that **Next Step** and **Run All** are visible

| Button | Result |
|---|---|
| **Undo**, **Redo** | Same as in the **Edit** menu. |
| **Select** | Turns select mode on and off. When it is on, drag over an empty area to select several cards. |
| **Align / Arrange ▾** | Opens the same list as **Edit** › **Align / Arrange**. |
| The two run buttons | **Next Step** and **Run All** when stopped, **Pause** and **Stop** when running, **Resume** and **Stop** when paused. |
| **Fit**, **Zoom Out**, **Zoom In**, **Actual Size** | Changes the view of the canvas. |
| The zoom level list | Choose one of the set levels from 25% to 200%. |
| The four layout density boxes | **Wide**, **Normal**, **Narrow**, **Freeform** |
| **Archive** | Archives the open Flow. If that is not possible now, the reason appears when you hover over it. |
| **Attachments** | Opens the attachments window of the open Flow. |
| **Terminal** | Opens the terminal window of the open Flow. Only system administrators see it. |
| **Source** | Opens the **Source** window. If you moved it with **To right tabs**, it opens as a tab in the right panel. |
| **Tests** | Opens and closes the test case window of the open Flow. |

If you do not have permission to run in this project, every run button except **Stop** is off. The reason appears when you hover over one.

## Related pages

- [Screen layout](screen.md)
- [Move cards and view the canvas](../cards/canvas.md)
- [Run a Flow](../run/run.md)
- [Keyboard shortcuts](../shortcuts.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
