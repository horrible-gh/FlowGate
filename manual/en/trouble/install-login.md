# Right after installation, and when you cannot sign in

Look up the text shown on the screen or in the terminal. It is quick to search this page for the text in the left column.

## The order to finish the installation

For the basic installation, you run a script in the terminal and then finish on the installation screen in the browser.

1. Run the installation script. When it ends, the last line in the terminal is an installation address that begins with `[i] Install:`.
2. Open that address in the browser. The **FlowGate 설치** (FlowGate installation) screen appears.
3. Follow the order at the top: **1. 토큰** (token), **2. DB**, **3. 서버** (server), **4. 관리자** (administrator), **5. 키** (keys), **6. 도구** (tools), **7. 확인·설치** (check and install), **8. 재기동** (restart), **9. 완료** (done)
4. In **2. 데이터베이스** (database), **다음** (Next) turns on only after you press **연결 테스트** (connection test).
5. In **4. 관리자 계정** (administrator account), set the ID and password of the first administrator yourself.
6. In **5. 키**, press **백업 파일 다운로드** (download the backup file) and check **백업했습니다** (I have backed it up). Keep the backup file in a safe place.
7. In **7. 확인·설치**, press **설치** (Install).
8. When **설치를 마쳤습니다. 입력한 관리자 계정으로 로그인하세요.** (The installation is finished. Sign in with the administrator account you entered.) appears, press **로그인 화면으로** (To the sign-in screen).

> [Figure trouble-install-login-1] Screen to capture: the **2. 데이터베이스** step of the **FlowGate 설치** screen (before the connection test, with the address and token hidden)

## When the installation script stops

| Terminal text | Cause | How to fix it |
|---|---|---|
| `Python not found on PATH. Install Python 3 (python.org) and re-run.` | Windows has no Python | Install Python 3 and run the script again |
| `[!] Client build failed. The install screen still starts; fix the build before` | The build of the screens failed. The installation screen still starts | Fix the cause of the build failure, build the screens again, then finish the installation |
| `[!] The install screen did not start.` | The server did not start within the waiting time | Find the cause with the log command on the same line (on Windows, in the new server window), fix it, then run the script again |
| `[i] Already installed:` | The installation here is already finished. This is not an error | Go to the sign-in screen |
| `[!] Unknown option` | You gave the script an option it does not know | Use only the options shown at the end of the line |

## When you are blocked on the installation screen

| Text on the screen | Cause | How to fix it |
|---|---|---|
| **콘솔에 출력된 주소로 다시 접속하세요** (Open the address shown in the console again) | The token is wrong, the server restarted and made a new token, or the installation is already finished | Open the last installation address shown in the terminal again. You can also enter only the token in the **1. 설치 토큰** (installation token) field and press **확인** (OK) |
| **서버에 연결할 수 없습니다.** (Cannot connect to the server.) | The installation server is off | Start the server again and open the new address |
| **DB에 연결할 수 없습니다.** (Cannot connect to the DB.) | The DB address, account or password is wrong, or the DB is off | Correct the values and press **연결 테스트** |
| **절대경로를 입력하세요.** (Enter an absolute path.) / **이 폴더에 쓸 수 없습니다.** (Cannot write to this folder.) | The path is not a full path or there is no permission to write | Enter the full path of a folder that the account running the server can write to |
| **이미 다른 프로그램이 쓰는 포트입니다.** (Another program already uses this port.) / **포트는 1~65535 사이 숫자입니다.** (The port is a number from 1 to 65535.) | A problem with the port value | Enter another port |
| **바인드 주소가 올바르지 않습니다.** (The bind address is not valid.) | A problem with the bind address value | Correct the value |
| **서비스 URL은 http:// 또는 https://로 시작하는 주소(경로 없이)여야 합니다.** (The service URL must be an address that starts with http:// or https://, without a path.) | The service URL has a path or another format | Enter it without a path, like `https://example.com` |
| **아이디는 영문·숫자·. _ - 3~64자입니다.** (The ID is 3 to 64 letters, digits, . _ -) / **이메일 형식이 올바르지 않습니다.** (The email format is not valid.) | A problem with a value in the administrator fields | Correct the value |
| **비밀번호 규칙(12자 이상, 3종류 이상)을 지켜 주세요.** (Follow the password rule: 12 or more characters, 3 or more kinds.) | The administrator password does not follow the rule | Set 12 or more characters with at least 3 of these kinds: upper case, lower case, digits, special characters |
| **키 백업을 확인해 주세요.** (Confirm the key backup.) | You did not check **백업했습니다** | Go back to **5. 키**, press **백업 파일 다운로드** and check it |
| **키가 백업한 내용과 다릅니다. 키 단계에서 다시 백업해 주세요.** (The keys differ from the backup. Back them up again in the key step.) | The keys changed after the backup | Download again and check it |
| **DB 값이 바뀌었습니다. DB 단계에서 연결 테스트를 다시 해 주세요.** (The DB values changed. Run the connection test again in the DB step.) | You edited a DB field after the connection test | Press **연결 테스트** again in **2. 데이터베이스** |
| **설정 파일을 쓸 수 없습니다.** (Cannot write the settings file.) | There is no permission to write the settings file | Correct the permission of the server folder and press **설치** again |
| **다른 설치 요청을 처리하는 중입니다.** (Another installation request is being handled.) | The installation request sent earlier is still being handled | Press it again after a moment |
| **줄바꿈이 들어간 값은 쓸 수 없습니다.** (A value with a line break cannot be used.) / **설정 파일에 그대로 저장할 수 없는 값입니다(예: ${...}). 값을 바꿔 주세요.** (This value cannot be stored as it is in the settings file. Change it.) | The value has characters that cannot be stored | Change that value (usually the password) |
| **직접 재시작하세요.** (Restart it yourself.) | The server cannot restart by itself or did not start again | Run the command shown on the screen on the server. Leave the screen as it is. When the server responds, it goes on to the next step |
| **서버 주소가 바뀌었습니다:** (The server address has changed:) | The address of the installed server differs from the address of the installation screen you have open (for example, you changed the port) | Go to the address shown next to it |
| **관리자 계정을 만들지 못했습니다. 서버 로그를 확인하세요.** (The administrator account could not be created. Check the server log.) / **Administrator setup failed — check the server log.** on the sign-in screen | The server could not create the administrator account when it started | Find the cause in the server log |

