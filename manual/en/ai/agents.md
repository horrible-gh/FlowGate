# Agents

An agent is a program that runs AIs on a PC other than the FlowGate server. An AI connection of the **Remote CLI** or **Remote API** method chooses an agent as its **Target Agent**. This page covers what you do on the FlowGate screens.

## System agents and personal agents

| | System agent | Personal agent |
|---|---|---|
| Where to open it | **Settings** › **System** › **System agents** | **Menu** › **Windows** › **Agents** in the taskbar. Or **Settings** › **My settings** › **Agents** |
| List title | **Registered system Agents** | **Registered personal Agents** |
| Who registers it | An administrator who manages system settings | You |
| Where it is used | **Target Agent** of system AIs | **Target Agent** of your own AIs |

The two screens have the same layout and fields.

## Register an agent

1. Press **Register agent** at the top right of the agents screen. The **Register new Agent** window opens.
2. Write the **Name**. You can change the other fields later.
3. In **Job folder location**, write where job folders are to be created on the agent PC. If it is empty, the agent cannot receive jobs.
4. Press **Register agent**.
5. A **Connection** group and a **Registration token** appear at the top of the window. Press **Copy**.
6. Register with this token in the agent program on the agent PC. The token can be used for only 10 minutes.
7. When registration is done, the **Connection** group disappears. When the agent sends a connection signal, its state becomes **Online**. While the window is open, the screen checks again every 5 seconds.

> [Figure ai-agents-1] Screen to capture: the agent window right after registering, showing the **Registration token** and the **Copy** button in the **Connection** group. Hide the token text

### Fields in the window

| Field | Description |
|---|---|
| **Name** | Required. |
| **Enabled** | Appears when editing. When off, the agent receives no jobs. |
| **Maximum concurrent jobs** | From 1 to 32. It counts chats and card jobs together. Jobs beyond it wait in order. |
| **Job folder location** | The parent folder in which job folders are created. A new folder is made under it for each job. |
| **Clean up job folders automatically** | When on, a folder is deleted the set number of hours after its job ends. Write 1 to 720 hours. |

## Get a token again

This applies only to an agent not yet connected to an agent PC, when its state is **Waiting for enrollment**, **Waiting for re-enrollment** or **Credential revoked**.

A token is shown only right after it is issued. If you closed and reopened the window or 10 minutes have passed, get a new one.

1. Press **Edit** (pencil icon) of that agent in the list.
2. The **Connection** group at the top of the window shows **No token · valid for 10 minutes** or **The enrollment token has expired.** Press **Reissue enrollment token** next to it.
3. Press **Copy** for the new token and use it on the agent PC. The previous token can no longer be used.

If **Enabled** is off, the **Connection** group shows **Enable and save the Agent to issue a registration token.** instead of a button. Turn on **Enabled**, press **Save changes** and try again.

The edit window of an agent already connected (**Online**, **Offline**, **Protocol incompatible**) has no **Connection** group. You cannot get a new token for a connected agent on this screen. To connect another PC, create a new agent with **Register agent**.

## Edit and delete

| What | What to press | Result |
|---|---|---|
| Edit | **Edit** in the list row → change the values and press **Save changes** | **Changes saved.** appears. If nothing has changed, **Save changes** cannot be pressed. |
| Disable | Turn off **Enabled** in the edit window and press **Save changes** | The state becomes **Disabled**. |
| Delete | **Delete** (trash icon) in the list row → **Delete agent** in the confirmation window | It is removed from the list and its credential is revoked. The registration and run history is kept. |

An agent is not deleted if it has jobs in progress or an AI connection uses it.

## Read the state

| State | Meaning |
|---|---|
| **Online** | There was a connection signal from the agent within the last 90 seconds. |
| **Offline** | It was connected, but there has been no connection signal for more than 90 seconds. |
| **Waiting for enrollment** | It has never been connected to an agent PC. |
| **Waiting for re-enrollment** | Its credential was revoked and a new token has been issued. |
| **Credential revoked** | Its credential was revoked. Register again with a new token. |
| **Protocol incompatible** | The version of the agent program does not match the server. |
| **Disabled** | **Enabled** is off. This is shown before any other state. |

Only agents that are **Online** can be chosen as the **Target Agent** of an AI connection.

A list row also shows the time it was last seen and the number of running jobs. If no AI CLI is found on the agent PC, **AI CLI not found on this PC. It cannot receive CLI jobs.** is added to the row. In that case install an AI CLI on that PC.

Administrators can see system agents that need care in the **Needs attention** list on the first screen of **Settings**. Press **Check** in a row to open that agent's edit window.

## On a phone

- Register and edit personal agents in **More** › **Agents**.

## Related pages

- [Add an AI connection and check that it runs](connections.md)
- [A tour of the AI settings screens](overview.md)
- [Install and sign in to tools](tools.md)
- [When an AI is not connected or cannot be used](../trouble/ai.md)
