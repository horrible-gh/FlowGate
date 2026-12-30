# Read, Execute and Edit modes

The mode sets how far an AI called from chat may touch the source, documents and cards. It has nothing to do with edits that a person makes directly on the canvas.

The initial value is **Read**. To have the AI write documents or place cards, first change it to **Edit once** or **Edit**.

## Change the mode

1. In the bottom row of the input field, find the four icons to the right of the AI picker button.
2. Press the icon of the mode you want. When it is saved, the selection mark moves.

The icons have no text. A description appears when you hover over one. From left to right:

| Mode | Description shown when you hover over it |
|---|---|
| **Read** | **The AI only reads the source and runs no commands** |
| **Execute** | **The AI may run commands such as tests and builds, but does not change the source or documents** |
| **Edit once** | **The AI may change the source for this answer and the work of the cards it runs only** |
| **Edit** | **The AI may change the source** |

> [Figure chat-modes-1] Screen to capture: the four mode icons in the bottom row of the input field, with **Read** selected and the description shown while hovering over **Edit**

- The mode is remembered per person and per Flow. In one Flow, all your chats use the same mode. It is separate from other people's modes.
- While the AI is answering, the **AI is replying…** row shows the permission actually in force (**Read**, **Execute** or **Edit**).

## What the AI can do in each mode

| What the AI wants to do | **Read** | **Execute** | **Edit once**, **Edit** |
|---|---|---|---|
| Read the source, documents and canvas | ○ | ○ | ○ |
| Answer in the conversation | ○ | ○ | ○ |
| Run commands (tests, builds and so on) | × | ○ | ○ |
| Edit source files | × | × | ○ |
| Write and edit documents (including writing requirements) | × | × | ○ |
| Place cards on the canvas | × | × | ○ |
| Start a Flow run | × | × | ○ |
| Discard a card, undo a discard | × | ○ | ○ |

- If you ask for a change in **Read**, the AI does not make it.
- There is one exception. The chat AI can answer a question left by a card's AI even in **Read** and **Execute**. The answer is saved to the question in that card's document. This depends on your permission, not on the mode; it works if you have permission to create documents in this project. For questions and answers, see [Answer the AI's questions](../run/qna.md).
- To have it place cards or run the Flow, the mode must be **Edit once** or **Edit**, and you must also have permission to edit documents in this project. Discarding a card and undoing a discard need the same permission.
- Even when the mode allows it, a command also goes through **Command approval** in [Chat settings](settings.md). With **Ask me**, the row **Command awaiting approval · (count) finished** appears in the conversation, and the command runs only after you press **Run**.
- If **엣지 컨텍스트** in [Chat settings](settings.md) is **High**, editing the source and running Task cards are blocked when a step is missing, even if the mode allows them. You can lift the block one time with **Allow this time** below the answer.
- When an AI called with edit permission changes the source and finishes, FlowGate commits the changes and leaves the row **Committed the chat's changes: …** in the conversation. If you called it on a PC, a **Chat work (time)** card also appears on the canvas.

## **Edit once**

Only the next AI call goes out with edit permission.

1. Press **Edit once**.
2. Send a message.
3. When the answer ends, the mode returns to **Read**.

- To have it edit again, press **Edit once** again or set **Edit**.
- If you stop right after sending, before the AI call starts, that one time is still used up. The mode becomes **Read**.

## Lowering the mode takes effect right away

If you switch to a narrower mode while the AI is answering, it applies to that answer right away. If a command that the lower mode does not allow was running, it is stopped, and **Stopped: you changed the edit mode.** remains in the command history.

Raising the mode applies from the next call. A call that is already answering does not become wider. A call that was narrowed once does not become wider even if you raise the mode again.

## When the mode buttons cannot be pressed

While cards are running, paused or stopping, **Execute**, **Edit once** and **Edit** are dimmed and only **Read** can be pressed. Hovering shows this text.

**Only switching to Read is allowed while this flow's Graph run is running, paused or stopping, or before its run status is confirmed**

- Press again after the run has ended or stopped. Until then, use **Read**.
- Right after you open a Flow, the buttons are also locked until the run status has been read.
- If you do not have permission to edit documents in this project, the whole input area is read-only. None of the four mode buttons can be pressed.

## Calls sent while cards are running

Even if the mode is still **Execute**, **Edit once** or **Edit**, an AI called while cards are running, paused or stopping is handled as read-only. The **AI is replying…** row is marked **Read**.

- The saved mode does not change. Calls made after the card run ends use the mode you chose.
- A call handled as read-only does not use up the one time of **Edit once**.
- For edits, send the same request again after the card run ends.

Sometimes the row **Will answer once the card run ends** appears in the conversation. That call waits for the card run to end and then answers. To give it up, press **Stop** on the row. Only the waiting is canceled; the card run continues.

## On a phone

- You use the same four icons. With the phone turned sideways, press **More tools** to see them.
- A chat AI called from a phone cannot place, run or discard cards, whatever the mode. Ask for card work on a PC.

## Related pages

- [Choose an AI and send](send.md)
- [Chat settings](settings.md)
- [Place and connect cards](../cards/place-connect.md)
- [Run a Flow](../run/run.md)
- [When chat does not answer or the mode does not change](../trouble/chat.md)
