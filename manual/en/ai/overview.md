# A tour of the AI settings screens

The AIs FlowGate uses are registered as "AI connections". You choose the registered AIs as the **Instruction AI**, **Execution AI** and **Review AI** of cards. This page shows where the screens related to AI are.

## Screens and where to open them

| Screen | Where to open it | What you do there |
|---|---|---|
| AI management | **AI Management** in the left menu. When the designer is open, **Menu** › **Screens** › **AI Management** in the taskbar | List of AI connections, AI groups, title AI |
| AI management window | **Menu** › **Windows** › **My AI** in the taskbar | Manage only your own AIs without leaving the designer |
| Agents | **Menu** › **Windows** › **Agents** in the taskbar. Or **Settings** › **My settings** › **Agents** | Register personal agents that run AIs on other PCs |
| My card management | **Menu** › **Windows** › **My card management** in the taskbar | Default values for new cards |
| System agents | **Settings** › **System** › **System agents** | Register agents everyone uses |
| Tool installation | **Settings** › **System** › **Tool installation** | Install AI CLIs and other tools on the server and log in |
| Command runs | **Settings** › **System** › **Command runs** | CPU, RAM and number of concurrent runs of commands on the server |
| The **AI** tab of a card | Select a card in the designer, then the **AI** tab of the Inspector | AI for each role of one card |

**Settings** is in the left menu. When the designer is open, press **Menu** › **Screens** › **Settings** in the taskbar.

The screens under **System** are shown only to administrators who can manage system settings. Without the permission they do not appear in the menu.

> [Figure ai-overview-1] Screen to capture: the **AI List** tab of the AI management screen, showing system AIs and your own AIs together

## Tabs of AI management

AI management opened from the left menu has five tabs. This help covers **AI List**, **AI Groups** and **Other settings**. It does not cover **AI Evaluation** and **Policies**.

| Tab | Description | Page to read |
|---|---|---|
| **AI List** | Add, edit and delete AI connections and check that they run. | [Add an AI connection and check that it runs](connections.md) |
| **AI Groups** | Set in a table the AI for each role that goes into new cards. | [AI groups and new card defaults](groups.md) |
| **Other settings** | Choose the **Title AI**. It is saved as soon as you choose. | This page |

In the **Title AI** list, choose **Same AI that answered**, **Off** or the name of one AI.

The AI management window opened from the taskbar has only the **My AI**, **Other settings** and **Policies** tabs. **AI Groups** can be opened only in the AI management screen.

## System AIs and your own AIs

| | System AI | My AI |
|---|---|---|
| Mark in the list | **System** | **My AI** |
| Who uses it | Everyone who is signed in | Only you |
| Who adds, edits and deletes it | An administrator who manages system settings | You |
| Agent used for remote runs | System agent | Your own agent |

People who are not administrators do not see the switch or the **Check launch**, **Edit** and **Delete** buttons in system AI rows. System AIs that are turned off are also not in the list of people who are not administrators.

## The order of first-time setup

1. Create at least one AI connection. If you install an AI CLI on the **Tool installation** screen, it is registered as a system AI automatically. See [Install and sign in to tools](tools.md). To add one yourself, see [Add an AI connection and check that it runs](connections.md).
2. To run AIs on another PC, register an agent first. See [Agents](agents.md).
3. The first time you press a run button with your account, the **AI setup** window opens. Choose the AI for the three roles and press **Save**. This window opens only once per account. After you save once, it does not open again in other Flows either. See [Choose the instruction, execution and review AIs](roles.md).

## On a phone

- Press **More** › **AI Management**. At the top, choose **List**, **Evaluation**, **Groups**, **Other settings** or **Policy**.
- In **More** › **My AI** you can change only the default, the pin and the on/off switch of your own AIs. Add and edit them in **List** of **AI Management**.
- Manage personal agents in **More** › **Agents**.
- You cannot change the order of the AI list on a phone.

## Related pages

- [Add an AI connection and check that it runs](connections.md)
- [Agents](agents.md)
- [Install and sign in to tools](tools.md)
- [Choose the instruction, execution and review AIs](roles.md)
- [When an AI is not connected or cannot be used](../trouble/ai.md)
