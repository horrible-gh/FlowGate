# Screen layout

There are two PC screens. When you sign in, you see the **home screen** (top bar, left menu, body). When you open the designer, it changes to the **work screen** (the designer, with the taskbar at the very bottom). The top bar and the left menu are not shown on the work screen.

## Home screen

> [Figure start-screen-1] Screen to capture: the dashboard right after signing in, showing the top bar, the left menu and all six cards in the center

### Top bar

| What to press | Result |
|---|---|
| The product name on the left | Goes to the dashboard. |
| The user name on the right | Opens the account menu, with **My profile**, **Change password** and **Log out**. |

Under the user name, **Administrator** or **Member** is shown. Notifications from the bell icon are not ready yet.

### Left menu

| Menu | Result |
|---|---|
| **Dashboard** | Goes to the dashboard. |
| **Projects** | Opens the **Open project** dialog. |
| **Designer** | Changes to the work screen and opens the designer. |
| **Git** | Shows a **Coming soon** screen. The Git screens open inside the designer. See [A tour of the Git screens](../git/overview.md). |
| **AI Management** | Opens the AI management screen. |
| **Settings** | Opens the settings screen. The screens you can enter depend on your permissions. |
| **Help** | Opens the help in a new tab. |
| **Open-source notices** | Opens the open-source licenses window. |

The version and build date are at the very bottom of the menu.

### Dashboard

The cards in the center lead to the same screens as the left menu.

| Card | Button text | Result |
|---|---|---|
| **Projects** | **Open projects** | The **Open project** dialog |
| **Designer** | **Go to Designer** | The designer |
| **Git** | **Manage Git** | A **Coming soon** screen |
| **AI Management** | **Open AI management** | The AI management screen |
| **Settings** | **Open settings** | The settings screen |

The **Quick start** card and the four summary boxes on the right (**Recent projects**, **Recent groups**, **Needs attention**, **System notices**) are not ready yet.

## Designer

From top to bottom: the header, the menu, the toolbar, the body (left, center, right) and the taskbar.

> [Figure start-screen-2] Screen to capture: the whole designer with one Flow open, without margins, so that the header, menu, toolbar, left panel, canvas, Inspector and minimap, right panel and taskbar can be numbered

| Area | What is in it |
|---|---|
| Header | The project-wide search field, notifications (bell icon), the languages **KO**, **EN** and **JA**, the user name (account menu) |
| Menu | **File**, **Edit**, **Run**, **View**, **Window**, **Help** |
| Toolbar | Frequently used buttons such as undo, select, align, run, and zoom |
| Left panel | The Project Explorer. It shows project › group › Flow as a tree. |
| Center, top | The tabs of the open Flows and the canvas |
| Center, bottom | The Inspector on the left (properties and documents of the selected card), the minimap on the right |
| Right panel | The **Conversation**, **Palette** and **Git** tabs |
| Taskbar | The bar at the very bottom of the screen |

The items of the menu and the toolbar are in [Designer menu and toolbar](designer-menu.md).

### Open, close and resize panels

| What you want to do | How |
|---|---|
| Collapse the left panel | Press **Collapse left panel** to the right of the panel title. Open it again with **Expand left panel** on the collapsed strip. **Window** › **Left Panel** does the same. |
| Collapse the right panel | Press **Window** › **Right Tool Panel**. |
| Resize | Drag the border between panels. Sizes are saved per person. |
| Reorder the right tabs | Drag a tab. |
| Detach a tool on the right into a window | Drag the tab out of the tab row. Put it back with **To right tabs** in the window. |
| Close a right tab | Press × on the tab, or focus the tab and press `Delete`. To open a closed tab again, press its name under **Window** › **Palette**, **Conversation** or **Git**. |
| Collapse the Inspector and the minimap | Press **Window** › **Inspector** or **Window** › **Minimap**. |
| Return to the initial layout | Press **Window** › **Reset Window Layout**. It resets right away, without asking. |

Until you open a Flow, the toolbar buttons and the **Conversation**, **Palette** and **Git** tabs in the right panel cannot be pressed. If no project is open, the left panel shows **Open a project** and an **Open project** button.

### Notification panel

Press the bell icon in the header to open the notification panel. Its tabs are **Runs**, **AI** and **Q&A**. You see notifications from every project you can view, even when no project is open.

## Taskbar

It appears at the very bottom of the screen when you open the designer. It stays there when you look at other tabs.

> [Figure start-screen-3] Screen to capture: **Menu** opened at the left of the taskbar, showing the two groups above and below the divider

| What to press | Result |
|---|---|
| **Menu** › **Screens** | The screen you choose from **Designer**, **Projects**, **Git station**, **AI Management** and **Settings** opens as a tab in the taskbar. **Git station** can be pressed only when a project is open. |
| **Menu** › **Windows** | The window you choose from **Theme**, **My AI**, **Agents**, **My card management** and **Preferences** appears over the designer. |
| **Menu** › **Help** | The home page of the help opens in a new browser tab. |
| **Open project** | **Open project** opens as a floating window. |
| **Attachments** | Opens the attachments window of the open Flow. |
| **Terminal** | Opens the terminal window of the open Flow. Only system administrators see it. |
| **Source** | Opens the **Source** window, where you view source files. Press **To right tabs** in the window to turn it into a tab in the right panel. |
| A tab | Switches to that screen. |
| × on a tab | Closes that tab. The **Designer** tab cannot be closed. |
| The icon of a minimized window | Shows that window again. |

- When the taskbar style is **FlowGate**, the two groups of **Menu** are separated only by a divider, and the group names **Screens** and **Windows** are not shown. Above the first divider is **Screens**, below it is **Windows**. The other styles show the group names.
- In every style, **Help** stands on its own at the very end, below the two groups.
- **Open project**, **Attachments**, **Terminal** and **Source** show only icons. The name appears when you hover over one.
- **Attachments**, **Terminal** and **Source** can be pressed only when a Flow is open.
- Choose the look of the taskbar and menu in **Menu** › **Windows** › **Theme**. There are four: **FlowGate**, **Modern**, **Dock** and **Classic**. The items are the same in every style.

## Return to the home screen

In the designer, press **File** › **Close Designer**. You return to the dashboard.

## On a phone

Phones and tablets show the mobile screen, which has no designer. See [Use FlowGate on a phone](mobile.md).

## Related pages

- [Designer menu and toolbar](designer-menu.md)
- [Create projects, groups and Flows](project-flow.md)
- [Terms](terms.md)
- [Keyboard shortcuts](../shortcuts.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
