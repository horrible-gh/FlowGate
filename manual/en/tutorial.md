# Tutorial: from start to merge

Follow one small example all the way from creating a project to merging. Use a browser on a PC. Phones do not have the designer.

This is the example.

| Item | Value |
|---|---|
| Project | **Practice project** |
| Flow | **Create greeting file** |
| What to make | Create a `hello.txt` file at the top of the project and put the single line **Hello** in it |
| Cards | Requirement → Task → Confirm |
| Repository address | `https://example.com/practice.git` |

## Before you start

- Sign in with a browser on a PC. [Sign-in and account](start/login.md)
- You need at least one AI connection. Without one, neither chat nor runs work. [Add an AI connection and check that it runs](ai/connections.md)
- Have a Git repository you can push to, with its username and access token. You connect it in step 2. [Connect a repository](git/connect.md)

## Step 1. Create a project

### What to press

1. Press **Projects** in the left menu. The **Open project** window appears.
2. Press **+ New project**. The **New project** window appears.
3. Type `Practice project` in **Name**.
4. **Identifier** is filled in automatically to match the name. Delete that text and type `practice`. Only lowercase letters, digits, `-` and `_` are allowed.
5. Press **Create**.
6. In the **Open project** list, press **Open** on the **Practice project** row. Creating a project does not open it.

### What you should see

- After 5: the **New project** window closes and the notice **Created project Practice project.** appears. The list has a **Practice project** row.
- After 6: the designer opens and **Practice project** shows in the **Project** panel on the left. No Flow is open yet, so the **Conversation**, **Palette** and **Git** tabs in the right panel cannot be pressed.

> [Figure tutorial-1] Screen to capture: the **New project** window with the name and identifier filled in, just before pressing **Create**

### If it does not work

- **+ New project** is missing or cannot be pressed. Text such as **Enter a name.** or **Enter an identifier.** appears. → [When you cannot create or edit projects, Flows or cards](trouble/canvas.md)
- You want to know more about the fields and buttons. → [Create projects, groups and Flows](start/project-flow.md)

## Step 2. Create a Flow

A Flow is created inside a group. Create the group first, then the Flow, then connect the repository. The Git tab, where you connect the repository, works only while a Flow is open. A Flow created before the repository was connected uses the branch you enter in **Base branch** when connecting as its base branch.

### What to press

1. In the top menu, press **File** › **New Group**.
2. In the **New Group** window, type `Practice group` in **Name**. Delete the text filled in automatically in **Identifier**, type `practice-group`, then press **Create**.
3. In the top menu, press **File** › **New Flow**.
4. In the **New Flow** window, check that **Group** is **Practice group**.
5. Delete the text in **Name** and type `Create greeting file`.
6. Press **Create**. The Flow opens as a tab.
7. In the right panel, press the **Git** tab. If you see **Git not connected**, press **Connect Git**.
8. Fill in the **Connect Git** window.
   - **Repository URL**: `https://example.com/practice.git`
   - **Username**, **Access token**: the values you prepared
   - **Base branch**: the name of the branch this Flow starts from and merges into
9. Press **Test connection**. When **Connection works** appears, press **Connect**.

### What you should see

- After 2: **Practice group** shows under **Practice project** in the left panel.
- After 6: a **Create greeting file** tab opens in the center, with one **Requirement** card on the canvas. The tabs in the right panel can now be pressed.
- After 9: the **Connect Git** window closes and **Git not connected** disappears from the Git tab. Because the Flow was created before the repository was connected, the branch name may be **—** and **No workspace (group cleaned up)** may appear. Go on to the next step as is.

> [Figure tutorial-2] Screen to capture: the whole designer with the example Flow open as a tab and one **Requirement** card on the canvas

### If it does not work

- **Select a Group.** appears in the **New Flow** window. There is no group. Do 1 and 2 first. → [Create projects, groups and Flows](start/project-flow.md)
- **Create** cannot be pressed, or **Failed to create.** appears. → [When you cannot create or edit projects, Flows or cards](trouble/canvas.md)
- **Connect Git** cannot be pressed. **Authentication failed. Check the username and access token.** or **Could not reach the remote repository. Check the repository URL.** appears. → [When Git connections or Git work are blocked](trouble/git.md)
- You want to know more about the fields in the connection window. → [Connect a repository](git/connect.md)

## Step 3. Write the requirement in chat

Tell the AI in the chat what to make, and have it write the body of the Requirement card.

