# Read the state of cards and Flows

A card's state is shown as an icon in the card head on the canvas. The text appears when you hover over the icon. If there is a reason, it follows the state in parentheses. The Inspector head has a state icon too. For a finished test card, the canvas may show **Done** while the Inspector head shows **Pending**. In that case the state on the canvas card is the correct one.

> [Figure run-status-1] Screen to capture: a running canvas, with the pointer over the state icon in a card head so that the state text shows

## Card states

A card in the **Ready** state has no icon.

### In progress

| Text | Meaning |
|---|---|
| **Ready** | Not opened yet |
| **◌ Writing instruction** | The AI is writing the instruction |
| **◌ Writing result** | The AI is writing the result |
| **◌ Running** | The AI is running, or a review is running |
| **AI answering** | An AI is answering the card's question |
| **Done** | Finished |

### Waiting for a person

| Text | Meaning | What to do |
|---|---|---|
| **Awaiting a person** | A person must answer the card's question | [Answer the AI's questions](qna.md) |
| **Waiting for an answer** | A document of the card has an unanswered question | [Answer the AI's questions](qna.md) |
| **Waiting for instruction writing** **Waiting for result writing** **Waiting for manual writing** | A person must write this card directly | [View and edit card documents](documents.md) |
| **Waiting for its writer** | The card is open but no AI is running | [View and edit card documents](documents.md) |
| **Waiting for confirmation** | A Confirm card is waiting for approval | [Confirm cards and approval](approve.md) |
| **Intervention needed** | The review was not passed or the card could not finish by itself, so a person must look. Hover over the icon to see the reason | [AI review](review.md) |

### Something is wrong

| Text | Meaning | What to do |
|---|---|---|
| **AI setup required** | No AI is chosen for the card | [Choose the instruction, execution and review AIs](../ai/roles.md) |
| **AI unavailable** | The card's AI cannot be started. Hover over the icon to see the cause or an error code in parentheses. For the detailed cause, see **Details** in the **Run result** window | [When an AI is not connected or cannot be used](../trouble/ai.md) |
| **Incomplete** | The AI call failed. The reason is in parentheses | Fix the cause, then press **Next Step** or **Run All** to try again. [When a run does not start or stops](../trouble/run.md) |
| **No result** | The AI ended without a result document | Press **Next Step** or **Run All** in the toolbar to try again |
| **System error** | A system error kept the card from finishing | If it stays, tell an administrator |
| **Rejected** | It was rejected | [View and edit card documents](documents.md) |

A Confirm card shows **Waiting for confirmation**, **Publishing**, **Waiting for conflict review**, **Recovery required**, **Confirmed** or **Canceled**. **Recovery required** is also shown when automatic approval of the Confirm card failed. The meanings are in [Confirm cards and approval](approve.md). **Not approved · Broken (count)** and **Approved without review · Broken (count)** on a test card are explained in [Test cards](test-card.md).

## Other marks in the card head

| Mark | Meaning |
|---|---|
| **Q** | A question left by the card's AI is not answered yet |
| **Merge waiting** **Merging** **Merge conflict** **Merge failed** | The state of merging the card's result into the group branch. For a conflict, open the conflict handling with the button on the card |
| **Not carried (files)** | This attempt did not take over uncommitted changes of an earlier attempt. The changes are not deleted; they remain |
| Hold icon | **Hold — a run does not open this card** |
| **⊘ Discarded** | **Discarded card — a run does not open it, and the cards below it and the Flow do not wait for it** |

A card on Hold or discarded shows the mark above instead of a state icon. For how to do this, see [Delete, discard and Hold](../cards/delete-discard.md).

## Flow states

| Place | Mark | Text when you hover |
|---|---|---|
| In front of the name on a Flow tab, and in the Flow's row in the Project Explorer | Run mark | **Running** **Paused** **Stopping** |
| The tab of a Flow whose run ended while you were viewing another tab | Ended mark | **Run completed**, the reason it stopped, or **Run ended**. It disappears when you open the tab |
| The list button when there are too many tabs and some are hidden | Mark | **Show all open flows — a hidden tab has something to check** |

> [Figure run-status-2] Screen to capture: the tab row with a run mark in front of a Flow tab's name

## Why a run stopped

When a run stops, the tab mark and the notification show one of the texts below.

| Text | Meaning | What to do |
|---|---|---|
| **Completed** | It ran to the end | Nothing |
| **Next step done** | The cards opened with **Next Step** finished | To go on, press **Next Step** or **Run All** |
| **No card to run** | There is no card that can be opened | Check the cards and lines |
| **Stopped** | It was stopped with **Stop** | To run again, press a run button |
| **Waiting for confirmation** | A Confirm card is waiting for approval | [Confirm cards and approval](approve.md) |
| **Intervention needed** | A card needs a person: a card that did not pass review, a card a person writes directly, or a card with an unanswered question | Look at the card's state and see whichever fits of [AI review](review.md), [View and edit card documents](documents.md) and [Answer the AI's questions](qna.md) |
| **Waiting on Hold** | Only cards on Hold and the cards after them remain | [Delete, discard and Hold](../cards/delete-discard.md) |
| **Stopped by a rejection** | There is a card in the rejected state | [View and edit card documents](documents.md) |
| **Merge conflict** | A card result could not be merged because of a conflict or failure | [Resolve conflicts](../git/conflict.md) |
| **Stopped by an error** | It stopped because of an error | [When a run does not start or stops](../trouble/run.md) |

## What is locked during a run

| What is locked | When |
|---|---|
| Adding, deleting and changing cards and lines | While running, paused or stopping. It is also locked while Git work runs after a Confirm card is approved. You can view, pan, zoom and move cards |
| **Undo** and **Redo** in the toolbar, **Validate Flow** in the menu | The same times as above |
| Cards that have already progressed and the lines into them | They cannot be deleted or changed even when the run is idle. If you select such a line, **A connection already passed cannot be removed** appears |
| Card settings (**AI** tab, **Settings** tab) | It does not depend on whether the Flow is running. They are locked **only while that card is running now**. Settings of waiting cards, finished cards and cards stopped by an error can be changed during a run. While a rewind is not finished, the settings of all cards are locked |
| The **Settings** tab of a Confirm card | Locked separately. It can be changed only when the Confirm card is **Ready** or **Waiting for confirmation** and the run is running or idle. It is locked while paused or stopping, after approval, while the approval's Git work is pending, and while there is an unresolved merge conflict |

Pausing does not release the lock on the layout. To change cards and lines, wait for the run to end or press **Stop**.

Some things work even during a run.

- **Delete** on a discarded card: works while running and paused. It does not work while stopping or while a Confirm card's Git work is running.
- **Set Hold**, **Release Hold** and **Discard…** on a card: work while running and paused. They do not work while stopping. **Set Hold** and **Discard…** cannot be pressed on a done card.

For how to do this, see [Delete, discard and Hold](../cards/delete-discard.md).

## Related pages

- [Run a Flow](run.md)
- [Answer the AI's questions](qna.md)
- [Confirm cards and approval](approve.md)
- [When a run does not start or stops](../trouble/run.md)
