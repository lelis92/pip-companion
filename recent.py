"""The end of the latest conversations, with who said what and when, so a check-in starts from what is true now and not from a search hit."""
import json, re, sqlite3, time
from pathlib import Path

MACHINE = re.compile(r"\[Internal notification|\[IMPORTANT: |\[ASYNC DELEGATION|\(Pip just connected on my phone|\[Image attached at:|\[This message came from", re.I)
QUOTE = re.compile(r'^\s*\[Replying to: ".*?"\]\s*', re.S)
SKIP = ("cron", "subagent", "oneshot", "tool", "kanban")


def _text(raw) -> str:
    s = raw or ""
    if s.startswith("\0json:") or (s[:1] == "[" and '"type"' in s[:200]):
        try:
            s = " ".join(p.get("text", "") for p in json.loads(s.removeprefix("\0json:")) if isinstance(p, dict))
        except (ValueError, TypeError):
            pass
    s = QUOTE.sub("", s)  # the agent's own words, quoted back
    s = MACHINE.split(s.removeprefix("[User message]"), maxsplit=1)[0]  # what a program added is not something they said
    return " ".join(" ".join(x for x in s.splitlines() if not x.startswith("MEDIA:")).split())


def _clip(s: str, n: int) -> str:
    return s if len(s) <= n else s[:n * 2 // 3] + " [...] " + s[-n // 3:]


def conversations(db: Path, hours: float = 36, chats: int = 4, turns: int = 5) -> str:
    """Newest chat first; inside a chat, oldest first. Working notes and tool output are left out, only what each side finally said."""
    out = []
    try:
        con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=5)
    except sqlite3.Error:
        return ""
    try:
        marks = ",".join("?" * len(SKIP))
        rows = con.execute(f"SELECT s.id, s.title, s.source, MAX(m.timestamp) t FROM sessions s JOIN messages m ON m.session_id = s.id WHERE s.source NOT IN ({marks}) "
                           "AND m.role IN ('user', 'assistant') AND m.timestamp > ? GROUP BY s.id ORDER BY t DESC LIMIT ?", (*SKIP, time.time() - hours * 3600, chats)).fetchall()
        for sid, title, source, _ in rows:
            kept, broke = [], True
            for role, content, at in con.execute("SELECT role, content, timestamp FROM messages WHERE session_id = ? AND active = 1 AND _compressed_summary = 0 "
                                                 "AND role IN ('user', 'assistant') ORDER BY id DESC LIMIT 500", (sid,)):
                s = _text(content)
                if not s or s.startswith(("[PRIOR CONTEXT", "[CONTEXT COMPACTION")):
                    broke = broke or role == "user"  # a program spoke here, so what the agent said before it was a finished answer
                    continue
                delivered = role == "user" and s.startswith("[Cron delivery")
                if delivered:
                    role, broke = "assistant", True
                if role == "assistant" and not broke:
                    continue  # only the last thing said before the user spoke again
                kept.append((role, s, at)); broke = role == "user" or delivered
                if len(kept) >= 16 or sum(k[0] == "user" for k in kept) > turns:
                    break
            if any(k[0] == "user" for k in kept):
                out.append(f"## {title or 'Untitled'} ({source})\n" + "\n".join(
                    f"{time.strftime('%a %H:%M', time.localtime(at))} {'THEY SAID' if role == 'user' else 'THE AGENT SAID'}: {_clip(s, 700 if role == 'user' else 700)}" for role, s, at in reversed(kept)))
    except sqlite3.Error:
        return ""
    finally:
        con.close()
    return "\n\n".join(out)
