# Protect and recover an account

Each person has one account for this installation. Signing in to a different
workspace does not give the account a different password or authenticator.

## Add an authenticator

1. Open the workspace menu and choose **Account security**.
2. Choose **Set up authenticator** and confirm your password. Scan the QR
   code with your authenticator app, or enter the setup key manually.
   Keep the QR code and key private. Restart setup if ten minutes pass.
3. Enter the current six-digit code. Wait for the next code if you just
   used this one. Check that your device sets the time automatically.
4. Save the single-use backup codes somewhere separate from your phone.
   Keep this tab open until you have saved them. A downloaded copy is plain
   text. Move it to a password manager and remove the unprotected file.
5. Continue to sign in. Enter your password, then a fresh code from your
   app. The same second step applies when accepting an invitation while
   signed out.

## Recover with one backup code left

At **Sign in**, enter your email, password and last unused backup code.
Choose **Get new backup codes**. Save the new set before continuing.
This ends your sign-ins and assistant connections and cancels every old
code. Your authenticator stays on. If you started with an invitation,
reopen the original invitation and use a new code.

The last backup code is reserved for this exchange or for turning off
the authenticator while signed in. A password reset cannot replace
the backup codes. After 12 incorrect six-digit codes within 24 hours,
wait for the time shown or use a backup code. The shorter password
and code retry limit still applies to both.

If you lose the phone, use a backup code in place of an authenticator
code. **Turn off authenticator** requires your password and another
unused code. Set up the replacement device immediately and save the
new codes. If you have lost both the authenticator and every backup
code, contact your installation operator. There is no built-in override
to remove the second factor. Plan for this before relying on one Admin.

## Change a known password

In **Account security**, enter your current password and the new password
twice. Confirm with an authenticator or backup code if prompted. Choose
at least 12 characters. Spaces count. Passwords are case-sensitive.

Changing or resetting a password, turning on the authenticator or turning
it off ends all browser sign-ins and assistant connections for this account
across the installation. Sign back in and reconnect any assistants you still
need. An ordinary **Sign out** affects only the current browser sign-in.

## Forgot your password?

Ask the person who operates this installation to verify your identity and
issue a reset code. EtchBI sends no email. Go directly to your usual EtchBI
address and choose **Forgot password?** on the sign-in screen. Enter your
account email, the reset code and a new password twice. The most recent
code works once and expires in 15 minutes. Sign in again with the new
password. Any enrolled authenticator is still required.

## Issue a reset code as the installation operator

Access to the installation host is required. A workspace Admin role
alone conveys no password reset privilege.

1. Verify the person and the exact account through an independently
   established channel. Follow your organization's recovery procedure.
   Do not use a new contact address supplied with the request.
2. Use a private, unrecorded terminal on the installation host. Check
   the Compose project first. From the same checkout and with the same
   Compose options as the running installation, run the following command.

   ```sh
   docker compose -f deploy/docker-compose.yml exec api etchbi issue-password-reset
   ```

   If you use the [HTTPS proxy](edge/README.md), include
   `-f deploy/edge/compose.edge.yml` before `exec`. Use any custom project
   name and environment file from your installation too.
3. Enter the verified account email. Confirm only after completing the
   identity check. Deliver the displayed code privately through the
   verified channel. Never copy it into logs, chat history or a ticket.
   Record the operator, authorization and outcome separately.
4. Confirm that the person can sign in. A second issuance invalidates the
   first code. A failed identity check calls for no code issuance.

An issued code alone does not end sessions. If an account may be compromised,
restrict access immediately, review memberships and grants and reconcile any
recent changes. A reset does not recall exports or information already passed
to another service. Review the [threat model](../docs/threat-model.md) before
using a shared installation.
