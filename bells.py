"""Reminders that live on the phone: it rings or writes on time by itself, also when this computer is off."""
import time, uuid
from datetime import datetime, timedelta
from . import relay

HOWS, REPEATS = ("write", "ring", "both"), ("none", "daily", "weekdays", "weekly")
APP = 13  # the first app version that keeps reminders
OLD = "Not set: the Pip app on the phone is too old to keep reminders itself. Plan it on this side instead, and mention that updating Pip makes it ring as well."


def standing(store) -> list[dict]:
    """What the phone last said it is keeping."""
    return (store._read("alarms.json") or {}).get("items", [])


def heard(store, items) -> None:
    """The phone's own list, which counts for more than what was asked of it."""
    keep = [{"id": str(i["id"])[:40], "at": int(i["at"]), "text": str(i["text"])[:300], "ring": bool(i.get("ring")), "write": bool(i.get("write")), "repeat": str(i.get("repeat", "none"))} for i in items[:200] if isinstance(i, dict)]
    store._write("alarms.json", {"items": keep})


def _words(i: dict) -> str:
    how = "rings and writes" if i["ring"] and i["write"] else "rings" if i["ring"] else "writes"
    return f"{i['id']}: {datetime.fromtimestamp(i['at'] / 1000):%A %d %B %Y, %H:%M}, {how}{'' if i['repeat'] == 'none' else ', ' + i['repeat']}: {i['text']}"


def remind(store, action: str, text: str = "", at: str = "", in_minutes: float = 0, how: str = "", repeat: str = "none", id: str = "", patience: float = 8) -> str:
    if not store.device():
        return "Not set: no phone is connected to Pip."
    if store.app() < APP:
        return OLD
    if action == "list":
        return "\n".join(map(_words, standing(store))) or "No reminders are standing on the phone."
    if action == "cancel":
        hit = next((i for i in standing(store) if i["id"] == id), None)
        if not hit:
            return "There is no such reminder. Use list to see their ids."
        relay.send(store, {"k": "alarm", "do": "drop", "id": id}, push=True)
        return "Cancelled." if _until(lambda: all(i["id"] != id for i in standing(store)), patience) else "The phone has been told, but has not confirmed yet. If it is offline it may still go off."
    old = next((i for i in standing(store) if i["id"] == id), None) if id else None
    if id and not old:
        return "There is no such reminder. Use list to see their ids."
    now = datetime.now().astimezone()
    try:
        when = now + timedelta(minutes=in_minutes) if in_minutes > 0 else datetime.fromisoformat(at).astimezone() if at else datetime.fromtimestamp(old["at"] / 1000).astimezone() if old else None
    except (ValueError, OverflowError):
        return "Not set: at must be a local ISO time, like 2027-01-14T09:00."
    if not when:
        return "Not set: say when, with in_minutes or at."
    if when <= now:
        return f"Not set: that time has passed. It is {now:%Y-%m-%dT%H:%M} now."
    text = " ".join(text.split())[:300] or (old or {}).get("text", "")
    if not text:
        return "Not set: say what the reminder is for."
    if repeat not in REPEATS:
        return "Not set: repeat is none, daily, weekdays or weekly."
    usual = (store._read("bell.json") or {}).get("how")
    if how in HOWS:
        store._write("bell.json", {"how": how})
    timer = not old and not at and 0 < in_minutes <= 180  # "tell me when seven minutes are up": a message alone is easy to miss
    chosen = how if how in HOWS else "both" if timer else ("both" if old["ring"] and old["write"] else "ring" if old["ring"] else "write") if old else usual or "write"
    item = {"id": id or uuid.uuid4().hex[:8], "at": int(when.timestamp() * 1000), "text": text, "ring": chosen != "write", "write": chosen != "ring", "repeat": repeat}
    relay.send(store, {"k": "alarm", "do": "set"} | item, push=True)
    sure = _until(lambda: any(i["id"] == item["id"] and i["at"] == item["at"] for i in standing(store)), patience)
    out = [("It stands on the phone. " if sure else "Sent, but the phone has not confirmed it yet; it may be offline. Say so, and do not claim it is set. ") + _words(item)]
    if not (how in HOWS or usual or old or timer):
        out.append(f"They have never said how they like to be reminded. It is safely set as a message; now ask in one short question whether you should ring like an alarm, write, or both, and call this again with id {item['id']} and their answer. It is remembered from then on.")
    return "\n".join(out)


def _until(done, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while not done():
        if time.monotonic() > end:
            return False
        time.sleep(.4)
    return True


GUIDE = """Set, list or cancel a reminder on the user's phone. The phone keeps it and goes off on time, even when this computer is off. Use it whenever they ask to be reminded or woken, instead of a scheduled job. Use a scheduled job only when something has to be looked up or done at that moment. text is what Pip shows then, in Pip's own words, short and specific. Give in_minutes for "in half an hour", "a timer for ten minutes" or "tell me when seven minutes have passed"; those ring by themselves, so leave how out, and never wait or watch the clock yourself. Otherwise give at as a local ISO time; for something vague like "later tonight" pick a sensible time and say which. how is ring (an alarm that keeps ringing), write (a message) or both; leave it out unless they said so, and the usual one is used. repeat is none, daily, weekdays or weekly. To change one, use set with its id."""
