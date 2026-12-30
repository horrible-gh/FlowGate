# AI groups and new card defaults

There are two places that decide which AIs and which values go into newly created cards. Set the AI for each role in AI groups, and values such as the number of reviews and times in **My card management**. Both apply only to cards created from now on. Change cards already created in [the card's **AI** tab](roles.md).

## AI groups

Open them in **AI Management** in the left menu › the **AI Groups** tab.

There are two types of group. You choose the type in **Group type** when you create it and cannot change it later.

| Group type | Description |
|---|---|
| **AI roles** | A table that sets the instruction AI, execution AI, review AI and number of reviews for each card type. These values are copied when a new card is created. |
| **General group** | A team that gathers AI connections as members and gives them role names. |

There are also two kinds of owner.

| Owner | Who sees it | Who edits it | AIs you can choose |
|---|---|---|---|
| **Shared group** | Everyone who is signed in | An administrator who manages system settings | System AIs |
| **My group** | You | You | System AIs and your own AIs |

Each owner can create only one **AI roles** group. If you have your own group, only it is used for your cards. If not, the shared group is used.

### Create an AI role group

1. Press **＋ New AI group** at the top right of the **AI Groups** tab. If there is no AI role group at all, you can also press **Create AI role group**.
2. Write the group name in the **New AI group** window.
3. Choose **AI roles** in **Group type**.
4. Press **Create group**.

When an administrator creates one, they choose **Shared group** or **My group** in **Whose group**. If you are not an administrator, it is always created as **My group**.

### Fill in the **AI by role** table

The columns of the table are **Card type**, **Instruction AI**, **Execution AI**, **Review AI** and **Review rounds**. One row means "when a new card of this type is created, these AIs and this number of reviews go into it".

> [Figure ai-groups-1] Screen to capture: the **AI by role** table of an AI role group with the **Common** row and one card type row

1. Choose AIs in the fields of the first row, **Common**. All card types follow these values.
2. To make a card type different, choose the type in **＋ Add card type** above the table. A row for that type appears.
3. Choose values in the fields of the type row. If you choose the item that begins with **Common**, it follows the value of the **Common** row.

- Fields are saved as soon as you change them.
- To delete a type row, press **×** next to the type name. It appears when you hover over the row. It is deleted right away without asking. The **Common** row cannot be deleted.
- A field you did not set in a type row follows the value of the **Common** row.
- Change the group name with **Edit info**. Delete a group with the **Delete** button. Press **Delete** in the confirmation window **Delete AI Group**.
- An AI that can no longer be used is shown in the field with **(unavailable)**. Choose another AI.

If you have both your own group and a shared group, a line appears below the group title. Your own group shows **Your cards use this group.** and the shared group shows **Not used for your cards: you have your own role group.**

### General groups

| What | What to press |
|---|---|
| Add a member | Choose an AI in **＋ Add member**. |
| Create a role | Press **＋ Add role**, write the role name in the **New role** window and press **Save**. |
| Give a member a role | Press **＋ Role** in the member row and check the roles. **＋ Add role** at the very bottom of the list creates a new role. |
| Remove a member | Press **Remove** in the member row. The member is removed right away without asking. |
| Turn a group on and off | Press the switch in the title row. |

The roles of a general group are names used within the team. They are different from the instruction, execution and review AIs of cards.

## My card management

Press **Menu** › **Windows** › **My card management** in the taskbar. The tabs are **Basic**, **Work** and **Test**. It also opens when you press **Change defaults** in the advanced settings window from a card's **AI** tab.

Every row is saved as soon as you change it. A row where you set your own value has a ↺ button (**Back to default**) on the right. Press it to go back to the system value.

| Tab | Row | Description |
|---|---|---|
| **Basic** | **Result review** | The number of result reviews for new Task cards. |
| **Basic** | **Restart·review limit** | The upper limit of the restart count and review count you can choose on a card. |
| **Work** | **Total time**, **Self-checks**, **One self-check**, **Restart on failure**, **When reviews run out** | Run settings for new Task cards. |
| **Test** | **One code case**, **One AI check**, **Result review**, **When reviews run out** | Values for new test cards. |

This window has no rows for choosing the instruction, execution and review AIs. Set the AI for each role in the table of an AI role group.

For the number of reviews of a new Task card, your own value in **Result review** in the **Basic** tab is used first. If you have no value there, **Review rounds** in the table of the AI role group is used.

## On a phone

- Open groups in **More** › **AI Management** › **Groups**. The role table is shown as a list of rows. Press a row to open the fields of that type.
- **My card management** is inside My settings in **More** › **Settings**.

## Related pages

- [Choose the instruction, execution and review AIs](roles.md)
- [Add an AI connection and check that it runs](connections.md)
- [AI review](../run/review.md)
- [Card kinds](../cards/kinds.md)
- [When an AI is not connected or cannot be used](../trouble/ai.md)
