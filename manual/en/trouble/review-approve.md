# When documents, reviews or approvals are blocked

Look up the text shown on the screen in the tables below. The columns are symptom, cause and how to fix it.

## When you cannot open or edit a document

| Symptom | Cause | How to fix it |
|---|---|---|
| The row shows only **No document** and has no open button | The row has no document yet | Press **Write** and write it yourself, or run the card. [View and edit card documents](../run/documents.md) |
| The **Documents** tab has no **Instruction** row | **Instruction** in the **Settings** tab of the card is **Omit** | Change **Instruction** to **Use** in the **Settings** tab |
| The document window has no **Edit**, only **Close** | The document cannot be edited | It cannot be edited in this state |
| Pressing **Save** shows **No permission to read or edit this document** | You have only view permission. **Edit** is still shown in this case | Ask a project administrator for the permission |
| **An AI run is active, so it cannot be saved. Save again after it ends** | An AI is running in the same Flow | Press **Save** again after the run finishes |
| **It was saved elsewhere first. Your text is kept; check the latest and merge by hand** | Another person or an AI saved the same document while you were editing | Look at **Latest content (for comparison)**, merge it into your text, then press **Adopt merged text** and **Save** in this order |
| **The document changed elsewhere. Your text was left as it is.** | The open document changed on the server | Check what changed, then press **Save**. If the notice of the row above appears when you save, merge as described there |
| **It cannot be edited in its finished state** **It cannot be edited after final approval** **This document cannot be edited now** | The document is in a state that cannot be edited | It cannot be edited in this state. If you want to reject an approved document with ✗ in the row, read this first. **✗ works right away without a confirmation window, and if the document belongs to a done card, that card and the later cards go back to Ready.** See "Reject (✗)" in [View and edit card documents](../run/documents.md) |
| **A card connection is required. Open the document from the card again** **A card document is edited only through its card connection. Open it from the card again** | The window was opened without going through the card | Open the document again from the canvas card or the **Documents** tab of the Inspector |
| **The document linked to the card changed. Your text is kept; the new document is not saved to automatically** | While you were editing, the row changed to another document | Copy your text, open the document again from the card and move the text there |
| **⚠** on the row, **Body unreadable** in the document window | The body file cannot be read | Press **Recover** (only when shown) or **Re-enter body** in the document window |
| **An AI run is in progress. Try again after it ends.** | The recovery was refused | Press **Recover** again after the run finishes |

## When **Write** or **Upload** does not work

| Symptom | Cause | How to fix it |
|---|---|---|
| **The instruction AI is writing the instruction. Save again when it is done.** **The card AI is working. Save again when it is done.** | The card's AI is writing that document now | Save again after it finishes |
| **This line already has a document. Opening it.** **The card result is already registered. Opening the registered document.** | A document was created in that row while you were writing | Copy your text and move it into the opened document with **Edit** |
| **A document registered as the result needs a body.** | You tried to save the result row of a running card without a body | Write the body, then save |
| **Only Markdown or text files can be uploaded.** | The file format is not accepted | Upload a Markdown file or a text file |
| **There are unsaved edits. Save or cancel them first, then upload again.** | A window is editing the same document | Press **Save** or **Cancel** in that window, then upload again |
| You edited the document header (front matter) at the top of a file and uploaded it, but it did not change | An upload changes only the body. The header in the file is dropped and the header of the present document is kept | This is normal. Choosing a file downloaded from another document by mistake is not blocked and changes the body, so check the file before you upload |
| **Another AI run is working in this flow.** in the **Call AI** window | Another AI is running in the same Flow | Press **Run** after it finishes |

## When ✓ and ✗ of a document cannot be pressed

