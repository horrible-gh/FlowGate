# Chat settings

Press **Settings** in the bottom row of the input field to open the **Settings** window. Its tabs are **Chat**, **Voice** and **AI**.

- Values are saved the moment you choose them. There is no save button.
- Move the window by dragging its title bar. To close it, press its close button. `Esc` works only after you have pressed a button or field inside the window. It does not close the window right after you open it, or after you press the title bar or an empty area.
- If the input area is too narrow to show the **Settings** button, press **Chat settings** in **More**.

> [Figure chat-settings-1] Screen to capture: the **Chat** tab of the **Settings** window, showing every row from **On send** to **엣지 컨텍스트**

## The **Chat** tab

| Row | Values | Initial value |
|---|---|---|
| **On send** | **Do nothing**, **Call AI**, **Copy mention** | **Do nothing** |
| **Context** | **Last (count) turns**, **Custom**, **All**, **Use checkpoint**, **Checkpoint + at most X turns** | **Checkpoint + at most X turns** |
| **Command approval** | **Ask me**, **Always approve**, **Refuse all** | **Ask me** |
| **Command limit** | A time and unit, or **No limit** | — |
| **Card follow-up** | A number and **times**, or **Off** | 3 times |
| **엣지 컨텍스트** | **Default**, **Low**, **Medium**, **High** | **Default** |

### **On send**

Sets whether an AI is called when you send a message. To get answers from an AI, change it to **Call AI**. For details, see [Choose an AI and send](send.md).

### **Context**

How much of the earlier conversation the AI reads when it answers.

- **Custom** and **Checkpoint + at most X turns** show an extra number field. If the number is out of range, **Enter a whole number from (min) to (max)** appears.
- To set a checkpoint, see [Work with messages](messages.md).

### **Command approval**

What happens when the AI wants to run a command.

| Value | What it does |
|---|---|
| **Ask me** | The row **Command awaiting approval · (count) finished** appears in the conversation, and the command runs only after you press **Run** |
| **Always approve** | Runs it without asking |
| **Refuse all** | Rejects everything |

### **Command limit**

How long one command may run. Set it from 1 second to 30 minutes, or leave it at **No limit**. In a new chat, you can change it after sending the first message.

### **Card follow-up**

How many times this chat's AI is called again when a card run started by this chat stops. Set it from 1 to 10 times, or to **Off**. In a new chat, you can change it after sending the first message.

### **엣지 컨텍스트**

Sets how firmly the chat AI holds out when you ask it to skip a step or to do something that is not in the requirement. The steps are, in order: requirement/bug → investigation → design → work → test.

| Value | What the AI does |
|---|---|
| **Default** | Answers without any special rules |
| **Low** | Finishes what you asked first. Suggestions you did not ask for get only one line at the end of the answer |
| **Medium** | If a step is missing or the work is not in the requirement, it explains why and offers an alternative before working, and comes to an agreement with you. If you ask again, it does as you say |
| **High** | If an earlier step is missing or the work is not in the requirement, it does not do it and asks. It does not do it even if you ask repeatedly. To have it done, press **Allow this time** |

- One value is saved per person and applies to all your chats.
- What the mode allows does not change. Even at **High**, it answers questions, looks things up and writes the documents you ask for.
- At **High**, if any of requirement, investigation or design is missing, the server also blocks editing the source and running Task and Test cards. For investigation and design, placing the card is not enough; it must be done. If the missing Research and Design cards run before the Task card in the same run, the run is not blocked.
- To have blocked work done just once, see **Allow this time** in [Work with messages](messages.md).
- The row name is a value stored on the server, so yours may be different.

## The **Voice** tab

See [Voice input](voice.md).

## The **AI** tab

| Row | What it does |
|---|---|
| **Pinned AI** | Choose an AI with **Pin an AI** to show it under **Frequent AI** in the AI picker list. To take it out, press the unpin button next to its name |
| **Title AI** | The AI that titles new chats. Choose **Off**, **Same AI that replied**, or another AI |
| **Auto-approve test reviews** | What happens when the chat AI asks to review test cases it edited itself. When on, it is approved without asking. When off, **Test case self-check request** appears in the conversation and you press **Approve** or **Reject**. The initial value is off |
| **Chat max time** | The time one AI answer may take. Set it from 1 minute to 7 days, or leave it at **No limit** |

- When **Chat max time** is exceeded, the AI call ends and **The AI call reached its time limit.** remains. In a new chat, you can change it after sending the first message.
- If your settings cannot be read, **Could not load my AI settings.** appears. Press **Retry**.

## Related pages

- [Choose an AI and send](send.md)
- [Read, Execute and Edit modes](modes.md)
- [Voice input](voice.md)
- [When chat does not answer or the mode does not change](../trouble/chat.md)
