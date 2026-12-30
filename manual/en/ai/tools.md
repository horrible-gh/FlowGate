# Install and sign in to tools

This screen installs tools on the FlowGate server computer and logs AI CLIs in on the server. Only administrators who manage system settings can open it.

## Where to open it

Press **Settings** › **System** › **Tool installation**. It is in the **RUNTIME** group of the side menu.

The tools appear one per row in this order: **Git**, **Node.js**, **Claude**, **Codex**, **Gemini**, **Excel**, **LibreOffice**, **Browser**.

> [Figure ai-tools-1] Screen to capture: the **Tool installation** screen with a mix of installed and not installed rows and one row unfolded

## Install a tool

1. Press **Install** in the row of the tool to install.
2. The row shows the progress. When it is done, it becomes **Installed**.

- Only one installation runs at a time. While it runs, the buttons in the other rows are locked.
- The installation continues even if you close the screen.
- To stop it, press **Cancel** in that row.
- A row that shows **Node.js required** has no button. Press **Install** in the **Node.js** row first.
- A row whose button is **Guide** cannot be installed automatically on this screen. Press **Guide** to open the installation guide window. Install it on the server yourself, then press **Check again** in the window.

Claude, Codex and Gemini installed on this screen are registered as system AIs automatically. Check them in **AI List** of AI management. AI CLIs that were already on the server are not registered automatically. Even if you **Delete** a tool, the registered system AI stays in the list.

### Read the state

| State | Meaning |
|---|---|
| **Installed** | It is installed. For an AI CLI, check the login separately with **Connection test**. Until you test it, you cannot tell whether it is logged in. |
| **Not installed** | It is not there. |
| **Installation failed** | The last installation failed. See the log with **Details** and press **Reinstall**. |
| **Node.js required** | Node.js must be installed first. |
| **Not supported** | It cannot be used on this server. |
| **Connected** | It passed the connection test. |
| **Login required** | There is no login or it has expired. |
| **Connection failed** | The connection test failed. The reason is below the row. |

### Unfold an installed row

Press the name of an installed row to unfold it. It shows the **Path**. Tools installed on this screen have **Reinstall** and **Delete**. If there is a new version, an **Update** button appears too. For a tool that cannot be deleted because another tool uses it, **Delete** is off. AI CLI rows also have a **Log in** button, so you can log in right away without the connection test.

## Log in to an AI CLI

Claude, Codex and Gemini answer only after you install them and log in on the server.

1. Press **Connection test** in the row. **Checking connection** appears.
2. If it shows **Connected**, you are done.
3. If it shows **Login required**, the button in the row changes to **Log in**. Press it. The login window opens.
4. Press **Open login page**. Log in in the new tab.
5. Do one of the following, depending on the tool.
   - Claude, Gemini: paste the code you get on the page into the input field of the window and press **OK**.
   - Codex: press **Copy** for the code shown in the window and enter it on the page. The window shows **Waiting for approval**.
6. When **Logged in, and the connection works** appears, press **Close**.

- The login window stays even if you go to another screen. Bring it to the front again with **Show window** in the row.
- The login window does not close with `Esc`. If you close the window, an unfinished login is cancelled.
- If it fails, the window shows the reason and **Try again**.
- When the login is done, the connection test runs once more automatically.
- If **Connection test** cannot be pressed and **Not registered as an AI provider** appears, the tool is not in the system AI list. Follow [Add an AI connection and check that it runs](connections.md) to add it as a system AI.

> [Figure ai-tools-2] Screen to capture: the tool login window with the **Open login page** button and the code input field visible. Hide the code

## Limits for running commands

In **Settings** › **System** › **Command runs**, set the CPU, RAM and number of concurrent runs of commands on the server. There is no save button. A value is saved when you leave the field or press `Enter`.

| Group | Description |
|---|---|
| **Command RAM budget** | The RAM all commands together can use. If **Budget** is 0, it is calculated automatically. |
| **Limits per command** | Set **CPU**, **RAM** and **Concurrent** in each of the rows **Self-check**, **AI commands**, **Card commands** and **Test cards**. If **Concurrent** is 0, **Not allowed** is shown and the commands of that row do not run. |
| **Waiting and running commands** | Commands waiting or running now. **Force end** at the end of a row ends that command right away without asking. |

If the limits add up to more than the budget, the commands beyond it wait. If the RAM limit of one command is larger than the budget, the commands of that row are refused right away instead of waiting. When a run only waits, look at **Waiting and running commands** on this screen.

## Related pages

- [Add an AI connection and check that it runs](connections.md)
- [Agents](agents.md)
- [A tour of the AI settings screens](overview.md)
- [When an AI is not connected or cannot be used](../trouble/ai.md)