### What to press

1. In the right panel, press the **Conversation** tab.
2. In the bottom row of the input area, press the AI picker button (◆▾) and choose the AI that will answer. In a wide panel the button also shows the AI's name; in a narrow one the name appears when you hover over it. The AI you choose is remembered for this Flow.
3. Press **⋯** (**More**) in the bottom row and press **Chat settings**. In a wide panel, ⚙ (**Settings**) shows directly in the bottom row. In the **Settings** window, if **On send** is not **Call AI**, change it to **Call AI** and close the window. With **Do nothing**, the AI does not answer what you send.
4. Among the mode buttons, press **Edit once**. The buttons are icons only; the name appears when you hover over one. In **Read** and **Execute**, the AI cannot edit documents.
5. Type the following in the **Type a message** field and press `Enter`.

   ```
   In the Requirement card, write a requirement to create a hello.txt file at the top of the project and put the single line "Hello" in it.
   ```

6. When the answer is finished, press the **Requirement** card on the canvas. In the **Documents** tab of the Inspector at the bottom, open the requirement document and read it.

### What you should see

- After 1: the first time, **No messages yet. Start the conversation below.** is shown.
- After 5: your message appears, followed by **AI is replying…**. The send button changes to **Stop the AI call**. After a moment the AI's answer appears.
- After 6: the requirement document has a body that includes `hello.txt` and **Hello**.

> [Figure tutorial-3] Screen to capture: the **Conversation** tab with **Edit once** selected, after sending the example message and receiving the AI's answer

### If it does not work

- You sent a message but got no answer. The AI button shows **No AI**. The mode buttons cannot be pressed. → [When chat does not answer or the mode does not change](trouble/chat.md)
- You got an answer but the requirement document is empty. Check the mode in 4 and send again. → [Read, Execute and Edit modes](chat/modes.md)
- You want to know more about choosing an AI and **On send**. → [Choose an AI and send](chat/send.md)

## Step 4. Place cards

Place a Task card and a Confirm card after the Requirement card and connect them. No dialog appears when you place a card.

### What to press

1. In the right panel, press the **Palette** tab.
2. Press **Task** in the **Work** group, then press an empty spot on the canvas to the right of the Requirement card.
3. Press **Confirm** in the **Control** group, then press an empty spot to the right of the Task card.
4. Drag from the edge of the Requirement card to the Task card to make an arrow.
5. In the same way, make an arrow from the Task card to the Confirm card.
6. Reload the page in the browser. The title of a card you just placed cannot be edited until you reload. If the Flow is closed, open it again from the left panel.
7. Press the Task card. Press the title in the Inspector's header row, type `Create hello.txt` and press `Enter`. A title can have up to 30 characters.
8. Press the Confirm card and open the **Settings** tab of the Inspector. Turn off **Automatic approval**. A new Confirm card has **Automatic approval** turned on. If you run with it on, approval, merge and the push to the remote all finish without stopping, and you cannot look at the result first.
9. In **Git reflection** on the same tab, set the following. The initial value of **Method** is **Commit only**.
   - **Method**: **Merge**
   - **Merge target**: the branch you entered in step 2
   - **Push to remote**: on

### What you should see

- The canvas has three cards joined by arrows in the order Requirement → Task → Confirm.
- When you press the Task card, the Inspector's **Documents** tab shows an **Instruction** row and a **Report** row.
- In the Confirm card's **Settings** tab, **Automatic approval** is off and **Method** is set to **Merge**.

> [Figure tutorial-4] Screen to capture: the canvas with the Requirement, Task and Confirm cards joined by arrows, and the Inspector with the Confirm card selected, showing **Automatic approval** turned off and **Git reflection** in the **Settings** tab

### If it does not work

- A card is not placed, or no arrow is made. → [When you cannot create or edit projects, Flows or cards](trouble/canvas.md)
- The title cannot be pressed, and hovering over it shows **Read only**. Reload the page as in 6.
- You want to know other ways to place cards and the rules for connecting them. → [Place and connect cards](cards/place-connect.md)
- You want to know what the three values of **Method** mean. → [Merge after approval](git/merge.md)

## Step 5. Run

### What to press

1. Press **Run All** in the toolbar.
2. If your account has never set its AI roles, the **AI setup** window appears. Choose **Instruction AI**, **Execution AI** and **Review AI**, then press **Save**. **Save** can be pressed only after all three are chosen. For a role you do not use, choose **Do not use**. After saving, the window closes and the run you started continues. Once an account has saved this, the window does not appear again, even when you run another Flow.
3. Wait until the Task card is finished.

