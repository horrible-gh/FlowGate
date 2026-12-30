# Connect a repository

You can connect a repository from any of these: the **Git** tab of the designer, the **Git** screen of the project settings, or the Git station. You do it once per project.

## Before you connect

- Have the repository address and the name of the branch to use as the base ready.
- If the repository needs authentication, have a username and an access token ready. These two are the only authentication fields.
- Your project role must be administrator to finish connecting. A developer can open the window, but pressing **Test connection** or **Connect** shows **You do not have permission to change the Git settings of this project.** For reviewers and view-only members the **Connect Git** button is off. Only administrators can press the **Git settings** button in the project settings and the Git station.

## Connect

1. Open a project and a Flow in the designer and press the **Git** tab in the right panel. The tab cannot be pressed until a Flow is open. If the project is not connected, **Git not connected** appears.
2. Press **Connect Git**. The **Connect Git** window opens.
3. Fill in the fields.

   | Field | What to enter |
   |---|---|
   | **Repository URL** | The repository address. Example: `https://example.com/team/repo.git` |
   | **Provider** | One of **Generic Git**, **GitHub**, **GitLab**, **Gitea** and **GitBucket**. The initial value is **Generic Git**. |
   | **Username** | The account name in the repository |
   | **Access token** | A token issued by the repository. The characters you type are hidden. |
   | **Base branch** | The branch to use as the base. The initial value is `main`. |

4. Press **Test connection**. It is fine if **Connection works** appears next to the button. The test saves nothing.
5. Press **Connect**. The test, saving the settings and preparing the repository run in order.
6. It is done when the window closes and **Git not connected** disappears. No separate text announces success.

In a Flow created before the repository was connected, the branch name may be **—** and **No workspace (group cleaned up)** may appear. The Git tab then has no run box and no **Individual actions**. A Flow created after connecting is the same at first. Change the mode to **Edit** in **Conversation** and send a message to the AI, and the branch name and the run box appear. A message sent in **Read** mode does not make them appear. For modes, see [Read, Execute and Edit modes](../chat/modes.md).

> [Figure git-connect-1] Screen to capture: the **Connect Git** window with an example address entered and **Connection works** next to **Test connection**. The token field is hidden

The rules for the fields are as follows.

- **Repository URL** and **Base branch** are required. If you leave them empty, **Enter the repository URL and Base branch.** appears.
- The address must start with `http://`, `https://` or `ssh://`, or have the form `user@host:path`. Otherwise **Check the repository URL format.** appears.
- Do not put an account or token in the address. Enter them separately in the **Username** and **Access token** fields.

## When preparing the repository fails

If the settings were saved but only preparing the repository failed, the window stays open and shows a message and the **Prepare repository again** button.

1. Press **Prepare repository again**.
2. If it succeeds, the window closes.
3. If a value was wrong, correct the field and press **Connect** again. When you change a field, the **Prepare repository again** button disappears.

## Close and minimize the window

- Pressing **Cancel** or closing the window clears the values and the token you entered. A save or repository preparation already sent runs to the end.
- If you minimize the window, the values you entered stay.
- If you switch projects, the window closes and the values are cleared.

## Change the token or address after connecting

Change them with the **Git settings** button. It is in three places.

| Place | When it appears |
|---|---|
| The top of the **Git** screen in the project settings | Always |
| The title bar of the [Git station](station.md) | Always |
| The run box of the Git tab | When it stopped because of a problem with remote authentication or remote access |

1. Press **Git settings**. The **Connect Git** window opens, filled with the saved values.
2. Change only the fields you need. The **Access token** field shows **Saved token in use · type only to change**. If you leave it empty, the saved token is used as it is.
3. Press **Connect**.

The saved token is not shown on the screen again.

## Check and change it in the project settings

The **Git** screen of the project settings shows the saved settings: **Repository**, **Provider**, **Enabled**, **Base branch**, **Default finalize action**, and whether a **Secret** is registered.

To change them, press **Git settings** at the top. When you save in the **Connect Git** window, this screen changes to the new values. If there are no settings, **Git is not configured** appears, and you connect with **Git settings** here too.

## On a phone

Choose a Flow in **Git** in the bottom menu, then press **Connect Git**. The window and fields are the same as on a PC. The Git station on the phone has no **Git settings** button.

## Related pages

- [A tour of the Git screens](overview.md)
- [Commit, update and push](commit-sync.md)
- [Git station](station.md)
- [When Git connections or Git work are blocked](../trouble/git.md)
