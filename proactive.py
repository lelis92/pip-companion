"""Pip writes first, without anyone setting up a schedule: a few quiet looks a day that usually end in silence."""
import logging, re

log = logging.getLogger(__name__)
NAME = "Pip checks in"
TIMES = "10 9,13,18 * * *"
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
HELLO = ("(Pip just connected on my phone. Say hello in your own voice, in two or three short sentences. If you know me, mention one real thing you could keep an eye on for me; "
         "if you don't, ask me one easy question. Tell me I can just say things like \"remind me on Friday\". Do not use tools.)")
WRAP = re.compile(r"^Cronjob Response: .*?\n\(job_id: [^)]*\)\n-+\n+(.*?)(?:\n+To stop or manage this job.*)?$", re.S)


def start() -> None:
    """Create the check-in once. A job the user changed or paused is left as it is."""
    try:
        from cron.plugin_api import ensure_named_job
        ensure_named_job(NAME, prompt=PROMPT, schedule=TIMES, deliver="pip")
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
