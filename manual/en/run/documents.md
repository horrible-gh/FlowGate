# View and edit card documents

Open and read the instruction and report a card has made, edit them directly, and approve or reject them.

## Open a document

You can open a document from two places.

- Canvas: press a document icon on the card. There is one icon for each document.
- Inspector: select the card and, in the **Documents** tab, press the name in the **Instruction** or **Report** row, or the document icon (**Open**) at the right of the row.

The document window opens in view mode. If you open a document that has no body yet from an Inspector row, it opens directly in edit mode (in view mode when it cannot be edited). From a canvas icon it opens in view mode even without a body. To write, press **Edit** at the bottom of the window. You can have several windows open at once.

> [Figure run-documents-1] Screen to capture: the **Documents** tab of the Inspector with a Task card selected, showing the **Instruction** and **Report** rows and the icons at the right of the rows

If a row has no document, **No document** is shown and there is no open button. A document without a body is shown as **Body empty**.

## Read the state of a row

| Mark | Meaning |
|---|---|
| **Pending review** | Not approved yet |
| **Approved** | The document is approved |
| **Rejected** | The document is rejected |
| **Revised** | The document was revised |
| **⚠** | The body cannot be read. Hover over it to see one of **File path is not recorded**, **File not found**, **Path could not be resolved** or **Read error (check permissions and encoding)** |

## Edit directly

1. Press **✎** (**Edit**) in the row. If the document window is already open, press **Edit** at the bottom of the window. An approved row of a done card has no ✎. Open the document and press **Edit** at the bottom of the window.
2. Edit the body.
3. Press **Save**. `Ctrl+S` does the same.

To stop, press **Cancel** or **Close**. If there is unsaved text, **Discard the unsaved changes?** appears. Choose **Discard** or **Keep editing**.

The window of a document that cannot be edited has no **Edit**, only **Close**. A person who can only view sees **Edit**, but pressing **Save** shows **No permission to read or edit this document** and nothing is saved.

### When it was saved elsewhere first

If **It was saved elsewhere first. Your text is kept; check the latest and merge by hand** appears when you save, do this.

1. Read the latest body from the server in the **Latest content (for comparison)** field.
2. Combine it into your text by hand.
3. Press **Adopt merged text**, then **Save**.

### When the body cannot be read

If the document window shows **Body unreadable**, press **Recover** (only when it is shown) or **Re-enter body** at the bottom of the window. When recovery succeeds, **The body was recovered.** appears.

## Write directly in a row without a document

1. In a row that shows **No document**, press **Write**.
2. Write the body in Markdown.
3. Press **Save**. If you press **Cancel**, nothing is created.

If the card is open in a run, **The card is open in the run. If this line is the card result, the saved document is registered as the result and the card waits for approval. A result needs a body.** appears at the top of the window. In that case the result row cannot be saved without a body.

## Have an AI edit just one document

1. Press the robot icon (**Call AI**) in a row that has a document. An approved row of a done card does not have this icon.
2. Choose an AI in the **Call AI** window.
3. Write what to change in **Opinion**. You can leave it empty.
4. Press **Run**.

While it runs, the icon in the row changes to **AI working**. If another AI is running in the same Flow, **Another AI run is working in this flow.** appears and it does not run.

## Download and upload as a file

- **Download**: downloads the document saved on the server as a file. Unsaved edits are not included.
- **Upload**: replaces the whole document with the content of the file you choose. Only Markdown and text files can be uploaded. When it is done, **The document was replaced with the file content.** appears. If the file has a document header (front matter) at the top, that header is dropped and the current document's header is kept. A file downloaded from another document is not blocked, so check the file before uploading.

## Approve (✓)

Press ✓ at the far right of a row in the **Documents** tab. When you hover over it, the row name is in front, as in **Report Approve**.

- The document becomes **Approved**.
- A document without a body cannot be approved. ✓ is off and **The document is empty** or **Decision unavailable in the current state** appears.
- While the card's AI is working or a review is running, ✓ is off. Press it when they are done.
- Only people with permission to approve or reject documents can press ✓ and ✗. Permission to write in the project is not enough.

## Reject (✗)

✗ appears only on **documents that are already approved**. In an **Approved** row, ✗ is in the place of ✓. A document that is not approved has no reject button. In that case edit it directly or have it edited with **Call AI**.

> **Read this before you press it.**
>
> - ✗ acts the moment you press it, without a confirmation window.
> - There is no field for a reason. The history records it as **Rejected on the card (no reason given)**.
> - **If you press ✗ on a document of a card that is already done, that card and every later card that used its result go back to Ready.** The changes those cards merged into the group branch are taken back too. Approved documents of the later cards go back to **Pending review**. This is so even if you only want to fix one letter.
> - Bodies and the approval and rejection history are not deleted.

✗ may be there but off. If hovering over it shows **Decision unavailable in the current state (document_rejection_recovery_required)**, the run records needed to take the card back safely do not exist. This document cannot be rejected. Open the document and fix it with **Edit**, or place a new card after it to fix it.

After a rejection, this happens.

| Rejected document | What changes with it | When you run again |
|---|---|---|
| Report | The card's approved instruction does not change when you reject | The approved instruction is kept and only the report is written again |
| Instruction | The report, if it was approved, is rejected too | The card starts again from writing the instruction |

If you rejected while the run was idle, the cards that went back do not open again by themselves. You must press **Next Step** or **Run All** in the toolbar. If you rejected during **Run All**, the cards that went back may open again as their turn comes. If you do not want them to open again, press **Stop** first and reject after everything has stopped.

Even if the cards going back include a Confirm card, content its approval already merged into the merge target branch and content pushed to the remote do not go back. For details see [Run a Flow](run.md) and [Rewind](rewind.md).

A rejected row shows ✓ again. You can approve the document again with ✓, but cards that already went back to **Ready** and changes that were taken back do not return with ✓.

## View the review and rejection history

Press the clock-shaped button in the row to open the **Review history** window.

- Filter with **All**, **Rejections** and **AI reviews** at the top.
- An AI review entry shows the verdict (**Pass**, **Hold** or **(count) finding(s)**), the review AI's name and the list of findings.
- If there is no history, **No history.** appears.

## On a phone

The phone screen has no place to open, edit, approve or reject card documents. Do it on a PC.

## Related pages

- [AI review](review.md)
- [Answer the AI's questions](qna.md)
- [Rewind](rewind.md)
- [Run a Flow](run.md)
- [When documents, reviews or approvals are blocked](../trouble/review-approve.md)
