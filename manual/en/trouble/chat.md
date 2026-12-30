# When chat does not answer or the mode does not change

Look up the text shown on the screen. The two at the top are the most common.

## The two most common cases

| Symptom | Cause | How to fix it |
|---|---|---|
| You sent a message but the AI does not answer. There is no error text and no **AI is replying…** either | **On send** is at its first value **Do nothing**. The message is only saved | In the **Chat** tab of **Settings**, change **On send** to **Call AI**. For a message already sent, press **Call AI** in **More**. [Choose an AI and send](../chat/send.md) |
| You asked it to fix something or place a card, but the AI does not do it | The mode is **Read** or **Execute** | Change to **Edit once** or **Edit** and ask again. [Read, Execute and Edit modes](../chat/modes.md) |

## When chat does not open or you cannot type

| Symptom | Cause | How to fix it |
|---|---|---|
| The **Conversation** tab cannot be pressed, or the panel is empty and dimmed. On a phone, **Pick a flow to open its chat.** | No Flow is open | Open a Flow. On a phone, press **Choose a flow**. [Start a chat](../chat/basics.md) |
| **You may not create a chat in this Flow** | You have no permission to change documents in this project | Ask a project administrator for the permission |
| The input field and **Send** cannot be pressed, and a notice about permission is above the input area | Same as above | Same as above |
| **A disposed Flow cannot get a new chat** | The Flow is disposed | Chat in another Flow |
| **Archived flow · View only** on a phone | The Flow is archived, so it can only be read | Press **Restore** on that line |
| **Could not load the conversation.**, **Could not load the chat list.** | The conversation or the list could not be read | Press **Retry** next to it |
| **Conversation creation failed — input preserved**, **Could not create a chat** | The chat could not be created when you sent the first message. Your text is still in the input field | Send it again |

## When you cannot choose an AI

| Symptom | Cause | How to fix it |
|---|---|---|
| **No AI** on the AI picker button, and the notice **No AI is available to call** | There is no AI you can use | Register an AI. [Add an AI connection and check that it runs](../ai/connections.md) |
| **AI list error** on the AI picker button | The AI list could not be read | If it continues, tell an administrator |
| **Sending is paused: this chat's AI could not be checked** | The AI saved in this chat could not be read | Press **Try again** next to it |
| **This chat's AI is not available; switched to the default AI** | The AI chosen in this Flow or the AI that last answered in this chat can no longer be used | Use it as it is or choose another AI |
| You changed the AI in another chat and the AI of this chat changed too | The chosen AI is saved once per Flow, not per chat | This is normal. Check the name on the AI picker button before you send. [Choose an AI and send](../chat/send.md) |
| **Could not save the AI choice of this chat** | The chosen AI could not be saved | Choose it again |

## When a message is not sent

| Symptom | Cause | How to fix it |
|---|---|---|
| **Could not send.** in the bubble, with **The server refused the message**, **Not permitted**, **Conversation not found**, **Conflicted with another request** or **Server error** | The server did not accept the message | Press **Retry** in the bubble. If it is **Not permitted**, ask for the permission |
| **Not sent** and **Resending in (count)s** in the bubble. **Reconnecting…** in the header | The connection to the server was lost | Wait and it is sent again by itself. To send it now, press **Retry** |
| **Send** cannot be pressed | There is nothing to send, an image is still uploading, or a failed image is attached | Wait for the upload. For a failed image, press **Retry** or remove it. [Attach files and images](../chat/attach.md) |

## When the AI's answer does not finish or fails

| Symptom | Cause | How to fix it |
|---|---|---|
| It stays at **Will answer once the card run ends** | A card is running, so the call is waiting | It answers when the card run finishes. To stop waiting, press **Stop** on the line. The card run continues. [Read, Execute and Edit modes](../chat/modes.md) |
| **AI call ended without a reply** | The AI ended without leaving an answer in the conversation | See the last words of the AI with **View all**, and call it again with **Call AI** in **More**. [Work with messages](../chat/messages.md) |
| **The AI call reached its time limit.** | It went over **Chat max time** | In the **AI** tab of **Settings**, raise **Chat max time** or change it to **No limit**. [Chat settings](../chat/settings.md) |
| **The AI call failed. Saved replies are preserved**, **The AI call result could not be verified**, **Could not call the AI** | The AI run failed | Call it again. If it continues, see [When an AI is not connected or cannot be used](ai.md) |
| A text about an agent and a working directory, such as **No remote working directory is set. Set one in Edit Agent** | The work folder setting of an AI that runs on an agent is wrong | Correct the agent settings as the text says. [Agents](../ai/agents.md) |
| **Could not confirm the stop. Press stop again**, **Could not stop the AI call** | The result of the stop request is unknown or it failed | Press **Stop the AI call** again |
| **Written before message #(number) was seen.** | The answer did not read a message you sent while the AI was writing | Wait for the answer that follows, or press **Call AI** in **More** |

## When the mode does not change or is not what you expected

