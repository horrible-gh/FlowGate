# Card kinds

A card is the unit that takes on one piece of work in a Flow. Choose cards in the **Palette** tab of the designer's right panel and place them on the canvas.

> [Figure cards-kinds-1] Screen to capture: the **Palette** tab in the designer's right panel, showing all three groups **Design**, **Work** and **Control**

## Cards in the palette

The palette has three groups: **Design**, **Work** and **Control**.

| Group | Card | What it does |
|---|---|---|
| Design | **Basic design**, **Protocol**, **Logic**, **DB design** | Makes a design document. |
| Work | **Research** | Investigates and leaves a report. |
| Work | **Task** | Works according to the instruction and leaves a report. |
| Work | **Test** | Tests the result with scenarios. See [Test cards](../run/test-card.md). |
| Control | **Confirm** | A person looks at the result and approves it. See [Confirm cards and approval](../run/approve.md). |
| Control | **Run** | Runs a registered command. |
| Control | **Join** | Brings several split lines together into one. See [Parallel lines and joins](parallel-join.md). |
| Control | **Subflow** | Has its own canvas inside. See [Subflows](subflow.md). |

## The Requirement card

The **Requirement** card is not in the palette. When you create a Flow, one is already on the canvas. This card is the start of the Flow. The Requirement card cannot be copied.

To create a Flow, see [Create projects, groups and Flows](../start/project-flow.md).

## What you see on a card

> [Figure cards-kinds-2] Screen to capture: one Task card on the canvas, enlarged, showing the kind name and number in the head row, the title in the middle and the document buttons in the bottom row

| Place | What you see |
|---|---|
| Head row, left | The kind icon, the kind name, the card number |
| Head row, right | The state icon. The state text appears when you hover over it. |
| Middle | The card title |
| Bottom row | Document buttons. Press one to open that document's window. Cards without documents, such as Join cards, have **View reflection**. |

- The title of a card you just placed is the same as its kind name, so the title row looks empty.
- What the state icons mean is in [Read the state of cards and Flows](../run/status.md).
- What you can do in the document window is in [View and edit card documents](../run/documents.md).

## Cards that appear by themselves

Sometimes a finished Task card appears on the canvas although you did not place it.

| Card title | When it appears |
|---|---|
| **Chat work (time)** | When source changed by a chat AI in an edit mode was committed. A chat called from a phone does not make a card. |
| **Pull (branch)** | When changes in the base came in through **Update** |

Hover over the mark in front of the state icon to see **Chat** or **Pull**. These cards have no documents. Press **View reflection** to see what changed.

## Select a card and view it in the Inspector

1. Press a card on the canvas once.
2. The card appears in the Inspector at the bottom of the screen. The tabs are, in order, **Documents**, **Settings**, **AI** and **Q&A**; only the tabs that apply to the card are shown.

Right-clicking the card and pressing **View details** does the same.

## Change a card's title

1. Select the card and press the title in the Inspector's header row.
2. Type the title and press `Enter`. To stop, press `Esc`.

- A title can have up to 30 characters. Beyond that, **A title must be 30 characters or fewer.** appears.
- If you leave it empty, **Enter a title.** appears.
- For a running card, **The title of a running card cannot be changed.** appears.

## On a phone

The phone and tablet screens have no canvas and no palette. Work with cards on the PC screen. See [Use FlowGate on a phone](../start/mobile.md).

## Related pages

- [Place and connect cards](place-connect.md)
- [Move cards and view the canvas](canvas.md)
- [Read the state of cards and Flows](../run/status.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
