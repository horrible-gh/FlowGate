# Answer the AI's questions

When a card's AI leaves a question while working, the card waits until it is answered. Find the question and answer it.

## Find out whether there is a question

- When a card's AI leaves a question, a Q mark appears on the canvas card. It may not appear for questions registered by a person.
- The card state becomes **AI answering** or **Awaiting a person**. The state text appears when you hover over the icon in the card head.

A question left by a card's AI is answered by another AI first. The card's review AI comes first, and an AI that is the same as the one that asked does not answer. During this time the card is **AI answering**.

In the cases below it becomes a person's turn and the state changes to **Awaiting a person**. A person must answer.

- There is no AI that can answer other than the one that asked
- The answering AI passed it on as something a person must decide
- **Stop** was pressed while the AI was answering

## Open a question from the card

1. Select the card.
2. Press the **Q&A** tab of the Inspector. Each question is marked **Unanswered** or **Done**.
3. Press the document icon (**Open**) at the right of the row. The **Q&A** window opens.

You cannot answer in the list. You must open the window.

> [Figure run-qna-1] Screen to capture: the **Q&A** tab of the Inspector with one **Unanswered** question row

## Open a question from the notifications

1. Open the notifications at the top.
2. Press the **Q&A** tab.
3. Press an icon in the row.

| Icon | What it does |
|---|---|
| **View all** | Opens the **Q&A** window |
| **Answer now** | Opens the window and goes to the answer field |
| **Robot** | Unfolds the field for handing the answer to an AI |
| **Open Flow** | Opens the Flow that has the question |

If no question is waiting, **No questions awaiting answers.** appears.

## Answer

1. In the **Q&A** window, if there are **Options**, choose one. Press it again to clear the choice.
2. If needed, write in the answer field. You can choose only an option or write only text.
3. Press **Answer**.

The question becomes **Done**. This window does not close with `Esc`. Close it with the window's close button.

The window shows the names of the project and Flow that have the question. Press **Open Flow** next to them to open that Flow. If it cannot be opened, one of the texts below appears.

| Text | What to do |
|---|---|
| **This Flow was deleted and cannot be opened.** | It cannot be opened |
| **You do not have permission to open this Flow.** | Ask a project administrator for permission |
| **Could not open the Flow. Try again.** | Press it again |

> [Figure run-qna-2] Screen to capture: the **Q&A** window, showing two **Options**, the answer field, the **Answer** button, and **Answering AI** and **Ask an AI** at the bottom left

## Have an AI answer for you

1. Choose the **Answering AI** at the bottom of the **Q&A** window.
2. Press **Ask an AI**.

**Waiting for the AI answer** appears. If no AI can be used, **No AI available** appears.

## Leave a question yourself

Write in the **Ask a question** field at the top of the **Q&A** tab and press the button next to it (**Ask**). Registering it does not make an AI answer. Open the window and press **Ask an AI**.

## After answering

When all questions are answered, the waiting card goes on. Even if the run had stopped to wait for a person's answer and the buttons had gone back to **Next Step** and **Run All**, it runs again by itself. If the run was paused or stopped, it does not go on by itself. Press a run button in the toolbar again.

If the card becomes **Intervention needed** and the reason begins with **A Q&A answer requires a new attempt, but none was opened, so the card was not called again.**, press **Next Step** or **Run All**.

## When you cannot answer

If **Answer** is off, hover over it to see the reason.

| Reason | How to fix it |
|---|---|
| **An AI run is in progress; answering is not possible.** | Answer after the AI run ends |
| **Read only. Check the archive status or restore the Flow before making changes.** | The Flow is archived. Restore it, then answer |
| **The group was disposed; answering is not possible.** | You cannot answer in a disposed group |
| **The body cannot be read; answering is not possible.** | Restore the document body first. See [View and edit card documents](documents.md) |

## On a phone

1. Press **Notifications** in **More**.
2. Press the **Q&A** tab.
3. Press **Answer** in the row.

When the **Q&A** window opens, answer in the same way as on a PC. **Open Flow** is not on the phone. Answered questions are shown as **Answered**. If the window does not open, **Could not open the question. Refresh and try again.** appears.

## Related pages

- [Read the state of cards and Flows](status.md)
- [Run a Flow](run.md)
- [View and edit card documents](documents.md)
- [When documents, reviews or approvals are blocked](../trouble/review-approve.md)
