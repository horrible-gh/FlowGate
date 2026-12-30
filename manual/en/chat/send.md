# Choose an AI and send

## First: change **On send** to **Call AI**

The initial value of **On send** is **Do nothing**. If you send like this, the message is only saved and the AI does not answer. No error text appears either.

1. Press **Settings** in the bottom row of the input field.
2. In the **Chat** tab, change **On send** to **Call AI**. It is saved as soon as you choose it.

| **On send** | What happens after you send |
|---|---|
| **Do nothing** | The message is only saved. The AI does not answer |
| **Call AI** | The chosen AI answers right away |
| **Copy mention** | A mention that points to this chat is copied to the clipboard |

- This is a setting of your account. It applies to all chats.
- If there is no AI you can use, **Call AI** cannot be chosen. See [Add an AI connection and check that it runs](../ai/connections.md).

> [Figure chat-send-1] Screen to capture: the **On send** list open in the **Chat** tab of the **Settings** window, showing its three values

## Choose an AI

1. Press the AI name button (**Choose AI**) at the far left of the bottom row of the input field.
2. Choose an AI from the list. The chosen AI is saved per Flow, not per chat. When you open another chat in the same Flow, the AI you just chose is still selected. It is separate from the AIs other people choose.

The list is in the order **Frequent AI**, **My AI**, **System AI**. Your default AI is marked **Default**. If there are many AIs, a search field (**Search AI by name**) appears at the top. If nothing matches, **No matching AI** is shown.

When the button shows other text instead of an AI name:

| Text | Meaning |
|---|---|
| **Loading** | The list is being read |
| **AI list error** | The list could not be read |
| **No AI** | There is no AI you can use. The button cannot be pressed |

To pin AIs you use often to the top of the list, use **Pinned AI** in [Chat settings](settings.md).

> [Figure chat-send-2] Screen to capture: the AI picker list open in the input area, showing the **Frequent AI**, **My AI** and **System AI** groups

## Send

1. Type in the input field (**Type a message**). Press `Shift+Enter` for a new line.
2. Press `Enter` or **Send**.

- **Send** can be pressed only when there is at least one of these: text, a quick message that is on, an attached image, or a long-text piece.
- It cannot be pressed while an image is uploading or has failed.
- The message you sent is marked **Sending** for a moment.

## Call an AI on messages already sent

You can also call an AI after sending with **Do nothing**.

1. Press **More** at the far right of the bottom row of the input field.
2. Press **Call AI**. The chosen AI reads the conversation so far and answers.

While it answers, the item's name changes to **AI call running**. You can use it only after the chat has been created.

**Copy mention** in the same menu copies a mention that points to this chat. When it works, **Mention copied** appears.

## While the AI is answering

- The conversation shows **AI is replying…** and the header is marked **Chat AI running**.
- The **Send** button changes to the **Stop the AI call** button.

### Stop

Press **Stop the AI call**. **AI call stopped** remains in the conversation. The message you sent is not deleted. If you stop before the AI call has started, **AI call stopped. Your message was saved** appears.

### Send again while it is answering

You can send without waiting for the answer to finish. This is what happens when **On send** is **Call AI**.

1. Type and press `Enter`.
2. The message is marked **Queued**, and the row **Will answer next, once the current reply ends** appears in the conversation.
3. When the current answer ends, the AI reads the waiting messages too and goes on to answer.

To cut off the current answer and have it answer again right away, press **Stop now and answer again** on that row. If the AI was editing files, **An edit in progress may be left half done** is shown.

## While cards are running

- You can call an AI even while cards are running. Such a call is handled as read-only. An answer written while a card's AI was working is marked **Read while a card ran**. Hover over it to see **Read while a card of the flow was running. Files the card was changing may have changed since.**
- Even if the mode is **Execute**, **Edit once** or **Edit**, calls made during a card run are handled as read-only.
- If the row **Will answer once the card run ends** appears in the conversation, that call waits until the card run ends and then answers. **Stop** on the row cancels only the waiting. The card run continues.

For modes, see [Read, Execute and Edit modes](modes.md).

## Related pages

- [Read, Execute and Edit modes](modes.md)
- [Work with messages](messages.md)
- [Chat settings](settings.md)
- [Keyboard shortcuts](../shortcuts.md)
- [When chat does not answer or the mode does not change](../trouble/chat.md)
