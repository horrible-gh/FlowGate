# Attach files and images

There are two ways to attach things.

| What you attach | Where it goes | How |
|---|---|---|
| Images, long pasted text | One message | Paste into the input field |
| Files (image files too) | The Flow | The **Attachments** window, or drag and drop onto the designer screen |

A file you drag and drop is not attached to a message. Even if you drop it on the input field, it is uploaded as an attachment of the Flow.

## Attach an image to a message

1. Copy an image and paste it into the input field (`Ctrl+V`).
2. A small picture appears above the input field. Wait until **Uploading** disappears.
3. Send the message. You can send only the image, without text.

- Only PNG, JPEG, GIF and WebP work.
- Up to 5 images per message, up to 5 MB each.
- To take one out, press **Remove image** on the picture.
- The input area has no button for choosing an image. Pasting is the only way to attach one to a message.
- If you drag an image file onto the input field while a Flow you can use is open, it is not attached to the message. **Drop files** appears on the screen and the file is uploaded as an attachment of the Flow. See "Upload files to a Flow" below.

Press a picture in a sent message to open the **Original image** window. You can use **Previous image**, **Next image** and **Download image**.

## Paste long text

If you paste text longer than 1000 characters or 20 lines, it does not go into the input field; it is attached above it as a file piece. Text you type yourself does not become a piece, however long it is.

- You can send once **Making a file** has passed.
- Press the piece to see all of it in the **Full pasted text** window.
- To put it into the input field as text, press **Expand into message**.
- To take it out, press **Remove pasted text**.

> [Figure chat-attach-1] Screen to capture: one image and one long-text piece attached above the input field

## Upload files to a Flow

Upload files that you do not want to attach to a message in the **Attachments** window. Uploaded files belong to the Flow, not to a message.

1. Press **Attachments** in the bottom row of the input field. **Attachments** in the toolbar at the top of the designer opens the same window.
2. Press **Add files** and choose files. You can also drag and drop files anywhere on the designer screen without opening the window. Before you drop them, the screen shows **Drop files** and the Flow name; when you drop them, the **Attachments** window opens.
3. The files appear in the list.

- You can upload up to 200 files per Flow. The window shows **Attachments (count)/(limit) · Test evidence (count)**.
- The administrator sets the size limit per file in the system settings.
- If a file with the same name exists, the **Name in use** window appears. Choose **Cancel**, **Keep both** or **Overwrite**.
- You cannot upload if no Flow is open, or if the Flow is archived or read-only. When you drag files in, **Cannot upload here: …** appears before you drop them.

> [Figure chat-attach-2] Screen to capture: the **Attachments** window with several files uploaded, showing the search field, the source buttons, the sort order and **Add files**

## What you can do in the **Attachments** window

| What to do | How |
|---|---|
| Find | Type a name in **Search files** |
| Filter by source | **All**, **AI attached**, **Uploaded**, **Test evidence** |
| Sort | **Newest first**, **Oldest first**, **By name** |
| Download | **Download** on the row. For several files, select them and press **ZIP download** |
| Delete | **Delete** on the row. For several files, select them and press **Delete** |
| Deselect | **Clear selection** |

Right after deleting, you can bring files back with **Undo (Ctrl+Z)**. After 5 seconds you cannot.

## Approve files the AI wants to upload

When the AI wants to upload files, the **Attachments** button gets a mark and its description changes to **Attachments · (count) awaiting approval**.

1. Look at the row **Attachments waiting for approval · (count)** in the conversation, or open the **Attachments** window. In the window, the requests are above the list.
2. In the window, you can look at the content first with **Preview** or **Download** on the request row.
3. Press **Approve** or **Reject**.

- An approved file becomes an attachment of the Flow. The row in the conversation changes to **(count) attached**.
- If a file with the same name already exists, choose **Keep both (default)** or **Overwrite** when you approve.
- A rejected request is marked **Rejected**, and the file is not uploaded.
- In a read-only Flow, **Approve** and **Reject** in the window cannot be pressed.

## See files linked in an answer

If an AI's answer links to files, **(count) file(s) linked in this answer** appears below it.

- Press a file name to show that file in the **Attachments** window.
- See the content with **Preview**.
- Download them all at once with **Download all (ZIP)**.
- Files that were deleted or changed are marked **Deleted** or **Changed**.

## Unsent text

Text, images and long-text pieces you have not sent stay in this browser, separately for each chat. They are still there when you come back from another chat. Attached images are deleted after 24 hours. Then **This image is gone (cleaned up after 24 hours). Remove it** is shown.

## Related pages

- [Choose an AI and send](send.md)
- [Work with messages](messages.md)
- [When chat does not answer or the mode does not change](../trouble/chat.md)
