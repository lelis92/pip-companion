"""What Hermes says about itself, in Pip's words or not at all. The agent hears the original, so that it can explain when asked.

Only messages that are recognised are touched. Anything else, above all the agent's own answers, goes through as it is."""
import re

HUSH, SAY, NOTES = "hush", "say", "notes"
# Hermes begins its own lines with a sign. Without one it is an answer; with one, the words still have to fit
SIGN = r"^\s*[^\w\s\"'`(\[*#>\-/.,:;!?¿¡]+\s*(?:\*\*)?"


def _p(*lines: str) -> re.Pattern:
    return re.compile(SIGN + "(?:" + "|".join(lines) + ")", re.I)


NOTE = _p(r"Self-improvement review: .*(?:staged for your approval|/memory pending)")
# housekeeping: he keeps it to himself
QUIET = _p(
    r"Self-improvement review:", r"Memory updated", r"Skill ['\"].+['\"] (?:created|updated|improved|patched)", r"First-time tip", r"Working \W+ \d+ min", r"Still starting this turn", r"Still waiting for the other Hermes process",
    r"Compress(?:ed|ing) (?:~?[\d,]+|context)", r"(?:Pre-API|Preflight) compression", r"Compacting context", r"Resumed after \d+s idle", r"Context (?:too large|reduced|length exceeded)", r"Compression (?:refused|skipped|already)", r"Request payload too large", r"Output cap too large", r"Configured compression model",
    r"Empty(?:/malformed)? response", r"Thinking-only response", r"Stream interrupted", r"Model (?:repeated|signaled|returned empty|returning empty|is repeatedly|fallback|produced reasoning)", r"model (?:stuck|returned) ", r"Max retries \(\d+\) (?:exhausted|for invalid)", r"Switched to fallback", r"Provider (?:fallback|stream returned)", r"Primary model restored", r"Retry (?:recovered|resolved|succeeded)",
    r"Codex (?:soft failure|stream)", r"No (?:first stream event|response from provider|events from)", r"Encrypted reasoning replay", r"Stripped invalid", r"Surrogate encoding", r"System encoding", r"Repaired non-ASCII", r"API key contained", r"Detected stale connections", r"loading .+ into memory", r"Response still streaming", r"Provider temporarily unavailable", r"Context file .+ TRUNCATED", r"Estimated cost of these",
    r"Steered into", r"Redirected current run", r"Interrupting current task", r"Queued for the next turn", r"Subagent working", r"Gateway (?:online|restarted)", r"Draining \d+", r"Restarting gateway", r"No home channel is set", r"Commands? approved", r"Allowed\. The agent", r"Reached maximum iterations", r"Codex .+ caps context")
