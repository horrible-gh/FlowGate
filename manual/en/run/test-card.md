# Test cards

A test card creates cases, runs them and judges pass or fail. You work with cases in the scenario window.

The **Documents** tab of a newly placed test card has only a **Scenario** row. If you turn on **Instruction** in the card's **Settings** tab, an **Instruction** row appears too.

## Open the scenario window

Press one of these.

- Select the test card and press the open button of the **Scenario** row in the **Documents** tab of the Inspector
- **Open scenario** in the menu of the Inspector head

The **Scenario** window opens. The columns of the case list are **Case ID**, **Title**, **Run**, **Result** and **Files**. If there are no cases, **No cases** appears.

> [Figure run-test-card-1] Screen to capture: the **Scenario** window with three case rows and **＋ Add case** at the top right

While an AI is writing the scenario for the first time, the open button is off and **The scenario is being written** appears.

## Create a case

1. Press **＋ Add case** in the scenario window.
2. Write the **Title**.
3. In **Edit**, press **Content**, **Procedure** and **Expected result** one by one and fill them in.
4. In **Verification**, choose **Run code** or **Direct check**. For **Run code**, also write the **Command**.
5. Press **Save**.

If **Title**, **Procedure** or **Expected result** is empty, **Save** is off and **Enter the title, procedure and expected result** appears.

## Edit and delete a case

1. Press a case row in the scenario window. The case window opens.
2. Edit it and press **Save**.
3. To delete it, press **Delete**, then press **Delete** at **Delete case (Case ID)?**.

If **Content changed** appears, the same case was edited elsewhere first. Press **Load latest** and edit it again.

## Collect the test cases of a Flow

Press **Tests** in the toolbar to open the **Test cases** window. It manages the test cases of this Flow in one place.

- Create a group with **＋ Group** and write a case with **＋ Add case**.
- On the left, press **All**, a group name or **No group** to filter.

To put cases into a card, do this.

1. Press **Tests** in that card's scenario window.
2. Check the cases to put in.
3. Press **Add to (card)**.

## Run a code case

1. Open the **Work** tab of the case window.
2. Press **▶ Run**.

The server runs the saved command. When it ends, **Run** and **Evidence** are read again.

If **▶ Run** is off, hover over it to see the reason.

| Reason | What to do |
|---|---|
| **Save the case before recording its result** | **Save** the case first |
| **Save the changed command before running it** | **Save**, then run |
| **Save the changed time limit before running** | **Save**, then run |
| **A run is in progress.** | Wait until it ends |
| **Git integration is off for this project, so code cannot run** | Check the project's Git connection. See [Connect a repository](../git/connect.md) |

Set the **Time limit** between 1 and 30 minutes.

## Record the result of a direct check

Choose it in **Run** in the **Work** tab of the case window.

| Value | When to use it |
|---|---|
| **Run** | You checked it by the procedure |
| **Broken** | The check itself could not be done. Write the **Broken reason** and press **Record** |
| **Skipped** | You decided not to check it. Write the **Skip reason** and press **Record** |

For a **Run code** case, only the server's run result decides whether it was run. A person can record only **Broken**. The other values show **A server-run case cannot receive a manually entered result**.

## Attach evidence

In **Evidence** in the **Work** tab, press **＋ Add** in the **Input**, **Log** or **Output** row, or drop a file there. Press **All (count)** to see the attached files together.

## Judge pass or fail

In **Result** in the **Review** tab of the case window, press **Pass** or **Fail**. It is recorded the moment you press it.

**Pass** can be pressed only for a case recorded as **Run** or **Skipped**.

## Leave a remark

1. Press **💬 Add a remark ▸** in the **Review** tab.
2. Write your text and press **Add**. `Ctrl+Enter` does the same.
3. For a remark that is resolved, press **✓ Resolve**. To bring it back, press **Reopen**.

## Approve the scenario

Press ✓ (**Approve**) at the far right of the **Scenario** row in the **Documents** tab. If there are no cases, ✓ is off and **There are no cases, so it cannot be approved** appears.

## When the card finishes

Whether the card passes is decided by the state of its cases.

| Card state | Meaning |
|---|---|
| **Done** | Every case has been judged and none is broken. If the server approved it on the case results alone because the review AI could not give a verdict, hovering over it shows **Done · every case was judged, approved by the server** |
| **Approved without review · Broken (count)** | It went on to the next card with broken cases left. Look at this card's broken cases before you approve the later Confirm card |
| **Not approved · Broken (count)** | Broken cases remain and there is no card after it, so it waits for a person |

If it is **Not approved · Broken (count)**, open the broken cases in the scenario window, fix the cause, run them again and judge them.

## On a phone

The phone screen has no scenarios, cases, evidence or judging. Do it on a PC.

## Related pages

- [Card kinds](../cards/kinds.md)
- [Confirm cards and approval](approve.md)
- [AI review](review.md)
- [Run a Flow](run.md)
- [When documents, reviews or approvals are blocked](../trouble/review-approve.md)
