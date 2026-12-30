# Sign-in and account

## Sign in

1. In a browser, open the server address with `/login` added. Example: `https://example.com/login`
2. Enter **Username or email** and **Password**.
3. Press **Sign in**.

After you sign in, the dashboard opens. If you were looking at another screen before signing in, you return to it.

> [Figure start-login-1] Screen to capture: the sign-in screen (both fields empty, with the **Sign in** and **OS sign in** buttons visible)

You stay signed in only in that browser tab. If you open a new tab, sign in again.

### Sign in with an OS account

Users created from an OS account on the server computer sign in this way.

1. Press **OS sign in**. **Signing in with an OS account** appears and the first field changes to **OS account name**.
2. Enter the OS account name and password.
3. Press **Sign in with OS account**.

To go back, press **Sign in with a FlowGate account**. If **OS sign in** is off and **OS sign-in is not available on this server.** is shown, sign in with a FlowGate account.

## Two-factor authentication

For an account with two-factor authentication set up, the **Two-factor authentication (OTP)** screen appears after the password.

1. Enter the 6-digit code from your authenticator app. It is checked as soon as you enter the sixth digit.
2. If you cannot use the authenticator app, press **Use backup code**, enter one backup code and press **Verify**. Each backup code works only once.

### Set it up for the first time

If the administrator's policy requires it, the **Set up two-step verification** screen appears while you sign in.

1. Press **Start setup**.
2. Enter **Key for your authenticator app** in your authenticator app. You can also press **Open in authenticator app (otpauth)**.
3. Write down the codes under **Backup codes — shown only this once** and keep them somewhere safe.
4. Enter the code in **6-digit code from the app** and press **Finish setup**.

If you leave the screen before the code is verified, nothing is saved. The next time you sign in, you start over with a new key.

> [Figure start-login-2] Screen to capture: the **Two-factor authentication (OTP)** screen (the 6 boxes empty)

## Change the password at first sign-in

When you sign in with a temporary password from the administrator, the **Password change required** screen appears.

1. Enter the same value in **New password** and **Confirm password**. The rule is shown on the screen: **At least 12 characters and any two of uppercase, lowercase, number, or special character**
2. Press **Change password**.

You cannot open any other screen until you set a new password.

### When you receive an invitation link

1. Open the invitation link from the administrator. The **Accept invitation** screen appears.
2. Choose a password and press **Set password**.
3. When **Your password is set. Please sign in.** appears, sign in.

## My account

Press the account button (the first letter of your name) at the top right to open the menu.

| Menu | What it does |
|---|---|
| **My profile** | Opens the my-account screen in the settings |
| **Change password** | Opens Settings › **My settings** › **Security · sessions** |
| **Log out** | Signs you out and goes to the sign-in screen |

### Change your password

1. Press **Change password** in the account menu.
2. Press **Change** on the **Change password** row.
3. Enter **Current password**, **New password** and **Confirm new password**, then press **Change password**.

**Your password was changed. Other sessions were signed out.** appears. You are signed out on every device except this one.

OS account users see **You sign in with an OS account, so change the password in the OS.** instead of the fields.

### See and sign out signed-in devices

Do this in **Sign-in sessions** in **Security · sessions**. The device you are using now is marked **This session**.

| What you want to do | What to press |
|---|---|
| Sign out one other device | **Sign out** on its row |
| Sign out all other devices | **Sign out all other sessions** → confirm |
| Leave this device | **Sign out on this device** |

> [Figure start-login-3] Screen to capture: the **Security · sessions** screen in the settings (two rows in the **Sign-in sessions** list, one marked **This session**)

## When you forget your password

You cannot reset it yourself on the sign-in screen. Ask the administrator.

### What the administrator does

In Settings › **Manage** › **Users**, press the user's row to open the details.

| Situation | What to press | Result |
|---|---|---|
| Forgot the password | **Reset password** → confirm | The temporary password is shown once in the **Hand this over** window. **Copy** it and give it to the user yourself. You cannot see it again after closing the window |
| Lost the authenticator app | **Reset** next to **Two-step verification** → confirm | **Two-step verification reset**. The setup and the backup codes are deleted |
| The invitation link expired | **Send invitation again** | A new invitation link appears. Give it to the user yourself |
| The account is disabled | **Enable again** | **Enabled again** |

A user who receives a temporary password signs in and sets a new password on the **Password change required** screen.

Create a new account with **Create user** on the same screen. In **How to start**, choose **Invitation link** or **Temporary password**. An invitation link is valid for 7 days.

> [Figure start-login-4] Screen to capture: the **Users** screen in the settings with one user's details open (the **Reset password** button visible, with example values for the name and email)

## On a phone

The sign-in screen and the steps are the same as on a PC. After you sign in, the mobile screen opens.

## Related pages

- [Right after installation, and when you cannot sign in](../trouble/install-login.md)
- [Screen layout](screen.md)
- [Use FlowGate on a phone](mobile.md)
- [Create projects, groups and Flows](project-flow.md)