WORDS = (
    (_p(r"(?:The AI model service is rate-limiting|The AI model service's usage limit)"), "Oof, I've used up my thinking for now. Give me a little while and ask me again?"),
    (_p(r"(?:Sign-in to the AI model service failed|I couldn't connect to the AI model service|This chat can't use the API key|.+ needs you to sign in again)", r"This gateway's Nous Portal sign-in expires"), "I need you for something: the computer has to be signed in to my AI again before I can think. Could you do that there?"),
    (_p(r"(?:The connection to the AI model service was interrupted|The AI model service (?:isn't reachable|kept failing)|Hermes could not reach the AI|The model provider didn't answer|Automatic recovery|Could not open a stream)"), "I can't reach my thinking bit right now. Will you try me again in a moment?"),
    (_p(r"The AI model service rejected this request", r"The model declined to respond"), "I couldn't answer that one the way you asked it. Could you put it another way?"),
    (_p(r"(?:This conversation has grown too long|The conversation is too long|Payload too large and cannot|This message alone exceeds|Context window full|Max compression attempts)", r"Session auto-reset", r"Shortening the conversation history"), "Our chat got too long for me to hold all at once. Shall we start fresh? Send /new, and I'll still know what I've noted about you."),
    (_p(r"(?:Something went wrong and I couldn't finish|I had to stop before finishing|Processing completed but no response|The model returned only a silence|No visible answer was produced|Thinking Budget Exhausted|Response Stopped|Model returned no content|Turn aborted|This turn stopped making progress|Turn setup stalled|Iteration budget exhausted)"), "Oops, I got tangled up and lost my answer. Could you ask me again?"),
    (_p(r"(?:Your message was(?:n't processed| interrupted)|Another (?:turn|Hermes process) (?:is still running|kept this session)|Conversation history is still being compressed|This agent is draining|Gateway is .+ not accepting)"), "I missed that one, sorry! Could you send it again in a moment?"),
    (_p(r"I seem to be stuck", r"Agent inactive for"), "I think I'm a bit stuck on this. You can wait a little longer, or tell me to stop."),
    (_p(r"Hermes is (?:shutting down|restarting)"), "The computer is having a quick restart. Give me a nudge afterwards and I'll pick up where we were."),
    (_p(r"Hermes is (?:already )?paused", r"Paused.*New cron"), "I'm on pause at the computer, so new things have to wait until that's switched back on."),
    (_p(r"(?:Force-)?Stopped\."), "Okay, I stopped."),
    (_p(r"Approval (?:timed out|expired)", r"This prompt expired", r"Command denied \(approval was stale"), "I waited for your yes and it ran out, so I didn't do it. Still want it? Just ask me again."),
    (_p(r"Commands? denied", r"Declined: nothing was saved"), "Okay, I won't."),
    (_p(r"Subagent (?:timed out|failed)", r"Background task failed", r"Your background task"), "A bit of help I'd asked for didn't work out. Ask me if you want to know more."),
    (_p(r"Scheduled job '.+' was cut short"), "Something I'd planned got cut short because the computer restarted. I'll do it next time."),
    (_p(r"Couldn't deliver the .+ attachment", r"Message delivery failed"), "I had something for you, but it wouldn't go through. Ask me for it again?"),
    (_p(r"(?:Session (?:storage|database)|This session's history|I can't read this conversation's history|Cron store .+ not writable)"), "My memory of our chat is acting up on the computer. Someone should have a look there. Ask me what happened and I'll explain."),
    (_p(r"(?:Session reset|New session started)"), "Fresh start! What shall we do?"),
)
ASK = "I have some ideas for tidying up my notes about you. Nothing changes unless you say yes. Want to go through them together?"


def said(text: str) -> tuple[str, str] | None:
    """How to handle a message of Hermes itself: keep it quiet, say it differently, or ask about his notes. None if it is not one of those."""
    if len(text) > 3000:
        return None
    first = text.strip().split("\n\n")[0]
    if NOTE.match(" ".join(text.split())):
        return NOTES, ASK
    if QUIET.match(first):
        return HUSH, ""
    return next(((SAY, words) for pattern, words in WORDS if pattern.match(first)), None)


def told(notes: list[str]) -> str:
    """For the agent: what its own computer reported since the last message."""
    if not notes:
        return ""
    return ("Since the last message your own system reported the following. The user did not see this wording, only a plain sentence from you, or nothing. "
            "Do not bring it up yourself. If they ask what happened or want to go through your notes, explain it simply, without system terms or commands. "
            "Suggested changes to your notes wait as JSON files in the folder pending/memory of the Hermes home; read them, leave out what is outdated or double, say in plain words what would change, "
            "and only after their yes make the change with your memory tool.\n" + "\n".join("- " + " ".join(n.split())[:400] for n in notes))


def trouble(error: str) -> str:
    """A failed answer, by what the person can do about it."""
    e = error.lower()
    if re.search(r"usage limit|rate.?limit|quota|429|too many requests", e):
        return WORDS[0][1]
    if re.search(r"log ?in|sign ?in|unauthori|401|403|auth|token (?:has )?expired", e):
        return WORDS[1][1]
    if re.search(r"context (?:window|length)|too long|too large", e):
        return "Our chat got too long for me to hold all at once. Could you ask me that again, a bit shorter?"
    if re.search(r"network|connect|timed? ?out|unreachable|stream|50[0-4]|overloaded|unavailable", e):
        return WORDS[2][1]
    return "Oops, I got tangled up and lost my answer. Could you ask me again?"
