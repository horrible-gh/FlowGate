# When an AI is not connected or cannot be used

Look up the text shown on the screen. The order is symptom, cause and how to fix it.

## When you cannot save an AI connection

| Symptom | Cause | How to fix it |
|---|---|---|
| **＋ Add AI** cannot be pressed and **You can register up to 300 AI.** appears | The list is full. | **Delete** AIs you do not use. |
| **Save** cannot be pressed | A field marked `*` is empty. For a remote method, you have not chosen a **Target Agent** or the agent list has not arrived yet. | Fill in every field marked `*`. [Add an AI connection and check that it runs](../ai/connections.md) |
| **An AI connection with this name already exists. Choose a different name.** | The same name is in the same list. | Change the name. |
| **No Agent available.** | There is no agent to choose. A system AI uses system agents and your own AI uses your own agents. | Register and connect an agent first. [Agents](../ai/agents.md) |
| An agent with ○ in front of its name cannot be chosen in the **Target Agent** list | That agent is not online. | Start the agent program on the agent PC. Check **Online** on the agents screen, then open the window again. [Agents](../ai/agents.md) |
| An agent cannot be chosen even though its name has ● in front | It is online, but it cannot use an AI CLI. For **Remote API**, agents that cannot run API calls cannot be chosen either. | In the agent list, see whether **AI CLI not found on this PC. It cannot receive CLI jobs.** is on that row. If it is, install an AI CLI on the agent PC. If not, choose another agent. |
| **No Agent that can run API calls (ai_api).** | There is no agent that can run **Remote API**. | Change the **Execution method** to **Local API** or prepare another agent. |
| A text says that an internal address cannot be saved | You entered an internal network address in **Local API** of your own AI. | Change the **Execution method** to **Remote API** and choose your own agent inside that network. |
| **The saved Agent was not found. Pick another.** | The agent saved in that AI connection is not in the list now. | Choose the **Target Agent** again. |
| **List load failed** | The list of kinds and models did not arrive from the server. | **Kind** opens as **Custom**. Write the command yourself, or close the window and open it again. |
| **This AI cannot be deleted while a task is using it.** | Running work uses that AI. | Delete it after the work finishes. |
| **A save is in progress. Wait for it to finish and try again.** | The previous save has not finished. | Press it again after a moment. |

## When **Check launch** fails

| Symptom | Cause | How to fix it |
|---|---|---|
| **Local CLI** of a system AI shows **Launch failed** | The CLI ended with an error, ended without an answer, or its login on the server is missing or expired. The last text left by the CLI is at the end of the red notice. | In **Tool installation**, see that the tool is **Installed** and press **Connection test**. If **Login required** appears, press **Log in**. [Install and sign in to tools](../ai/tools.md). If you edited the command by hand, check the **Executable** and **Command** under **Edit manually** in the edit window. |
| **API key error (authentication refused)** | The key is wrong or expired. | Enter a new key in **API key** in the edit window and press **Save**. |
| **Address error (API not found)** | The **API Base URL** is wrong. | Correct the address. |
| **Model name error (model not found)** | The **Model** is wrong. | Correct the model name. |
| **Rate limit exceeded** | You reached the usage limit of the AI service. | Try again after a moment. |
| **Cannot check** and **API key is not set** | It was saved without a key. `*` is next to the name. | Enter the **API key** in the edit window. |
| **The target Agent is offline** in red | The agent of that AI is not online. The launch check is shown as failed. | Start the agent on the agent PC. Check **Online** on the agents screen, then press it again. |
| **The target Agent is not available** | The agent is **Disabled**, has not been connected yet, had its credential revoked, or its version does not match. | See the state of that agent on the agents screen. [Agents](../ai/agents.md) |
| **The Agent does not report command execution (ai_cli)** | No AI CLI was found on the agent PC. | Install an AI CLI on the agent PC. |
| **The Agent working folder is not set** | **Job folder location** of the agent is empty. | Write the **Job folder location** in the agent's edit window and press **Save changes**. |
| **The Agent did not pick up the job** | The agent did not take the job. | See the state and the number of running jobs in the agent list. Jobs beyond the maximum concurrent number wait in order. |
| **Timed out** | There was no answer within 2 minutes for the remote CLI or 30 seconds for the APIs. | Press it again after a moment. |
| **curl is not available on the Agent PC** | **Remote API** makes its calls with curl on the agent PC. | Install curl on the agent PC. |
| **Not a public address (nothing is sent to internal addresses)** | The **Local API** address of your own AI is an internal address. | Register it as **Remote API**. |
| Your own AI's row has no **Check launch** button | You created your own AI as **Local CLI**. | Register it again as **Remote CLI** or an API method. |