| Symptom | Cause | How to fix it |
|---|---|---|
| ✓ of a document without a body is off with **The document is empty** or **Decision unavailable in the current state (document_decision_gate_refused)** | A document without a body cannot be approved | Write the body, then approve |
| ✗ is off with **Decision unavailable in the current state (document_rejection_recovery_required)** | Rejecting it would have to take the card back too, but the run records needed to do that safely do not exist | If the document can be fixed with **Call AI** or **Edit**, fix it. If not, place a new card after it to fix things |
| ✓ or ✗ is off with **Decision unavailable in the current state** | The card's AI is working or a review is running. Or a merge, a conflict resolution or the Git work of a Confirm card is in progress on a card in the range to be taken back. It is also off when you have no permission to approve or reject documents | Press it again after the work in progress finishes. If you have no permission, someone who has it presses it |
| ✓ or ✗ is off with **Select the current document again** | The state known to the screen differs from the server | Select another card, then select this one again |
| There is no ✗, only ✓ | A document that is not approved has no reject button | Edit it yourself with **✎** or have it edited with **Call AI** |
| After you pressed ✗, that card and the later cards became **Ready** and the documents of the later cards became **Pending review** | You rejected a document of a done card, so a rewind took place with it | If the run is idle, press **Next Step** or **Run All** in the toolbar. If **Run All** is running, the cards may open again as their turn comes. [Rewind](../run/rewind.md) |
| You pressed ✗ and red text appears below the row | The rejection was refused, or the rewind that goes with it could not be finished | Read the red text. Look up texts from the rewind in the rewind rows of [When a run does not start or stops](run.md) |

## When you cannot answer a question

