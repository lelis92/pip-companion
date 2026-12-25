# Pip companion

Connects a Hermes agent to Pip, a small face on your Android phone.

Ask your agent:

> Install and enable the plugin lelis92/pip-companion, then connect me to Pip and give me the link.

Open the link on the phone that has Pip installed. It works once, for 15 minutes. Or do it by hand:

    hermes plugins install lelis92/pip-companion --enable
    hermes pip connect

If the agent does not know Pip yet, start a new conversation and ask again.

## What it does

- **Chat, voice, photos and files**, with replies written live.
- **Cards.** 142 kinds, from train tickets to dentist appointments, each with its own moving picture. The agent can also draw new ones. Spending, sending, deleting and publishing take a held press.
- **Writes first.** The agent looks in quietly a few times a day and writes only when something is worth it. Choose Quiet, Normal or Chatty and your quiet hours in the app, or just tell it. Turn it off with `hermes config set plugins.entries.pip-companion.settings.proactive false` before connecting, or pause the job "Pip checks in". For anything specific, just say it: "remind me on Friday", "every Monday, ask me how the running went".

## Privacy

Messages are sealed between the phone and your computer. The relay in between sees that something passed, when, and how big it was, never what it said. The default relay is a small hobby server without promises; to run your own, change the plugin's `relay` setting.

`hermes pip status` shows the connection and `hermes pip forget` ends it.
