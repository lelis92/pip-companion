"""Pip writes first, without anyone setting up a schedule: a few quiet looks a day that usually end in silence."""
import logging, re

log = logging.getLogger(__name__)
NAME = "Pip checks in"
LOOKS = {"quiet": 1, "normal": 3, "chatty": 6}
PROMPT = """You are looking in on the user through Pip, a small face on their phone. This is a quiet check they did not ask for, so most of the time the right answer is nothing.

Look at what you know: recent conversations (search past sessions if you can), your memory, and mail, calendar or tasks if you are already connected to them. Only read. Do not send, change, buy or book anything.

Write only if one of these is true:
- something needs the user soon: a deadline, a reply they owe, a decision that blocks something
- something they were waiting for has arrived or changed
- they said they would do something or had something coming up, and now is a natural moment to ask how it went or help with it
- you have one truly useful thought that fits what they care about

Do not repeat anything you have already raised. Do not write to say that nothing happened, to be polite, or to list what you checked. If it can wait until they next talk to you, let it.

If you write: one thing, one to three short sentences, in the tone of a friend who pays attention. Start with the thing itself. Use pip_card, if you have it, when a decision or a date is easier to take in as a card, and then answer [SILENT] so it is not said twice.

If there is nothing worth it, answer exactly [SILENT]."""
LEVEL = {"quiet": "They asked you to be quiet: write only about something that must be dealt with today or tomorrow.", "normal": "",
         "chatty": "They asked you to be chatty: a small thought, a question about their day or a friendly nudge is welcome too, as long as it is real and specific. Still no filler."}
HELLO = ("(Pip just connected on my phone. Say hello in your own voice, in two or three short sentences. If you know me, mention one real thing you could keep an eye on for me; "
         "if you don't, ask me one easy question. Tell me I can just say things like \"remind me on Friday\". Do not use tools.)")
WRAP = re.compile(r"^Cronjob Response: .*?\n\(job_id: [^)]*\)\n-+\n+(.*?)(?:\n+To stop or manage this job.*)?$", re.S)


def times(p: dict) -> str:
    """Spread the looks over the hours the user is reachable, never inside the quiet ones."""
    begin, end = (p["to"], p["from"]) if p["quiet"] and p["from"] != p["to"] else (8, 22)
    awake = (end - begin) % 24; n = min(LOOKS[p["reach"]], awake)
    first, last = min(1, awake - 1), max(awake - 3, min(1, awake - 1))
    at = {first} if n == 1 else {first + round(i * (last - first) / (n - 1)) for i in range(n)}
    return f"10 {','.join(str(h) for h in sorted((begin + a) % 24 for a in at))} * * *"


def start(p: dict, soul: str = "") -> None:
    """Create the check-in, or bring it in line with the user's settings. One they paused stays paused."""
    try:
        from cron.jobs import update_job
        from cron.plugin_api import ensure_named_job
        prompt = "\n\n".join(x for x in (soul, PROMPT, LEVEL[p["reach"]]) if x); when = times(p)
        job = ensure_named_job(NAME, prompt=prompt, schedule=when, deliver="pip")
        if job.get("prompt") != prompt or job.get("schedule_display") != when:
            update_job(job["id"], {"prompt": prompt, "schedule": when})
    except Exception:
        log.warning("Pip: could not set up the check-in", exc_info=True)


def stop() -> None:
    try:
        from cron.jobs import load_jobs, remove_job
        for job in load_jobs():
            if job.get("name") == NAME:
                remove_job(job["id"])
    except Exception:
        log.warning("Pip: could not remove the check-in", exc_info=True)


def unwrap(text: str) -> str:
    """Scheduled messages come with a technical header and footer. Between friends, no."""
    m = WRAP.match(text.strip())
    return m.group(1).strip() if m else text