### What you should see

- After 1: the two run buttons change to **Pause** and **Stop**. The Flow tab is marked **Running**.
- The Task card's state goes through **◌ Writing instruction** and **◌ Writing result** to **Done**. The state text appears when you hover over the state icon at the head of the card.
- The run stops at the Confirm card. The Confirm card's state becomes **Waiting for confirmation**, and the run buttons return to **Next Step** and **Run All**. It stops like this only if you turned off **Automatic approval** in step 4.

> [Figure tutorial-5] Screen to capture: the canvas with the Task card at **Done** and the Confirm card at **Waiting for confirmation**, and the run buttons in the toolbar

### If it does not work

- **Run All** cannot be pressed. You pressed it but nothing starts. A card stops at **Intervention needed**. → [When a run does not start or stops](trouble/run.md)
- The **AI setup** window has no AI to choose, or says the chosen AI cannot be used. → [When an AI is not connected or cannot be used](trouble/ai.md)
- The run did not stop and the Confirm card became **Confirmed**. **Automatic approval** was on. The merge and the push to the remote are also finished, so read the report as in 1 of step 6 and check the result in step 7.
- The AI left a question during the run. → [Answer the AI's questions](run/qna.md)
- You want to know the difference between **Next Step**, **Pause** and **Stop**. → [Run a Flow](run/run.md)

## Step 6. Check the result and approve

### What to press

1. Press the Task card. Open the document from the **Report** row in the Inspector's **Documents** tab and read it. Check that it says `hello.txt` was created.
2. Press the Confirm card. **Approve** and **Cancel** appear in the Inspector's header row. A Confirm card has no **Documents** tab, only a **Settings** tab.
3. Press **Approve** in the Inspector's header row. In this example, approving merges right away and pushes to the remote repository. After the push you cannot rewind the card, so make sure you have read the whole report in 1 before you press it.

### What you should see

- After 2: hovering over the state icon in the Inspector's header row shows **Waiting for confirmation**.
- After 3: the state changes to **Publishing**. The merge and the push to the remote run one after the other. If they finish quickly, you may see **Confirmed** without ever seeing **Publishing**. You check that it is finished in step 7.

> [Figure tutorial-6] Screen to capture: the Confirm card selected at **Waiting for confirmation**, with the state icon and the **Approve** and **Cancel** buttons in the Inspector's header row

### If it does not work

- **Approve** cannot be pressed. Hover over it to see why. Text such as **It could not be checked** appears. → [When documents, reviews or approvals are blocked](trouble/review-approve.md)
- You are not happy with the report. Read this before you approve. → [View and edit card documents](run/documents.md)
- To stop without approving, press **Cancel**. → [Confirm cards and approval](run/approve.md)

## Step 7. Merge

You set **Method** to **Merge** in step 4, so the merge and the push to the remote run automatically when you approve. Here you check that they are finished.

### What to press

1. Hover over the state icon at the head of the Confirm card. If it says **Publishing**, wait until it becomes **Confirmed**.
2. In the right panel, press the **Git** tab. Check that no card reports a conflict or a failure.
3. In the repository, check that `hello.txt` has arrived in the branch you entered in step 2.

### What you should see

- The Confirm card's state becomes **Confirmed**. **Approve** and **Cancel** disappear from the Inspector's header row.
- The Confirm card is the last card, so the run ends and the **Run result · Create greeting file** window appears. Read it and close it.
- The Git tab has no **Git operation failed** card and no conflict card.

> [Figure tutorial-7] Screen to capture: the Confirm card at **Confirmed** with the **Run result** window open

### If it does not work

- The Confirm card's state is **Waiting for conflict review**. Look at the conflict card in the **Git** tab of the right panel. → [Resolve conflicts](git/conflict.md)
- The Confirm card's state is **Recovery required** and the Git tab has a **Git operation failed** card. → [When a push is rejected](git/push-failed.md)
- The merge does not finish for some other reason. → [When a merge, conflict or publish is blocked](trouble/merge.md)
- You want to approve without merging and merge by hand later. → [Merge after approval](git/merge.md)

## Related pages

- [What FlowGate does](start/overview.md)
- [Screen layout](start/screen.md)
- [Card kinds](cards/kinds.md)
- [Run a Flow](run/run.md)
- [Merge after approval](git/merge.md)
