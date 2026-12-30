# AI review

When a card's AI hands in a result, the review AI reviews the result document. If there are findings, the AI rewrites it and it is reviewed again. The review AI and the number of reviews are set for each card.

## Set the review AI and the number of reviews

1. Select the card.
2. Press the **AI** tab of the Inspector.
3. Choose an AI in **Review AI**.
4. Choose the number in **Result review**. You can choose **None** or **1 time(s)** and up.

Your choice is saved right away. There is no save button.

- If **Review AI** is **Do not use**, **Result review** is off. To have reviews, choose a **Review AI** first.
- If **Result review** is **None**, the result is not reviewed even if you chose a **Review AI**.
- While the card is running, all fields are locked and **Running** appears.

> [Figure run-review-1] Screen to capture: the **AI** tab of the Inspector with a Task card selected, showing the **Review AI** and **Result review** rows and the gear at the right of the row

For which AIs you can choose, see [Choose the instruction, execution and review AIs](../ai/roles.md).

## Set the review basis and what happens when reviews run out

Press the gear at the right of the **Review AI** row (**Review AI advanced settings**).

| Item | Values you can choose |
|---|---|
| **Review basis** | **Document type default**, **Last rejection only** |
| **When reviews run out** | **Approve and continue**, **Stop without passing** |

The two values of **When reviews run out** differ as follows.

| Value | Description on the screen |
|---|---|
| **Approve and continue** | **Approve the last rework and continue; the review is kept.** |
| **Stop without passing** | **Mark as not passed and stop this card. Following cards wait.** |

If any value differs from the default, the gear is marked and **Some values differ from the defaults** appears.

## Review the instruction too

Press the gear at the right of the **Instruction AI** row and choose the **Instruction review AI** and **Instruction reviews**.

## The order of a review

1. The card's AI hands in a result document.
2. The review AI reviews the document.
3. If the verdict is **Pass**, the document is approved and the run goes on to the next card.
4. If there are findings, the document is rejected and the AI rewrites it. Then it is reviewed again.
5. Step 4 repeats up to the number you set.

## When the reviews run out

- **Approve and continue**: the last rewritten document is approved without review and the run goes on to the next card. That card's state icon turns a warning color with an exclamation mark, and hovering over it shows **Approved after reviews ran out**. The later Confirm card shows no separate mark, so look at the earlier cards before you approve. See [Confirm cards and approval](approve.md).
- **Stop without passing**: the card stops as **Intervention needed** and the next card waits too.

Unless you changed the defaults, it is **Approve and continue** for Task cards and **Stop without passing** for test cards. Even with **Approve and continue**, a test card stops and does not go on if there is no card after it that is not discarded.

## Move a card stopped as **Intervention needed**

Hover over the icon in the card head and read the reason. If it is one of the texts below, press **Next Step** or **Run All** in the toolbar.

- **Review attempts are used up and the last revision has not been reviewed. Re-review it with `Next step` or `Run all`; approval alone does not complete it.**
- **The review ended without passing and the card stopped. `Next step` or `Run all` moves it on again.**
- **The reviews the server started on its own reached their limit and the card stopped. `Next step` or `Run all` moves it on again.**

## Read the review results

Press the clock-shaped button in a row of the **Documents** tab. In the **Review history** window, see the verdict and findings of each round. See [View and edit card documents](documents.md).

## The **Verification** row is not a review

The **Verification** row in the **Documents** tab of a Task card is not an AI review. It is the state of the self-checks the execution AI runs.

| State | Button |
|---|---|
| **Timed out** | **Force stop** |
| **Waiting** | **Cancel** |
| **Stop failed** | **Stop again**, **Mark as ended** |

**Mark as ended** cannot be undone. It takes effect only after you press **Confirm** in the confirmation window.

Set the number and time of self-checks with **Self-checks** and **One self-check**: press the gear in the **Execution AI** row of the **AI** tab.

## On a phone

The phone screen has no **AI** tab for cards. Set reviews on a PC.

## Related pages

- [View and edit card documents](documents.md)
- [Confirm cards and approval](approve.md)
- [Choose the instruction, execution and review AIs](../ai/roles.md)
- [Read the state of cards and Flows](status.md)
- [When documents, reviews or approvals are blocked](../trouble/review-approve.md)
