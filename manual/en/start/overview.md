# What FlowGate does

FlowGate is a tool for splitting work into cards, having an AI work on each card, and letting a person check and approve the result. The dashboard introduces it like this: **FlowGate is where ideas turn into real work.**

## The order of work

1. Create or open a project.
2. Create a group in the project, and a Flow in the group.
3. In the Flow's chat, talk with the AI and write the requirement.
4. Place cards on the canvas and connect them with arrows.
5. Run it. The AI writes documents and does the work, card by card.
6. Read the result and approve it in the Confirm card.
7. If the project uses Git, merge the work into the target branch.

If you are new, follow [Tutorial: from start to merge](../tutorial.md) once.

## The four units

| Unit | What it is |
|---|---|
| Project | The largest unit. It has a name, an identifier, a description and a color. You can have several open at once. |
| Group | Holds Flows together within a project. It has a name and an identifier. |
| Flow | One piece of work in a group. It comes with one canvas and its chat. Menus and dialogs on the screen call it **Flow**. |
| Card | One box placed on the canvas. Each card has a kind and documents. |

> [Figure start-overview-1] Screen to capture: the designer with the example project › group › Flow expanded in the Project Explorer and three or four connected cards on the canvas in the center

## Where to do what

| What you want to do | Place | Page to read |
|---|---|---|
| Create projects, groups and Flows | The **Open project** dialog, the **File** menu in the designer | [Create projects, groups and Flows](project-flow.md) |
| Talk with an AI | The **Conversation** tab in the designer's right panel | [Start a chat](../chat/basics.md) |
| Place and connect cards | The canvas in the center of the designer, the **Palette** tab in the right panel | [Place and connect cards](../cards/place-connect.md) |
| Run and stop | The run buttons in the designer's toolbar | [Run a Flow](../run/run.md) |
| Check results and approve | The cards on the canvas and the Inspector | [Confirm cards and approval](../run/approve.md) |
| Connect a repository, commit, merge | The **Git** tab in the designer's right panel, **Git station** | [A tour of the Git screens](../git/overview.md) |
| Register the AIs you use | **AI Management** | [A tour of the AI settings screens](../ai/overview.md) |

## Related pages

- [Screen layout](screen.md)
- [Terms](terms.md)
- [Tutorial: from start to merge](../tutorial.md)
- [When you cannot create or edit projects, Flows or cards](../trouble/canvas.md)
