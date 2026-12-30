# Choose the instruction, execution and review AIs

A card uses a separate AI for each role. There are three roles: **Instruction AI**, **Execution AI** and **Review AI**. You choose them in two places: the **AI setup** window that opens on your first run, and the **AI** tab of a card.

## On your first run: the **AI setup** window

If your account has never saved an AI for each role, the **AI setup** window opens when you press **Next Step** or **Run All** in the designer. It opens once per account, not once per Flow. After you save once, it does not open again in other Flows either.

If there is no AI you can choose, the window does not open and the run starts as it is. Create an [AI connection](connections.md) first.

1. In each of the **Instruction AI**, **Execution AI** and **Review AI** rows, choose an AI from the list. For a role you will not use, choose **Do not use**.
2. Make sure no row is left at **Not configured**. If even one is left, **Save** cannot be pressed.
3. Press **Save**. The window closes and the run you pressed goes on.

> [Figure ai-roles-1] Screen to capture: the **AI setup** window at the top right of the designer, with one of the three rows at **Not configured**

Pressing **Save** saves two things.

- The three values of your account. They go into cards you create from now on.
- All cards that have an **AI** tab (Task cards and test cards) in the Flow you just ran. Values chosen on those cards before are also changed to these. Cards of other Flows do not change.

If that Flow has a running card, saving is refused and a text beginning with **Cards are running, so the AI setup was not saved** appears. In that case the values of your account are not saved either.

If you press **Cancel** or close the window, nothing is saved and the run does not start. The window opens again the next time you press a run button. After you have saved once, this window does not open again.

## Change the AI of one card

1. Select the card in the designer.
2. Press the **AI** tab of the Inspector.
3. Choose an AI from the list in the **Instruction AI**, **Execution AI** or **Review AI** row.

It is saved as soon as you choose. There is no save button. This value is used when the card runs.

> [Figure ai-roles-2] Screen to capture: the **AI** tab of the Inspector with a Task card selected, showing the three role rows and the **Result review** row

| Row | Description |
|---|---|
| **Instruction AI**, **Execution AI**, **Review AI** | The list shows **Do not use** and the AIs you can choose. If there is no value, it shows **Not configured**. |
| **Result review** | The number of reviews. Choose a value such as **None**, **1 time(s)** or **2 time(s)**. It is off if the review AI is **Do not use**. For details see [AI review](../run/review.md). |
| The gear at the right of a role row | Opens the advanced settings window of that role. Values are saved as soon as you choose. |

- If you choose **Do not use**, no AI does that role.
- On a card whose instruction is already written, the **Instruction AI** row shows **Do not use** and is off. The saved value is not deleted. The **Instruction AI** row is also off on a card set not to write an instruction.
- If the AI saved on the card is not in the list you can choose from now, **(AI gone)** is shown after its name. Someone else's personal AI is marked separately, as described below.
- If saving is refused, a red mark appears next to the row. Hover over it to see the reason.

### A card that has someone else's personal AI

**(owner name)'s personal AI** is shown next to the name. You can change it to another AI. Only the owner can set it back to that AI.

### When you cannot change it

In the cases below the row is off and the reason is shown on the screen. Only common ones are listed.

| Text on the screen | Situation |
|---|---|
| **Running** | The card is running. Change it after it finishes. |
| **Read only. Check the archive or restore the Flow to edit.** | The Flow is archived. |
| **Disposed group** | The card belongs to a disposed group. |
| **Saving the card** | You have just placed the card. Wait a moment. |

## The order in which values are decided

The value used in a run is the one value saved on the card. The values of groups and your account are copied once, when the card is created. If you change a group or account value later, cards already created do not change.

| Order | Value | When it goes into a card |
|---|---|---|
| 1 | The value chosen in the card's **AI** tab | When you choose it |
| 2 | The value saved in the **AI setup** window | When you save, into all cards of that Flow. If you choose again on a card later, that value stays. |
| 3 | The **AI by role** table of an AI role group | When a new card is created. If you have your own group it is used; if not, the shared group is used. |
| 4 | The values of your account (the three values saved in the **AI setup** window) | When a new card is created, for the roles that got no value from a group |

To keep managing the AIs that go into new cards, use the table of an AI role group. See [AI groups and new card defaults](groups.md).

## When a card's AI cannot be used

If the AI saved on a card was deleted or turned off, that card's AI does not start. The card state shows **AI unavailable**. A card with a role at **Not configured** shows **AI setup required**. Choose another AI in the card's **AI** tab and run again. Each cause is explained in [When an AI is not connected or cannot be used](../trouble/ai.md).

## Related pages

- [Add an AI connection and check that it runs](connections.md)
- [AI groups and new card defaults](groups.md)
- [Run a Flow](../run/run.md)
- [AI review](../run/review.md)
- [When an AI is not connected or cannot be used](../trouble/ai.md)