## When an agent does not connect

| Symptom | Cause | How to fix it |
|---|---|---|
| It stays at **Waiting for enrollment** | You have not registered with the token on the agent PC yet, or the token expired. | In the edit window, **Reissue enrollment token** → **Copy** → use it on the agent PC within 10 minutes. |
| The edit window has no **Connection** group and no **Reissue enrollment token** | The agent is already connected. The **Connection** group appears only before it is connected. | You cannot get a new token for a connected agent on this screen. To connect another PC, register a new agent. [Agents](../ai/agents.md) |
| **The enrollment token has expired.** | 10 minutes have passed. | Press **Reissue enrollment token**. You do not need to delete the agent and create it again. |
| **Enable and save the Agent to issue a registration token.** | **Enabled** of the agent is off. | Turn on **Enabled** and press **Save changes**. |
| **Offline** | There has been no connection signal for more than 90 seconds. | On the agent PC, check that the agent program is running and can reach the server. |
| **Protocol incompatible** | The version of the agent program does not match the server. | Change the agent program to a version that matches the server. |
| **Credential revoked** | The credential was revoked. | Get a new token in the edit window and register again on the agent PC. |
| **AI CLI not found on this PC. It cannot receive CLI jobs.** | No AI CLI was found on the agent PC. This agent cannot receive jobs. | Install an AI CLI on the agent PC. After that it receives jobs from the next connection. The **Tool installation** screen is for the server computer. |
| When deleting, **This agent has jobs in progress. Delete it after they finish.** | That agent is working. | Delete it after the jobs finish. |
| It is not deleted and an error text appears | An AI connection uses that agent as its **Target Agent**. | Change the **Target Agent** of that AI connection to another agent or delete the AI connection, then try again. |

## When you cannot install or log in to a tool

| Symptom | Cause | How to fix it |
|---|---|---|
| The row shows **Node.js required** and has no button | Node.js is not there. | Press **Install** in the **Node.js** row, then try again. |
| The button of the row is **Guide** | It cannot be installed automatically on this server. | Follow the **Guide** window and install it on the server yourself, then press **Check again**. |
| **Installation failed** | The reason appears below the row. | See the log with **Details** and press **Reinstall**. |
| **Another installation is running.** | Another installation is running. It may have been started by someone else. | Press it again after it finishes. |
| **This tool was not installed from this screen.** | The tool was already on the server. | Manage it on the server directly. |
| **Connection test** cannot be pressed and **Not registered as an AI provider** appears | The tool is not in the system AI list. | In **AI List**, press **＋ Add AI** and add a system **Local CLI** of that kind. |
| **Login required** | The login of that CLI on the server is missing or expired. | Press **Log in**. |
| **Connection failed** and **The command ended with an error.** | The CLI ended with an error. | Read the output below the row. Check the command of that AI in **AI List**. |
| **Connection failed** and **The command ended, but the AI did not answer.** | The CLI ended but there is no answer. | Check the command of that AI in **AI List**. |
| **There was no answer within the time limit.** below the row | The command started but did not answer within the time limit. It is not confirmed whether it is logged in. | Press **Connection test** again. |
| **Delete** of an unfolded row is off | Hover over it to see **Claude or Codex uses it, so it cannot be deleted.** | It cannot be deleted while Claude or Codex uses that tool. |
| **The login could not be started** in the login window | The login address did not arrive. | Press **Try again**. |
| **The time to enter the code has passed** in the login window | The time limit has passed. | Press **Try again**. |
| **Copy the whole code and paste it** in the login window | The pasted code was cut off. | Copy the code again to the end and press **OK**. |
| **This is not a valid code** in the login window | The code is wrong. | Paste it again. |
| The login window disappears by itself | A login of the same tool was started somewhere else, or the tool was reinstalled or deleted. | Press **Log in** again. |

## When a run does not start because of an AI

