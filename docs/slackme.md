# Task-completion notifications with `slackme`

`slackme` runs a command and sends a Slack DM through the Command Notify
app when it finishes. The message includes success/failure, the command,
elapsed time, exit code, and VM hostname. This provides a useful phone
notification without needing to resume the agent from the phone.

The [decision memo](architecture-decisions.md#long-tasks-and-notifications)
records why this is part of the workflow.

## Usage

On the workspace, wrap the command you want to monitor:

```sh
"$HOME/bin/slackme" ./gradlew assembleDebug
"$HOME/bin/slackme" npm test
```

Command output stays in the terminal, and `slackme` returns the command's
exit code. The helper is installed at `~/bin/slackme` by
[the workspace bootstrap](../templates/gcp-dev/startup.sh).

## How agents should use it

- Wrap substantial, finite tasks such as builds, test suites, or evaluations
  when a completion alert is useful. Avoid sending a notification for every
  small command.
- Wrap the task itself. Wrapping an interactive agent CLI sends an alert
  only when that CLI exits, rather than after each task it performs.
- Keep credentials out of command arguments: those arguments appear in
  the notification. Supply credentials through the established secret-loading
  mechanism.
- Use a persistent session and extend the VM deadline when needed.
  `slackme` does not prevent auto-stop or preserve the task through shutdown.
  See [workspace lifetime](coder-server.md#workspace-lifetime-and-sessions).

## Access and delivery

The helper uses the workspace's current 1Password authentication to read:

- `op://workspace-env/slack-notify/token` — the app's Slack token.
- `op://workspace-env/slack-notify/member_id` — the DM recipient.

It then calls Slack's `chat.postMessage`. This app-based DM has been useful
for notifications; messages sent as myself through an agent's Slack MCP
did not notify me in my experience. Alternative Slack settings have not
been evaluated.

Delivery is best effort: missing credentials skip the message, and the
helper does not verify Slack's API response. Its exit code reports the task
result, not notification delivery. If an alert is missing, check 1Password
access, app permissions, the recipient, and Slack notification settings.
