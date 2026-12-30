# Run a Flow

A run works on a whole Flow. You use the two run buttons in the toolbar at the top of the designer. There is no button that runs a single card on its own.

> [Figure run-run-1] Screen to capture: the designer toolbar in the stopped state, showing the two buttons **Next Step** and **Run All**

## Read the run buttons

There are always two run buttons, and their text changes in place with the run state.

| Run state | The two buttons |
|---|---|
| Idle | **Next Step** **Run All** |
| Running | **Pause** **Stop** |
| Paused | **Resume** **Stop** |
| Stopping | **Pause** **Stopping**. Neither can be pressed. It changes to **Retry stop** only when the stop request failed |

The **Run** menu also has **Run Next Step**, **Run All**, **Stop Run** and **Validate Flow**. **Rerun** is there too, but it cannot be used yet and is always dimmed. **Pause** and **Resume** are only in the toolbar.

## Start a run

1. Open the tab of the Flow to run. Its cards must be joined by lines.
2. To run to the end, press **Run All**. To check one step at a time, press **Next Step**.
3. The buttons change to **Pause** and **Stop**, and state icons appear in the card heads. A **Running** mark appears in front of the name on the Flow tab.

| Button | What it does |
|---|---|
| **Run All** | Keeps opening the next card until there are no more cards to open |
| **Next Step** | Opens only the cards that can be opened now. When they finish, the run stops and waits for the next command |

- The layout you drew on the canvas is confirmed when you press a run button. There is no separate button to confirm it.
- When there is something for a person to do (write directly, answer a question, approve a Confirm card) and no other card is running, the run stops and the buttons go back to **Next Step** and **Run All**. A notification then shows why it stopped, such as **Waiting for confirmation**. If the card that stopped it is known, its title is added, like **Waiting for confirmation — (card title)**. During **Run All**, cards on other branches not connected to that card keep opening.
- If **Automatic approval** is on for a Confirm card, the run does not stop there. It is on for new Confirm cards. See [Confirm cards and approval](approve.md).
- During a run you cannot add, change or delete cards and lines. You can view, pan, zoom and move cards. Deleting discarded cards, Hold and discard on cards, and settings of cards that are not running also work during a run. For details see "What is locked during a run" in [Read the state of cards and Flows](status.md).

## The **AI setup** window on your first run

If your account has not chosen its AI roles yet, pressing a run button opens the **AI setup** window first.

1. Choose the **Instruction AI**, **Execution AI** and **Review AI**.
2. Press **Save**. The window closes and the waiting run continues.

If you press **Cancel**, nothing runs. To choose the AI for each role, see [Choose the instruction, execution and review AIs](../ai/roles.md).

## Pause, resume and stop

| Button | What it does |
|---|---|
| **Pause** | Opens no new cards. AI work on cards already open continues. The editing lock is not released |
| **Resume** | Continues the paused run with its original command (next step or run all) |
| **Stop** | Stops right away without a confirmation window. It ends the AI work in progress, and unfinished cards go back to **Ready**. Done cards stay as they are. A card that is merging its result stops only after the merge finishes. When everything has stopped, the editing lock is released |

To go on after stopping, press **Next Step** or **Run All**. Cards that went back to **Ready** open again as a new attempt.

## When a run ends

When a run command completes or fails, the **Run result · (Flow name)** window appears once.

- The state is **Completed** or **Failed**.
- It shows **Scope**, **Done / failed**, **Next state**, **Origin flow** and **Steps processed**. If it failed, **Failure** is shown too.
- Press **Details** to open the **Run result details** window. Close it with **Close**.

If the run stopped to wait for a person, this window does not appear; only a notification does.

> [Figure run-run-2] Screen to capture: the **Run result** window after Run All has finished (state **Completed**)

If you run a run that is already completed, **The run is already completed, so the command did nothing. Confirm a new definition to run it again.** appears. Place more cards, or rewind as described below and then run.

## Check the layout before running

Press **Run** › **Validate Flow** in the menu. It can be pressed only while the run is idle. It only checks the layout you drew and does not start a run. Cards with a problem are marked.

## Redo a done card

1. Right-click the card to redo.
2. Press **Rewind from here (Graph Time Machine)**, then press **Rewind** in the window.
3. Press **Next Step** or **Run All**.

Rewind takes back the card's state and the changes the card merged into the group branch. A card of a Flow already merged or pushed cannot be rewound, and the menu shows **Already merged or pushed**. For what is taken back and when, see [Rewind](rewind.md).

## When the run buttons cannot be pressed

| Condition | What cannot be pressed |
|---|---|
| No Flow is open | Everything |
| The Flow is archived | All run commands |
| You have no permission to run in this project | Everything except **Stop**. Hover over a button to see the reason |
| The run state has not been read yet, or a run command is being processed | Everything |
| An AI is answering a question left by a card's AI | If the run was idle, **Pause** and **Stop** appear in place of **Next Step** and **Run All**. While paused, **Resume** cannot be pressed. Nothing is locked when an AI answers a question a person registered |
| You are viewing the inside of a subflow and there is no card to open now | **Next Step** and **Run All** |

## On a phone

The phone screen has no run buttons. Run, pause and stop on a PC.

## Related pages

- [Read the state of cards and Flows](status.md)
- [Rewind](rewind.md)
- [Confirm cards and approval](approve.md)
- [Delete, discard and Hold](../cards/delete-discard.md)
- [When a run does not start or stops](../trouble/run.md)