| Symptom | Cause | How to fix it |
|---|---|---|
| The **AI setup** window opens and the run does not start | Your account has never saved an AI for each role. It opens only once per account. | Choose in all three rows and press **Save**. For a role you will not use, choose **Do not use**. [Choose the instruction, execution and review AIs](../ai/roles.md) |
| **Save** in the **AI setup** window cannot be pressed | A row is still at **Not configured**. | Choose in the remaining rows. |
| A text beginning with **Cards are running, so the AI setup was not saved** | That Flow has a running card. Nothing was saved. | Press **Save** again after that card finishes. |
| **Another AI setup of this account is being saved. Save again in a moment.** | Another save of the same account is in progress. | Press **Save** again after a moment. |
| **The AI role settings could not be checked. Try again shortly.** | Your settings could not be read before the run. | Press the run button again after a moment. |
| The card state is **AI setup required** | A role of that card is **Not configured**. | Choose an AI in the card's **AI** tab. |
| The card state is **AI unavailable** | The AI saved on the card cannot be used now. | Find the cause in the table below. |

### Causes of **AI unavailable**

The cause appears in the run result window. In every case you can run again after changing the AI of that role to another one in the card's **AI** tab.

| Text in the run result window | How to fix it |
|---|---|
| **The card AI was deleted** | Change the card's AI to another AI. |
| **The card AI is turned off (admin settings)** | Ask an administrator to turn the AI on, or change to another AI. |
| **The card AI is turned off (the owner's AI settings)** | The owner turns it on in **AI List**, or change to another AI. |
| **This AI is not allowed in this project** | Ask an administrator to allow it, or change to another AI. |
| **The card AI is not assigned to a remote Agent** | The owner chooses the **Target Agent** of that AI connection, or change to another AI. |
| **The AI stored on the card cannot be used now** | Change to another AI. |
| **The card AI's owner cannot work in this project** | Give the owner permission in this project, or change to another AI. |
| **The card AI's details could not be checked** | Run again after a moment. |

## When you cannot change the **AI** tab of a card

| Symptom | Cause | How to fix it |
|---|---|---|
| **Running: it cannot change now** at the red mark next to the row | That card is running. | Change it after the run finishes. |
| **This value cannot be saved** at the red mark next to the row | The AI you chose was deleted or turned off meanwhile. Or it is an AI you cannot use. | Choose another AI. |
| **Result review** is off | **Review AI** is **Do not use**. | Choose a **Review AI**. |
| The **Instruction AI** row shows **Do not use** and is off | The instruction is already written. | This is normal. |
| You changed an AI group but the card's AI is the same | Group values are copied only when a card is created. | Change cards already created in the **AI** tab. |

## When you are blocked in AI groups

| Symptom | Cause | How to fix it |
|---|---|---|
| **AI roles** in **Group type** cannot be chosen | That owner already has an AI role group. | Edit the existing group. [AI groups and new card defaults](../ai/groups.md) |
| **An AI group with this name already exists.** | The name is taken. | Write another name. |
| **You can't edit this AI group.** | Only administrators edit shared groups. | Ask an administrator or create **My group**. |
| **A shared group takes system AI only. Add your own AI to one of your groups.** | You tried to put your own AI into a shared group. | Put it into your own group. |
| **Could not load role settings.** or **Could not save role settings.** above the table | Reading or saving failed. | Press **Reload**. |

## When commands only wait or are refused

An administrator looks at **Settings** › **System** › **Command runs**.

| Symptom | Cause | How to fix it |
|---|---|---|
| **Over budget** next to the **RAM** field | The RAM limit of one command in that row is larger than the budget. The commands of that row are refused right away. | Lower the **RAM** of that row or raise the **Budget**. |
| **Not allowed** next to **Concurrent** | **Concurrent** is 0. The commands of that row do not run. | Change it to 1 or more. |
| A row at **Waiting** stays long in **Waiting and running commands** | The number of concurrent runs or the RAM budget is used up. | Wait for the commands ahead to finish. Raise the limit, or use **Force end** on a stuck command. |

## Related pages

- [Add an AI connection and check that it runs](../ai/connections.md)
- [Agents](../ai/agents.md)
- [Install and sign in to tools](../ai/tools.md)
- [Choose the instruction, execution and review AIs](../ai/roles.md)
- [When a run does not start or stops](run.md)