| Symptom | Cause | How to fix it |
|---|---|---|
| **Execute**, **Edit once** and **Edit** are dimmed and **Only switching to Read is allowed while this flow's Graph run is running, paused or stopping, or before its run status is confirmed** appears | A card is running, paused or stopping, or the run state has not been read yet | Press it again after the run finishes or stops. Until then use **Read**. In a Flow you have just opened it is released after a moment |
| You sent with **Edit** but the AI does not edit. **Read** is on the **AI is replying…** line | A card is running, paused or stopping, so that call was handled as read | Send the same request again after the card run finishes. The saved mode is unchanged and the one use of **Edit once** was not spent |
| The mode is **Edit** but the AI does not edit, and below the answer there is a line such as **Edit the source without Investigation, Design** and **Allow this time** | **엣지 컨텍스트** is **High** and a step is missing or the work is not in the requirement | To have it done just this once, press **Allow this time**. To keep it from being blocked again, change it to a value other than **High** in the **Chat** tab of **Settings**. [Chat settings](../chat/settings.md) |
| **Could not read the 엣지 컨텍스트 setting, so it answered as "Default"** | When that answer was called, the value or rules of **엣지 컨텍스트** could not be read | You can use the answer as it is. If it keeps appearing, tell an administrator |
| **A chat cannot change the source while this flow's Graph run goes on. Use the read mode** | While a card is running, the chat AI cannot edit the source | Try again after the run finishes or use **Read** |
| **Could not change the AI source mode** | Saving the mode failed | Press it again. If it continues, check the connection and your project permission |
| **Could not load the chat settings. They are read again before the next AI call, which runs read-only if that fails too** | The chat settings could not be read | Choose the mode again after the connection is back |
| You pressed **Edit once** and it became **Read** when the answer finished | This is normal. After one use it goes back to **Read** | To edit again, press **Edit once** again or keep it at **Edit** |
| You sent with **Edit once**, stopped it right away, and it became **Read** | A call stopped before it started also counts as the one use | Press **Edit once** again and send |
| You lowered the mode and a running command stopped. **Stopped: you changed the edit mode.** | Lowering the mode also applies right away to the call that is answering. That call does not get wider rights even if you raise the mode again | Raise the mode again and send the same request anew |
| The mode is **Read** but the AI left an answer to a card's question | Answering card questions for you works in any mode. It needs only the permission to create documents in this project | This is normal. [Read, Execute and Edit modes](../chat/modes.md) |
| On a phone you asked with **Edit** to place a card, but it is not done | A chat AI called from a phone cannot handle cards | Ask on a PC |
| The mode buttons are not visible on a phone in landscape | The tool row is folded | Press **More tools** |

## When a command does not run

| Symptom | Cause | How to fix it |
|---|---|---|
| **Rejected by the command policy in chat settings. Nothing was run.** | **Command approval** is **Refuse all** | In the **Chat** tab of **Settings**, change **Command approval** to **Ask me** or **Always approve**. [Chat settings](../chat/settings.md) |
| **Withdrawn: the approval wait ran out.**, **Closed: the AI call was stopped.** | You did not decide in time, or the call stopped meanwhile | Call the AI again and press **Run** when the request appears |
| **This command request was already handled** | The request has already been decided | Nothing to do |

## Images and long text

| Symptom | Cause | How to fix it |
|---|---|---|
| You dragged an image file onto the input field, but it is not attached to the message. **Drop files** appears and the **Attachments** window opens | A dragged file is uploaded to the attachments of the Flow, not to the message | To attach it to the message, copy the image and paste it into the input field (`Ctrl+V`). Delete a file uploaded by mistake in the **Attachments** window. [Attach files and images](../chat/attach.md) |
| **Only PNG, JPEG, GIF and WebP images can be attached** | The image has another format | Convert it or upload it in the **Attachments** window |
| **Up to 5 images per message** | There are more than 5 images | Send them in parts |
| **The image is over 5 MB**, **The image cannot be read**, **Upload failed** | The image is too large, cannot be read or could not be uploaded | Press **Retry** or remove it with **Remove image** |
| **This image is gone (cleaned up after 24 hours). Remove it** | An image that was attached but not sent has been deleted | Remove it and attach it again |
| Pasted text does not go into the input field but becomes a piece | Text over 1000 characters or 20 lines becomes a piece. This is normal | Send it as it is or press **Expand into message** |
| **Could not make a file**, **Over the file size limit** | The pasted text could not be made into a file or is too large | Press **Retry**, or remove it and paste it in parts |
| **Cannot expand: over the message limit (65,536 bytes)** | If expanded, it goes over the limit of one message | Send it as a piece |
| When you drag a file in, **Cannot upload here: No Flow is open**, **… This Flow is archived**, **… Read-only**. After you drop it, **Files were not uploaded: …** | Files cannot be uploaded in this state | Open or restore the Flow, then upload again |

## Quick messages and voice

| Symptom | Cause | How to fix it |
|---|---|---|
| **Could not save. Please try again in a moment.** in the quick message window, or **Could not delete it.** on a row | Saving or deleting failed | Try again after a moment. [Quick messages](../chat/quick-messages.md) |
| **Could not save the order, so it was put back.** | Saving the order failed | Move it again |
| There is no microphone button | Voice input is not installed | Ask an administrator to install it. [Voice input](../chat/voice.md) |
| The microphone is dimmed with **Voice input · turned off by an administrator** | An administrator turned it off | Ask an administrator |
| **Microphone access was not allowed. Check the permission in the browser address bar.** | The browser blocked the microphone | Allow the microphone in the site permissions of the address bar |
| **No speech recognized.**, **Recording stopped after 2 minutes.**, **Recordings are limited to 2 minutes.** | No speech was recognized or it went over 2 minutes | Record again. Speak in parts of less than 2 minutes |
| **The voice module is not responding.**, **Voice input is off.**, **Live transcription is running. Try again when it ends.** | The voice feature of the server has a problem or another transcription is running | Try again after a moment. If it continues, tell an administrator |

## Other

| Symptom | Cause | How to fix it |
|---|---|---|
| **Could not copy to the clipboard. Copy the text below by hand.** | The browser blocked copying | Copy the text in the box below yourself or press **Copy again** |
| **Could not save chat settings** | Saving the settings failed | Choose it again |

## Related pages

- [Choose an AI and send](../chat/send.md)
- [Read, Execute and Edit modes](../chat/modes.md)
- [Chat settings](../chat/settings.md)
- [When an AI is not connected or cannot be used](ai.md)
- [When a run does not start or stops](run.md)
