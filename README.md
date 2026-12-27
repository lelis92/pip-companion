# Pip companion

Connects a Hermes agent to Pip, a small face on your Android phone.

Ask your agent:

> Install and enable the plugin lelis92/pip-companion, then connect me to Pip and give me the link.

Open the link on the phone that has Pip installed. It works once, for 15 minutes. By hand, or if you are the agent setting this up (run the second command in the background, leave it running, and pass on the link it prints at once):

    hermes plugins install lelis92/pip-companion --enable
    hermes pip connect

The Hermes gateway has to be running (`hermes gateway status`), because it is what answers in Pip. If the phone is connected but nobody answers, restart it. If the agent does not know Pip yet, start a new conversation and ask again.

## What it does

- **Chat, voice, photos and files**, with replies written live.
- **Cards.** 142 kinds, from train tickets to dentist appointments, each with its own moving picture. The agent can also draw new ones. Spending, sending, deleting and publishing take a held press.
- **Writes first.** The agent looks in quietly a few times a day and writes only when something is worth it. Choose Quiet, Normal or Chatty and your quiet hours in the app, or just tell it. Turn it off with `hermes config set plugins.entries.pip-companion.settings.proactive false` before connecting, or pause the job "Pip checks in". 
- **Reminders** that the phone keeps itself, so they come even when the computer is off. It can ring like an alarm, write, or both.
- **Hands on the phone** (Pip 0.11 and later, tool `pip_phone`): open apps and links, play and steer music in any player (Spotify, YouTube Music, Apple Music...), alarms and timers in the phone's Clock, the calendar, torch, volume and battery. Each needs the phone's yes the first time; the app's settings page "What I can do here" shows them all. The phone answers with what really happened, and refuses requests that arrive late.
- **Using apps for you**, if you switch it on under Accessibility on the phone: the agent reads the screen and taps, types and scrolls like a person. A sign with Stop is on screen the whole time. The phone itself refuses settings, permission pages, installers, the lock screen and password fields, and any button that pays, sends, posts or deletes unless you have just said yes with a held press. Make Pip your phone's assistant app and holding the home or power button opens it straight into listening.

For anything specific, just say it: "remind me on Friday", "every Monday, ask me how the running went".

## Updating

It updates itself a few times a day, never in the middle of an answer, and only to versions the maintainer signed. It reads the signed release statement on the relay, has Hermes install exactly the commit it names, and checks every file against the statement before Hermes scans, prepares or loads any of it. Hermes' security scan still applies, and an update that wants new powers waits for your yes in the app. `hermes plugins auto-update off` turns all of that off.

The add-on is held at its signed commit, so `hermes plugins update` says it is pinned. By hand, `hermes plugins install lelis92/pip-companion --force --ref <commit>` installs any commit you choose.

## Which AI

Pip thinks with whatever model your Hermes uses; `hermes model` changes it.

- **ChatGPT:** sign in with `hermes auth add openai-codex`, then pick the model with `hermes model`. It uses your ChatGPT plan's allowance.
- **Claude:** use an Anthropic API key, billed by use. Anthropic does not let other apps offer Claude sign-in.

What Pip knows about you is kept by Hermes on your computer: its memory, your past conversations with it and the accounts you connected. The relevant parts go to the model you chose. Memories inside the ChatGPT or Claude apps stay there; Pip cannot see them.

Between conversations Pip keeps a short list of what it is following for you. Ask "what are you keeping an eye on?" to see or change it.

## Personality

In the app the agent is Pip, with a personality of its own: the same memory, tools and rules as your agent, another name and voice. Pick a temperament in the app, or tell Pip how to be and it will remember. The full text is `SOUL.md` in the plugin's data folder; rewrite it as you like. To hear your agent's usual self instead, choose "My agent" in the app.

Each Hermes profile is its own agent. A phone belongs to the one that made the link, so to connect another, ask that agent, or run `hermes -p <profile> pip connect` with the plugin installed there.

## Privacy

Messages are sealed between the phone and your computer. The relay in between sees that something passed, when, and how big it was, never what it said. The default relay is a small hobby server without promises; to run your own, change the plugin's `relay` setting.

`hermes pip status` shows the connection and `hermes pip forget` ends it.