| Symptom | Cause | How to fix it |
|---|---|---|
| A card is stopped at **Awaiting a person** | A question left by the AI has no answer | Open the question in the **Q&A** tab or in the **Q&A** tab of the notifications and press **Answer**. If the run was paused or stopped, press the run button again after you answer. [Answer the AI's questions](../run/qna.md) |
| **Answer** is off with **An AI run is in progress; answering is not possible.** | An AI is running in the same Flow | Answer after the run finishes |
| **Refused because an AI run is in progress. The questions were read again.** | An AI run started while you were sending | Send it again after the run finishes |
| **The AI answer request was refused: another AI run is in progress.** | Another AI is running | Press **Ask an AI** again after it finishes |

## When it stops at a review

| Symptom | Cause | How to fix it |
|---|---|---|
| A card is **Intervention needed** and the reason begins with **Review attempts are used up and the last revision has not been reviewed.** | It did not pass within the set number of reviews, and **When reviews run out** is **Stop without passing** or it is a test card with no card after it | Review again with **Next Step** or **Run All**. Set **When reviews run out** in the gear of **Review AI** in the **AI** tab. [AI review](../run/review.md) |
| A card is **Intervention needed** and the reason begins with **The review ended without passing and the card stopped.** | The review ended without passing | Read the comments in the **Review history** window. Press **Next Step** or **Run All** |
| Every field in the **AI** tab is off with **Running** | The card is running now | Change it after it finishes |
| **Result review** is off with **No review · no review AI** | **Review AI** is **Do not use** | Choose an AI in **Review AI** |

## When you cannot approve a Confirm card

| Symptom | Cause | How to fix it |
|---|---|---|
| **Approve** is off with **It can be checked when its turn comes** | An earlier card has not finished, so the Confirm card is not open | Run until the Confirm card is **Waiting for confirmation**. [Confirm cards and approval](../run/approve.md) |
| **It can be checked while the flow runs**, or **The run is stopped, so it was not checked** after you pressed it | The run is paused or stopping, or it has never been run | If it is paused, press **Resume**. If it is stopping, approve after it has stopped. If it has never been run, run it. [Run a Flow](../run/run.md) |
| **This check is not open, so it was not checked** | The card was closed or already decided while you were pressing | Look at the state of the card again |
| **Earlier approval in progress** or **Another check request is being processed. Try again after it finishes** | The Git work of an approval you pressed earlier is running | Wait until the card changes from **Publishing** to **Confirmed** |
| **An earlier approval failed and is still held · cancel it first to approve again**, with **Recovery required** in the card head | The Git work of an earlier approval failed and is still held | Press **Cancel earlier approval (Git tab)**. [When a merge, conflict or publish is blocked](merge.md) |
| **Conflict to resolve**, with **Waiting for conflict review** in the card head | The merge of the approval stopped at a conflict | Resolve the conflict in the **Git** tab of the right panel. [Resolve conflicts](../git/conflict.md) |
| A Confirm card became **Confirmed** although you did not press it | **Automatic approval** is on. A new Confirm card is placed with it on | To approve yourself, turn off **Automatic approval** in the **Settings** tab of the Confirm card before you run. [Confirm cards and approval](../run/approve.md) |
| **Check reflection settings in the Settings tab** | The Git settings of the Confirm card are not right | Correct **Git reflection** in the **Settings** tab of the Confirm card. [Merge after approval](../git/merge.md) |
| **No Git work slot is available for this check** | Checking the Git state before the approval failed | Press it again. If it continues, tell the server administrator |
| **The settings or check attempt changed. Review the latest values and try again** | The settings or the check attempt changed after you looked at the screen | Check the changed values and press **Approve** again |
| **You do not have permission to check it** | You have no permission to change this Flow | Someone who has the permission approves it |
| The fields in the **Settings** tab of a Confirm card are off with one of **Running**, **Check completed** or **Waiting for the check decision to apply** | **Running** appears when it is paused or stopping, **Check completed** when it is already decided, and **Waiting for the check decision to apply** while it waits for the decision you pressed to be applied | If it is paused, change it after **Resume**. If it is stopping, change it after it has stopped. It cannot be changed after the decision |
| There is no reject button | A Confirm card has no reject | If you do not want to approve, press **Cancel** |
| You want to cancel after approving | **Cancel** exists only before approval | Right-click the Confirm card and press **Rewind from here (Graph Time Machine)**. If the approval already merged or pushed, **Already merged or pushed** is below it and it cannot be pressed. In that case place a new card after it to fix things. [Rewind](../run/rewind.md) |

## When you are blocked at a test card

| Symptom | Cause | How to fix it |
|---|---|---|
| The button that opens the scenario is off with **The scenario is being written** | The AI is writing the scenario for the first time | Open it after the writing is finished. [Test cards](../run/test-card.md) |
| ✓ (**Approve**) in the **Scenario** row is off with **There are no cases, so it cannot be approved** | There are no cases | Create a case first |
| **Save** of a case is off with **Enter the title, procedure and expected result** | A required field is empty | Fill in **Title**, **Procedure** and **Expected result** |
| **Content changed** | The same case was edited elsewhere after you opened the window | Press **Load latest** and edit it again |
| **▶ Run** is off with **Save the changed command before running it** or **Save the changed time limit before running** | You have not saved your changes | Press **Save**, then run |
| **▶ Run** is off with **Git integration is off for this project, so code cannot run** | Git integration of the project is off | Check the Git integration of the project. [Connect a repository](../git/connect.md) |
| **Enter the command in the case editor.** **This command is not allowed.** **Check the case's command.** | The command of a code run case is missing or not allowed | Correct **Command** in **Edit** |
| **A server-run case cannot receive a manually entered result** | Whether a code run case was run is decided only by the server's run result | Run it with **▶ Run**. If it cannot be run, record **Broken** and a reason |
| **Pass** in **Result** cannot be pressed | The case is not recorded as **Run** or **Skipped** | In the **Work** tab, first record whether it was run, or run it |
| **The test is running. Edit the scenario or delete cases after it finishes.** | The test is running | Try again after the run finishes |
| A card stops at **Not approved · Broken (count)** | Broken cases remain and there is no card after it | Open the broken cases in the scenario window, fix the cause, run them again and judge them |
| **Could not run**, **Run failed** or **Waiting for cause check** in the Inspector head when a test card is selected | The test code run has stopped | Hover over that text to read the reason, fix it, then press the run button again |

## Related pages

- [View and edit card documents](../run/documents.md)
- [AI review](../run/review.md)
- [Confirm cards and approval](../run/approve.md)
- [Test cards](../run/test-card.md)
- [When a run does not start or stops](run.md)