## When you cannot sign in

| Text on the screen | Cause | How to fix it |
|---|---|---|
| **Enter a username and password.** | A field is empty | Fill in both fields |
| **The username or password is incorrect.** | The account does not exist or the password is wrong. It also appears when a user of an OS account signs in with the FlowGate account fields | Enter them again. For an OS account, use **OS sign in**. If you forgot the password, ask an administrator for **Reset password** |
| **Account locked** **Unlocked in: (time left)** | The account is locked for a while after several wrong tries. While it is locked, even the right password does not work | When the time left is over, it goes back to the sign-in fields. Sign in again then |
| **This account is turned off. Contact your administrator.** | The account is disabled | An administrator presses **Enable again** in Settings › **MANAGE** › **Users** |
| **Network connection failed.** | No answer comes from the server | Check that the server is running and that the address and port are right, then press **Sign in** again |
| **OS sign-in is not available on this server.** / **OS sign-in is not available on this server right now. Contact your administrator.** | OS sign-in cannot be used on the server | Sign in with a FlowGate account |
| **The authentication code is invalid.** | The 6-digit code is wrong or old | Enter a new code from the authenticator app |
| **Your session has expired. Please sign in again.** | It took too long to enter the code after the password | Start again from the username and password |
| **The backup code is invalid.** / **This backup code has already been used.** | The code is wrong or already used | Enter another backup code or press **Back to OTP entry** |
| **If you lost your authenticator app, ask your administrator to reset TOTP.** | You have neither the authenticator app nor a backup code | An administrator presses **Reset** next to **Two-step verification** in the details of **Users** |
| **Two-step verification could not be set up.** | The setup request failed | Press **Back**, sign in again and set it up from the start |
| **Forgot your password?** **Contact your administrator.** | There is no function to reset it yourself | Get a temporary password from an administrator. See "When you forget your password" in [Sign-in and account](../start/login.md) |
| **The password does not satisfy the policy.** / **The new passwords do not match.** | The new password does not follow the rules or the two fields differ | Correct it and press **Change password** |
| **This invitation link is invalid or has expired. Ask your administrator for a new one.** | The link is wrong or expired, or the invitation was cancelled | An administrator presses **Send invitation again** in **Users** |
| You keep coming back to the **Password change required** screen after signing in | You have a temporary password | Set a new password and press **Change password** |
| The sign-in screen appears when you open a new tab | Each tab keeps its own sign-in | Sign in again in that tab |

### When you change your password in My settings

| Text on the screen | How to fix it |
|---|---|
| **The current password is incorrect.** / **Enter your current password.** | Enter the current password again |
| **The new password is the same as the current one.** | Set a different password |
| **The new password does not meet the password rules.** | Correct it to follow the rules |
| **The new password and its confirmation do not match.** | Enter the same text in both fields |

### When it says you have no permission

If the **No permission (403)** window appears in the middle of the screen, it is not a sign-in problem. You have no permission for that screen or action. Press **Back to my projects** or **Close**, and ask a project administrator to add you as a member or change your role.

## When the connection to the server is lost

| Text on the screen | Cause | How to fix it |
|---|---|---|
| The band at the top, **Connection to the server lost · reconnecting automatically…** | The server is off or restarting, or the network is down | Wait. When it is connected, the band disappears and the lists and chats come back by themselves. Messages that were not sent are sent again too |
| The same band changes to **An unknown error occurred** and **Reload** | Time has passed without a connection | Press **Reload**. If that does not help, check that the server is running |
| **Reconnecting…** in a list | That list is being read again after the break | Wait |
| **Not sent** on a message you sent | The message was sent while the connection was lost | It is sent again automatically when connected |

> [Figure trouble-install-login-2] Screen to capture: the **Connection to the server lost · reconnecting automatically…** band at the top of the designer

## When the server needs a restart

Some values in Settings › **System** take effect only after the server is restarted. Their rows are marked **Restart needed**.

| Text on the screen | Cause | How to fix it |
|---|---|---|
| The band **(count) waiting for a restart** and the **Restart server** button | Settings that need a restart have changed and are waiting | Press **Restart server** → **Restart** in the **Restart the server?** window. **Restarting** **The screen continues when the server is back.** appears, and the window closes when the server responds |
| The band has no button, only **Start FlowGate again on the server PC.** | This server cannot be restarted from the screen | Start FlowGate again on the server computer yourself |
| **This server has to be restarted by hand** | Same as above | Same as above |
| **The server is not answering. Check it on the server PC.** | The server does not respond after the restart | Check the state and log of the server on the server computer |

A restart cuts off AI runs and self-checks in progress. Check the work that will be cut off in the **Restart the server?** window before you press it.

## Related pages

- [Sign-in and account](../start/login.md)
- [Screen layout](../start/screen.md)
- [When an AI is not connected or cannot be used](ai.md)
- [When a run does not start or stops](run.md)
- [Install and sign in to tools](../ai/tools.md)
