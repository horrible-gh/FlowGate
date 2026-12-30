# Add an AI connection and check that it runs

One AI is called an "AI connection". Add it in the **AI List** tab of AI management, and use **Check launch** to see whether it really runs.

## Add an AI connection

1. Press **AI Management** in the left menu. The **AI List** tab opens.
2. Press **＋ Add AI** at the top right of the list. The **Add AI connection** window opens.
3. Choose the **Execution method**.
4. Fill in the fields in the tables below. Fields marked `*` are required.
5. Press **Save**. A card row appears in the list.

When an administrator adds one in the AI management screen, they choose **System** or **My AI** in the **Owner** field. In all other cases it is added as your own AI.

> [Figure ai-connections-1] Screen to capture: the **Add AI connection** window with **Execution method** set to **Local CLI** and **Command preview** visible

### Execution method

| Execution method | Where the AI runs | More fields to fill in |
|---|---|---|
| **Local CLI** | An AI CLI installed on the FlowGate server | **Kind**, **Version**, **Model**, **Effort** |
| **Remote CLI** | An AI CLI on a PC that has an agent | Same as above. **Target Agent** |
| **Local API** | The server calls the API of an AI service | **API service**, **Model**, **API Base URL**, **API key** |
| **Remote API** | An agent calls the API | Same as above. **Target Agent** |

If you create your own AI as **Local CLI**, it can be saved but does not run. Its row in the list has no **Check launch** button either. It appears in the lists for choosing a card's AI and can be saved there, but it does not run, so do not choose it. It also appears in the **Title AI** list, but choosing it shows an error notice and nothing is saved. Create your own AI as **Remote CLI** or one of the API methods.

### Common fields

| Field | Description |
|---|---|
| **AI connection name** | Names must not repeat within the same list. Names that differ only in upper and lower case count as the same. It is filled in automatically when you choose a kind. To go back to the automatic name after editing it, press **Use auto name**. |
| **Target Agent** | Chosen for the remote methods. It is also shown with `*` for **Local CLI**, but it is dimmed and need not be filled in. The list shows system agents for a system AI and your own agents for your own AI. ● in front of a name means online, ○ means not online. You can choose only an agent that is online and can use an AI CLI. For **Remote API** the agent must also be able to run API calls. Other agents are in the list but cannot be chosen. |

### Fields for the CLI methods

| Field | Description |
|---|---|
| **Kind** | The kind of AI CLI. If you choose **Custom** at the very end of the list, you write the command yourself. |
| **Version**, **Model**, **Effort** | Filled with defaults when you choose a kind. If you change them, the command and the name are composed again. |
| **Command preview** | Shows the final command in one line. |
| **Edit manually** | Press it to open the **Executable** and **Command** fields. To close them, press **Close editor**. |
| **Back to composed** | Shown only after you edited the command by hand. It goes back to the composed command. |

### Fields for the API methods

| Field | Description |
|---|---|
| **API service** | Choose one of **Claude (Anthropic)**, **GPT (OpenAI)**, **Gemini (Google)** and **Custom (OpenAI-compatible)**. The address and model are filled in. |
| **Model** | Required. You can also write a name that is not in the suggestions. |
| **API Base URL** | Write an address that starts with `http://` or `https://`. Example: `https://example.com/v1`. For a service where it is not marked `*`, leave it empty to use the default address. |
| **API key** | Required for a new connection. For a connection already saved, **(Configured)** is shown next to the field name. If you leave it empty and save, the existing key is kept. To delete the key, turn on **Delete the stored API key on save**. |

**Local API** for your own AI accepts only public internet addresses. Register a model in an internal network as **Remote API**.

## What you do in the list

Changes in the list are saved the moment you press. If it succeeds, only the look of the card changes, without a notice. If it fails, a red notice appears at the top.

| What | What to press | Result |
|---|---|---|
| Search | The search field above the list | Only rows whose name, kind or execution method contains the text remain. You cannot change the order while searching. |
| Turn on and off | The switch on the card | A card that is off is dimmed. An AI that is off does not appear in the lists for choosing. |
| Set your default AI | The circle on the card (**Set as my default AI**) | That AI becomes your default AI. If you choose the AI with the **System default** star, you follow the system default. If the system default changes later, your default changes with it. |
| Pin as a frequent AI | The pin on the card (**Pin to frequent AI**) | It moves to the top of the AI picker lists. To release it, press **Unpin**. |
| Set the system default | The star at the end of a system AI row (**Set as system default**) | A **System default** star appears next to the name. Only administrators can do this. |
| See the command or connection information | **View command** or **Connection info** at the end of the row | A small window shows the command, or the address, the model and whether a key is set. |
| Edit | **Edit** at the end of the row | The **Edit AI connection** window opens. The fields are the same as when adding. |
| Delete | **Delete** at the end of the row | Press **Delete** in the confirmation window **Delete AI connection**. |
| Change the order | Drag a card onto another card. Or put the focus on the handle at the left end of the card and press `↑` `↓` | This order is the order of the AI picker lists. When an administrator changes it, **The system fallback order was changed as well.** may appear. |

**Check launch**, **View command**, **Connection info**, **Edit** and **Delete** appear only in rows of AIs you can edit. That is you for your own AI, and an administrator for a system AI.

`*` next to a name means it is an API method but no API key is saved.

You can register up to 300 in each list.

## Check launch

See whether a saved AI really answers.

1. Press **Check launch** at the end of that AI's row in the list.
2. **Testing** appears on the card.
3. When it is done, it changes to one of the results below.

| Result | Meaning | What to do |
|---|---|---|
| **Launch OK** | The AI answered. For **Local CLI** of a system AI, this text also appears when it was stopped because it did not finish within 12 seconds. In that case it is not confirmed that it really answers. | Nothing. To check the login as well, use **Connection test** in **Tool installation**. |
| **Launch failed** | **Local CLI** of a system AI ended with an error, gave no answer or needs a login. | The last text left by the CLI is at the end of the red notice at the top. Look it up in [When an AI is not connected or cannot be used](../trouble/ai.md). |
| A reason in red (for example **API key error (authentication refused)**, **The target Agent is offline**) | For the remote CLI and the APIs, the reason of the failure is shown as it is. The same reason appears in the notice at the top. | Fix the field or agent that matches the reason. |
| **Cannot check** | It was not run. For the remote CLI and the APIs, the reason appears in the notice. (Example: **API key is not set**) | Solve the reason and press it again. |

- Results are not saved. They disappear when you open the screen again.
- The launch check uses the saved values. There is no check button in the add and edit windows. **Save** first, then press it in the list.
- For the remote CLI it can take up to 2 minutes until the result appears. For the APIs it waits up to 30 seconds.

> [Figure ai-connections-2] Screen to capture: the AI list with **Launch OK** on one row and **Cannot check** on another

## On a phone

- In **More** › **AI Management** › **List** you can add, edit, delete and check launch.
- You cannot change the order.

## Related pages

- [A tour of the AI settings screens](overview.md)
- [Agents](agents.md)
- [Install and sign in to tools](tools.md)
- [Choose the instruction, execution and review AIs](roles.md)
- [When an AI is not connected or cannot be used](../trouble/ai.md)
