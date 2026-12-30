# When a run does not start or stops

Look up the text shown on the screen. When a run command fails, one line of notice appears. The first part is **Could not process the (action) request.** or **Could not confirm the outcome of the (action) request.**, and the reason follows. In the tables below, look up the reason part.

## When a run button cannot be pressed

| Symptom | Cause | How to fix it |
|---|---|---|
| The run buttons are dimmed and hovering shows a sentence about permission | You have no permission to run in this project | Get the permission from a project administrator. You can still press **Stop** |
| Only **Pause** and **Stop** are shown but the cards are not moving | An AI is answering a question of a card | Wait until the answer is finished. To answer yourself, press **Stop** and follow [Answer the AI's questions](../run/qna.md) |
| **Resume** cannot be pressed | An AI is answering a question while the run is paused | You can press it when the answer is finished |
| The button stays at **Stopping** for a long time | It is waiting for AI work or a merge to finish | Wait. If the button changes to **Retry stop**, press it again |
| The run buttons cannot be pressed in an archived Flow | An archived Flow can only be read | It cannot be run |
| **Next Step** and **Run All** cannot be pressed inside a subflow | The subflow is not connected from the Requirement card, an earlier main card has not finished, or there is no card to open inside | Go out to the main canvas, connect the arrows and finish the earlier cards first. Or run from the main canvas |

## When you pressed run but it does not start

| Symptom (the reason in the notice) | Cause | How to fix it |
|---|---|---|
| The **AI setup** window opens | You have not set the AI roles for this account yet | Choose **Instruction AI**, **Execution AI** and **Review AI** and press **Save**. [Choose the instruction, execution and review AIs](../ai/roles.md) |
| **Cards are running, so the AI setup was not saved: (cards)** in the **AI setup** window | A card is running | Save after that card finishes |
| **The AI role settings could not be checked. Try again shortly.** | Checking the AI setup before the run failed | Press it again after a moment |
| **The cards are not connected correctly, so it cannot run.** | The cards and arrows you drew did not pass validation | Fix the arrows between the cards. While the run is idle you can check in advance with **Run** › **Validate Flow** in the menu |
| **Arrows from several lines can only go into a join card. Add a join card.** | Several lines go into one card without a Join card | Add a Join card. [Parallel lines and joins](../cards/parallel-join.md) |
| **A new card cannot follow a card whose next card has already started, so the definition cannot be confirmed.** | You put a new card in a place where the next card has already run | Attach it after one of the cards listed under **Cards you can attach to** in the notice, or [rewind](../run/rewind.md) first and then attach it |
| **An arrow cannot be drawn to or from a discarded card. Remove the new arrow or undo the discard.** | You connected an arrow to a discarded card | Delete the arrow or undo the discard. [Delete, discard and Hold](../cards/delete-discard.md) |
| **The current run state prevents adoption of the new definition. …** | You changed the cards or arrows while there is still a card in progress or in review, a refused Confirm card or unfinished Confirm card work | [Rewind](../run/rewind.md) from a done card that comes before the **Target cards** in the notice, then run again |
| **There is no card to run.** **There is nothing confirmed to run.** **The requirement document was not found, so it cannot run.** | There is nothing complete to run | Check the cards and arrows, then run again |
| **It is already running.** | Another tab or another person started it first | See whether the screen changes to running |
| **Another tab is handling a run request for this flow. Check that tab, then try again.** | Another tab of the same browser is requesting a run | Look at the result in that tab, then press it again |
| **You do not have permission to run it.** | You have no permission to run in this project | Get the permission from a project administrator |
| **A disposed flow cannot run.** | The Flow is disposed | It cannot be run |
| **A Graph Time Machine operation is unfinished.** | A rewind has not finished. A conflict window may be open | Resolve or give up the conflict, then run again. [Resolve conflicts](../git/conflict.md) |
| **The run is already completed, so the command did nothing. Confirm a new definition to run it again.** | The run has already finished and the cards and arrows are the same | Place more cards, or [rewind](../run/rewind.md) from the card you want to redo, then run |

## When there was no answer from the server

| Symptom (the reason in the notice) | Cause | How to fix it |
|---|---|---|
| **Could not confirm the outcome of the (action) request.** followed by **Current run status: (status) (acceptance of this request is unconfirmed)** | The request was sent but no answer arrived | See the real state on the canvas and press it again if needed |
| **The server did not answer for 10 minutes.** | No answer came from the server | Check the connection, then press it again. [Right after installation, and when you cannot sign in](install-login.md) |
| **Too many earlier run requests are still unconfirmed, so no new run request was sent. Try again once they are confirmed or voided.** | The results of earlier run requests are not known yet | Press it again after the connection is back |
| **The server could not handle the run request. Try again shortly.** | It is an error on the server | Press it again after a moment |
| **This screen could not prepare the run request. Reload, then try again.** | The preparation on the screen failed | Reload, then press it again |

## When it ran but a card has stopped

Hover over the icon at the top of the card to read the state and the reason. The meaning of the states is in [Read the state of cards and Flows](../run/status.md).

| Symptom | Cause | How to fix it |
|---|---|---|
| The card is **Intervention needed**, reason **Review attempts are used up and the last revision has not been reviewed. …** | The number of reviews is used up | Press **Next Step** or **Run All** to review again. [AI review](../run/review.md) |
| The card is **Intervention needed**, reason **The review ended without passing and the card stopped. …** or **The reviews the server started on its own reached their limit and the card stopped. …** | The review ended without passing | Press **Next Step** or **Run All** |
| The card is **Intervention needed**, reason **A Q&A answer requires a new attempt, but none was opened, so the card was not called again. …** | The answer to a question needs a new attempt | Press **Next Step** or **Run All**. For a card in review, press **Stop** first and then run |
| The card is **Awaiting a person** or has a **Q** mark | A person has to answer a question left by the AI | [Answer the AI's questions](../run/qna.md) |
| The card is **Incomplete**, reason **The call ended because the model is at capacity.** **The call ended on an AI provider error.** **The call ended after its time limit.** **The call ended because no AI provider could run.** | The AI call of the card failed | Check the state of the AI connection and run again. [When an AI is not connected or cannot be used](ai.md) |
| The card is **AI unavailable** | The card's AI cannot be started | [When an AI is not connected or cannot be used](ai.md) |
| The card is **AI setup required** | No AI is set for the card | [Choose the instruction, execution and review AIs](../ai/roles.md) |
| **Merge failed** on the card, and hovering shows **Not merged: a file of the result has a syntax error. To redo the work, stop and run again (a new attempt opens).** | The result did not pass the syntax check before the merge | Press **Stop**, then **Next Step** or **Run All** |
| **Merge conflict** on the card | A conflict occurred while merging the card's result | [Resolve conflicts](../git/conflict.md) |
| A Confirm card is **Waiting for confirmation** | It waits for a person's approval | [Confirm cards and approval](../run/approve.md) |

## When you cannot edit during a run

| Symptom | Cause | How to fix it |
|---|---|---|
| You cannot place, delete or change cards or arrows | Canvas editing is locked while the Flow is running, paused or stopping. Deleting discarded cards, Hold, discard and the settings of cards that are not running are not locked | Wait for the run to finish or press **Stop**. Pausing does not unlock it. [Read the state of cards](../run/status.md) |
| Selecting an arrow shows **A connection already passed cannot be removed** | The arrow goes into a card that has already progressed | It cannot be deleted. [Rewind](../run/rewind.md) from that card, then edit |
| **Could not change the Hold** followed by **Hold cannot be set on a done card.** | The card is done | Rewind from that card, then set Hold |
| **Could not change the Hold** followed by **A running, paused or stopping flow cannot be edited.** | The run is being stopped | Try again after it has stopped |
| **A done card cannot be discarded. Use "Rewind from here".** | The card is done | [Rewind](../run/rewind.md) |
| **The run is stopping; try again in a moment.** | The run is being stopped | Try again after it has stopped |
| **A rewind is in progress; try again later.** | A rewind has not finished | Finish the rewind, then try again |
| During a run you cannot put cards into or take them out of a subflow, or remove a subflow. No reason is shown | It is the same edit lock | Wait for the run to finish or press **Stop** |

## When a rewind does not work

| Symptom | Cause | How to fix it |
|---|---|---|
| **Rewind from here (Graph Time Machine) — only while the run is idle** | The Flow is running, paused or stopping | Press **Stop** and open it again after everything has stopped |
| The item is off with **Already merged or pushed** below it, or **A join to undo is merged or pushed already, so it cannot be rewound.** in the **Rewind failed** window | What you want to rewind was already merged or pushed | It cannot be rewound. Place a new card after it to fix things |
| **AI executions are requested or running.** **Result integrations are pending or in progress.** **Gate jobs are unfinished.** in the **Rewind failed** window | There is a running AI, an unfinished merge or unfinished Confirm card work | Try again after that work finishes. If it is refused, nothing changes |
| **A Graph attempt merge conflict session is open.** in the **Rewind failed** window | There is an unresolved merge conflict | [Resolve the conflict](../git/conflict.md), then try again |
| **A previous Graph Time Machine operation must finish or be recovered.** in the **Rewind failed** window | An earlier rewind has not finished | Resolve or give up the conflict of the earlier rewind, then try again |
| **Commit attribution is missing for a target.** in the **Rewind failed** window | There is no record of which commits the card made, so it is not known what to rewind | You cannot rewind from that card. Nothing has changed. Place a new card after it to fix things |
| **The worktree has staged changes, so nothing was reverted. Unstage them and try again.** in the **Rewind failed** window | The work folder has staged changes | Unstage them and try again |
| **A worktree of a branch to rewind has uncommitted changes.** in the **Rewind failed** window | You want to rewind a join or a pull, but there are uncommitted changes | Commit or revert them, then try again |
| **A chat AI is working in this Flow.** **A gate decision is still being carried out.** **Self-checks, tests or commands are waiting or running.** **Git jobs of this Flow are unfinished.** **Another card is open in a workspace that starts from the commits to rewind.** in the **Rewind failed** window | Something in the same Flow has not finished | Try again after it finishes |
| **A document approval is in progress or needs recovery.** in the **Rewind failed** window | A document approval has not finished or has failed | Try again after the approval finishes. If it continues, tell an administrator |
| **The worktree was released by a gate's cleanup, so nothing can be rewound.** **The commits to undo could not be verified on their branch, so nothing was changed.** **The last commit of a deleted line branch could not be found, so nothing was changed.** in the **Rewind failed** window | The work folder or commit needed for the rewind is not there | Nothing has changed. Place a new card after it to fix things |
| **Preparing a worktree that starts from the commits to rewind has failed.** **The work base of this Flow is not settled.** in the **Rewind failed** window | The work folder or the work base is not ready | Nothing has changed. If it continues, tell an administrator |
| **Graph Time Machine reverted Git but could not update the run state. It is recovered at the server restart; until then the flow cannot run.** | Git was rewound but recording the state failed | Ask an administrator to restart the server |
| **Another request is being answered. Try again in a moment.** | Another action of the same Flow is being handled | Try again after a moment |

## When you are blocked in a subflow

For subflows, almost no reason is shown when something is refused. See the conditions below.

| Symptom | Cause | How to fix it |
|---|---|---|
| **Subflow** in the palette cannot be pressed | You are looking at the canvas inside a subflow. A subflow cannot be put inside a subflow | Press the Flow name in the tab at the top to go out to the main canvas, then place it |
| A card dropped on a subflow goes back to its place | The card cannot be moved or has already started. Or the subflow or a card after it has already progressed | Move only cards that have not started. The conditions are in [Subflows](../cards/subflow.md) |
| **Move out to main** is dimmed | Same as above. The **Start** and **End** cards cannot be taken out | Same as above |
| **Remove** of a subflow card is dimmed | A card inside or the card right after it has already progressed | It cannot be removed after it has progressed |
| **Rename** in the **Rename subflow** window is dimmed | The name is empty or over 30 characters | Write 1 to 30 characters |
| Right-clicking a subflow row in the explorer shows no menu | The subflow menu does not appear in the explorer | Right-click the subflow card on the main canvas |
| While you look inside, the view changes to the main canvas | That subflow was removed somewhere else | Check the state on the main canvas |

## Related pages

- [Run a Flow](../run/run.md)
- [Read the state of cards and Flows](../run/status.md)
- [Rewind](../run/rewind.md)
- [Subflows](../cards/subflow.md)
- [When an AI is not connected or cannot be used](ai.md)
