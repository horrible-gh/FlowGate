# Work with messages

## Copy the original text

Press **Copy original text** at the head of a message. **Copied** appears. For an AI's answer, the original Markdown is copied.

## Edit your message

1. Press **Message menu** on your message.
2. Press **Edit**.
3. Edit it and press **Save**. `Ctrl+Enter` also works. To stop, press **Cancel** or `Esc`.

You can edit only messages that you wrote and that are already saved.

## Delete your message

1. In **Message menu** on your message, press **Delete**.
2. When **Delete this message?** appears, press **Delete**.

**Deleted message** remains in its place. An AI's answer has no delete menu.

## Resend a message that failed to send

If a message shows **Could not send.** or **Not sent**, press **Retry**.

A message that could not be sent because the server did not respond shows **Resending in (number)s**. If you wait, it is sent again by itself. If it still fails after several tries, it stays at **Not sent**, and then you have to press **Retry**.

## Choose what to send to the AI (checkpoint)

Leave out earlier conversation and choose from which message on it is sent to the AI.

1. Press **Message menu** on the message to use as the starting point.
2. Press **Send from this message (included)** or **Send from the next message (excluded)**.
3. The row **▼ Sent to the AI from here** appears there.

To remove it, press **Clear** on the row or **Clear checkpoint** in the menu.

This menu is shown only when **Context** in [Chat settings](settings.md) is **Use checkpoint** or **Checkpoint + at most X turns**.

## See files the AI changed

An answer in which the AI changed files has a **Work change** card.

1. Press a file name on the card or **View changes**.
2. In the changes window, look at the differences file by file.
3. At the top of the window, choose how to view them: **Changes** or **Full**.

> [Figure chat-messages-1] Screen to capture: the **Work change** card below an AI answer, and the changes window opened by pressing **View changes**

## Decide on a command the AI requested

When the AI wants to run a command, the row **Command awaiting approval · (count) finished** appears in the conversation, with the command and the **Reject** and **Run** buttons below it.

1. Read the command.
2. Press **Run** or **Reject**.

- If you run it, the row changes to **Commands running · (count)**, and to **Commands run: (count)** when it ends.
- A rejected command is not run, and **Rejected (count)** is added to the row.
- Press **Open the command list** at the end of the row to see the result of each command.
- To stop being asked every time, change **Command approval** in [Chat settings](settings.md).

> [Figure chat-messages-2] Screen to capture: the **Command awaiting approval** row in the conversation, with the command and the **Reject** and **Run** buttons below it

## Allow blocked work this one time

When **엣지 컨텍스트** in [Chat settings](settings.md) is **High**, the AI sometimes stops without doing what you asked. Below that answer, the blocked work is shown on one line with an **Allow this time** button. Example: **Edit the source without Investigation, Design**

1. Read what was blocked.
2. To have it done, press **Allow this time**. The AI chosen now is called right away and carries on with that work. The button is replaced by **✓ Allowed this time**.

- It is allowed only once. If it is blocked again later, press it again on that answer.
- Only the person who called for that answer can press it. Other people see only what was blocked.
- It cannot be pressed while the AI is answering or a message is being sent.
- The mode does not become wider. For work that edits the source, the mode must be **Edit** or **Edit once**. If an answer called with **Edit once** was blocked without changing anything, that one time carries over unless you change the mode afterwards.

> [Figure chat-messages-3] Screen to capture: the line **Edit the source without Investigation, Design** and the **Allow this time** button below an AI answer

## Check a call that ended without an answer

If **AI call ended without a reply** appears with a box **Last message · not added to the conversation** below it, press **View all** to read the AI's last words. The box appears only if the AI left any. Then call it again with **Call AI** in **More**.

## Related pages

- [Choose an AI and send](send.md)
- [Attach files and images](attach.md)
- [Chat settings](settings.md)
- [When chat does not answer or the mode does not change](../trouble/chat.md)
