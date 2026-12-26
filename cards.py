"""Tailored cards. The agent says what a card is about; this picks the picture, the layout and how it ends, and checks the rest."""
import base64, functools, json, re
from datetime import datetime
from pathlib import Path

LAYOUTS = {"ticket", "receipt", "letter", "date", "track", "choose", "list", "number", "dial", "timer", "file", "person", "note"}
MOTIONS = {"drive", "fly", "rise", "drop", "stamp", "burst", "spin", "shake"}
# kind: picture, layout, how the picture moves
KINDS = {k: tuple(v.split()) for k, v in {
    # getting around
    "train": "train ticket drive", "flight": "plane ticket fly", "bus": "bus ticket drive", "ferry": "ship ticket drive", "taxi": "car ticket drive", "bike": "bike ticket drive", "drive": "car ticket drive", "moving": "truck ticket drive", "parking": "car timer drive", "route": "map ticket drive",
    # going out and staying over
    "hotel": "hotel-bed date drop", "restaurant": "bottle-wine date drop", "concert": "music date burst", "cinema": "movie date burst", "event": "ticket date burst", "museum": "building-community date stamp", "match": "trophy date burst", "holiday": "luggage date fly",
    # money
    "purchase": "shopping-bag receipt drop", "bill": "receipt receipt stamp", "invoice": "receipt receipt fly", "subscription": "repeat receipt spin", "cancel-subscription": "scissors receipt shake", "donation": "heart receipt burst", "refund": "coins receipt rise", "transfer": "coins receipt fly", "groceries": "shopping-cart list drive", "food-order": "pizza receipt drive", "tax": "calculator receipt stamp", "budget": "wallet number rise", "savings": "coins number rise", "price": "trending-down number drop", "stock": "chart number rise", "crypto": "bitcoin number rise",
    # words
    "email": "mail letter fly", "reply": "mail letter fly", "message": "message letter fly", "post": "speaker letter fly", "comment": "comment letter fly", "review": "article letter stamp", "letter": "mailbox letter fly", "translation": "message-text letter fly", "note": "notebook note stamp", "summary": "script-text note stamp", "quote": "article letter stamp",
    # time
    "meeting": "users date stamp", "appointment": "calendar date stamp", "calendar": "calendar date stamp", "birthday": "cake date burst", "deadline": "flag timer shake", "reminder": "bell-ring timer shake", "alarm": "alarm-clock timer shake", "timer": "hourglass timer spin", "countdown": "hourglass timer spin", "routine": "repeat list spin", "doctor": "heart date stamp", "dentist": "tooth date stamp", "haircut": "scissors date stamp", "vet": "paw date stamp",
    # things on their way
    "parcel": "package track drive", "delivery": "truck track drive", "return": "undo track drive", "progress": "loader track rise", "project": "flag track rise", "job": "briefcase track rise", "application": "briefcase track fly", "repair": "tools track spin",
    # deciding
    "choice": "list-box choose stamp", "gift": "gift choose burst", "movie": "movie choose burst", "book": "book-open choose drop", "recipe": "pizza list drop", "outfit": "shirt choose drop", "music": "music choose burst", "compare": "layout-columns choose stamp", "poll": "chart-bar choose rise", "name": "edit choose stamp", "photo": "image choose drop",
    # lists
    "todo": "checklist list stamp", "shopping": "shopping-cart list drive", "packing": "luggage list drop", "plan": "clipboard list stamp", "agenda": "notes list stamp", "chores": "home list burst",
    # setting an amount
    "amount": "sliders dial rise", "tip": "coins dial rise", "guests": "users dial rise", "thermostat": "sun dial rise", "volume": "volume-2 dial rise", "rating": "star dial burst", "bid": "coins dial rise", "portion": "pizza dial rise",
    # you and the world
    "weather": "cloud-sun number drop", "rain": "umbrella number drop", "snow": "snowflake number drop", "heat": "sun number rise", "sleep": "moon number drop", "steps": "human-run number rise", "workout": "dumbbell list burst", "water": "drop number drop", "medicine": "pill timer stamp", "mood": "mood-happy choose burst", "habit": "repeat number rise", "goal": "bullseye-arrow number burst", "score": "trophy number burst", "streak": "fire number burst", "pet": "dog list burst", "plant": "leaf list rise", "battery": "battery-1 number shake", "energy": "zap number rise",
    # files and machines
    "document": "file note stamp", "sign": "edit file stamp", "contract": "script-text file stamp", "delete": "trash file drop", "backup": "save file rise", "update": "download file drop", "install": "download file drop", "publish": "external-link file fly", "deploy": "upload file rise", "code": "code file stamp", "bug": "bug file shake", "login": "login note stamp", "security": "shield note shake", "server": "server number shake", "website": "link file fly", "smart-home": "smart-home choose stamp", "lights": "lightbulb-on choose burst", "door": "door-closed choose stamp", "camera": "camera note stamp", "print": "print file drop",
    # people and good news
    "call": "phone-call person shake", "contact": "contact person stamp", "invite": "user-plus person fly", "introduction": "users person fly", "thanks": "heart letter burst", "celebrate": "trophy note burst", "win": "trophy note burst", "news": "article note drop", "idea": "lightbulb-on note burst", "question": "message note shake", "warning": "warning-box note shake", "place": "map-pin note drop",
}.items()}
STYLES = {"main", "plain", "hold", "no"}
# buttons that only say "I have seen this": a card with nothing else to press is not a question
SEEN = re.compile(r"(ok(ay)?|got it|understood|noted|thanks?( you)?|great|cool|perfect|close|dismiss|(i have |i've )?(seen|read)( it| this)?|done reading|finished reading|good to know|sounds good|alright|all right)[.! ]*", re.I)


@functools.cache
def icons() -> dict[str, str]:
    return json.loads((Path(__file__).parent / "icons.json").read_text())


def find_icon(word: str) -> str | None:
    """The closest picture for a word, or nothing."""
    w = re.sub(r"[^a-z0-9]+", "-", word.lower()).strip("-"); have = icons()
    if w in KINDS:
        return KINDS[w][0]
    for name in (w, w + "-solid", w.rstrip("s")):
        if name in have:
            return name
    close = [n for n in have if w and (n.startswith(w + "-") or f"-{w}" in n)]
    return min(close, key=len) if close else None


def draw(rows: list[str]) -> str:
    """The agent's own picture: up to 24 rows of up to 24 characters, where # or 1 is a light that is on."""
    rows = [r[:24] for r in rows[:24]]; y0, x0 = (24 - len(rows)) // 2, (24 - max(map(len, rows))) // 2; n = 0
    for y in range(24):
        for x in range(24):
            r = rows[y - y0] if 0 <= y - y0 < len(rows) else ""
            n = n << 1 | (0 <= x - x0 < len(r) and r[x - x0] in "#1")
    return base64.b64encode(n.to_bytes(72, "big")).decode()


def text(v: object, n: int = 200) -> str:
    return str(v).strip()[:n] if v is not None else ""


def build(kind: str, title: str, d: dict) -> dict:
    """Check and complete a card. Raises ValueError in words the agent can act on."""
    kind = re.sub(r"[\s_]+", "-", kind.lower().strip()); pic, layout, motion = KINDS.get(kind, (None, "note", "stamp"))
    if not text(title):
        raise ValueError("A card needs a title")
    layout = d.get("layout") or layout; motion = d.get("motion") or motion
    if layout not in LAYOUTS:
        raise ValueError(f"layout must be one of {', '.join(sorted(LAYOUTS))}")
    if motion not in MOTIONS:
        raise ValueError(f"motion must be one of {', '.join(sorted(MOTIONS))}")
    pic = (find_icon(d["icon"]) if d.get("icon") else None) or pic or find_icon(kind) or "message"
    c: dict = {"kind": kind, "layout": layout, "motion": motion, "title": text(title, 120), "art": draw(d["art"]) if d.get("art") else icons()[pic]}
    for k, n in (("subtitle", 200), ("body", 4000), ("total", 24), ("start", 40), ("end", 40), ("start_note", 40), ("end_note", 40), ("number", 14), ("unit", 24), ("until", 40), ("date", 40)):
        if d.get(k) not in (None, ""):
            c[k] = text(d[k], n)
    if d.get("rows"):
        c["rows"] = [[text(r.get("label"), 60), text(r.get("value"), 120)] for r in d["rows"][:12]]
    if d.get("items"):
        c["items"] = [{"label": text(i.get("label"), 120), "detail": text(i.get("detail"), 160), "note": text(i.get("note"), 24), "on": bool(i.get("on"))} for i in d["items"][:30]]
    if d.get("steps"):
        c["steps"] = [text(s, 60) for s in d["steps"][:8]]; c["at"] = max(0, min(int(d.get("at") or 0), len(c["steps"])))
    if d.get("trend"):
        c["trend"] = [float(x) for x in d["trend"][-60:]]
    if layout == "dial":
        lo, hi = float(d.get("low") or 0), float(d.get("high") if d.get("high") is not None else 10); step = float(d.get("step") or 1)
        if hi <= lo or step <= 0 or (hi - lo) / step > 1000:
            raise ValueError("A dial needs low below high and a sensible step")
        c |= {"low": lo, "high": hi, "step": step, "value": min(hi, max(lo, float(d.get("value") if d.get("value") is not None else lo)))}
    acts = []
    for a in (d.get("actions") or [])[:4]:
        style = a.get("style") or "plain"
        if style not in STYLES:
            raise ValueError("An action's style must be main, plain, hold or no")
        acts.append([text(a.get("label"), 40), style])
    if layout not in ("dial", "list", "choose") and all(SEEN.fullmatch(a[0]) and a[1] != "hold" for a in acts):
        acts = []  # otherwise Pip would stand there waiting for an answer nobody needs
    if not acts and layout == "dial":
        acts = [["Set it", "main"]]
    if layout == "choose" and not c.get("items"):
        raise ValueError("A choose card needs items to choose from")
    if any(not a[0] for a in acts):
        raise ValueError("Every action needs a label")
    c["actions"] = acts
    return c


def spoken(iso: str) -> str:
    """A date the way people write it; anything else is left alone."""
    try:
        d = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return f"{d:%A} {d.day} {d:%B}" + (f", {d:%H:%M}" if len(iso) > 10 else "")


def plain(c: dict) -> str:
    """The card in words: for notifications, older apps and the agent's own memory."""
    out = [c["title"], c.get("subtitle", "")]
    if c.get("start") or c.get("end"):
        out.append(f"{c.get('start', '')} to {c.get('end', '')}".strip())
    out += [spoken(c.get("date", "")), f"Until {spoken(c['until'])}" if c.get("until") else "", c.get("body", ""), f"{c['number']} {c.get('unit', '')}".strip() if c.get("number") else ""]
    if c["layout"] == "dial":
        out.append(f"Between {c['low']:g} and {c['high']:g} {c.get('unit', '')}".strip())
    out += [f"{a}: {b}" for a, b in c.get("rows", [])] + [f"- {i['label']}" + (f", {i['note']}" if i["note"] else "") for i in c.get("items", [])]
    out.append(f"Total: {c['total']}" if c.get("total") else "")
    return "\n".join(x for x in out if x)


GUIDE = f"""Show a tailored card, with its own animated picture and layout, on the user's phone in Pip. Fill in only what fits.

If they ask you to draw something, draw it yourself on your own lights: kind drawing, a short title, and art, exactly 24 rows of exactly 24 characters, # for a light that is on and . for one that is off. Think first of what makes the thing recognisable from across a room, fill the space, use solid shapes rather than thin outlines, leave eyes and gaps dark, keep it in balance, and look it over row by row before sending. Do not make an image file for that unless they ask for a photo or a detailed picture.

kind picks the picture and layout: {", ".join(KINDS)}. Any other word works too; add icon (a common object) or draw art.
Useful fields by layout. ticket: start, end, start_note, end_note, rows, total. receipt: rows, total. letter: subtitle (who to), body. date: date (ISO, like 2027-01-14T19:30), rows. track: steps, at (how many are finished). choose: items; a tap answers. list: items to tick; add an action to get the ticks back. number: number, unit, trend. dial: low, high, step, value, unit. timer: until (ISO). Any card takes subtitle, body and rows (label and value).

Actions turn the card into a question: Pip stops and waits for the answer. Give actions only when you need a decision, and let every label say what will happen when it is pressed ("Send it", "Book the 14:05", "Keep the old one"), never "Done reading", "OK" or "Got it". The button that says no names its result too: "Let it end" beside "Keep it", "Don't send it" beside "Send it", "Skip it today" beside "Taken". Use "No thanks" only for an offer, where nothing happens if they decline. Prices always carry their currency, also in an item's note. Give trend only when the course over time says something, and say in the subtitle what it covers ("Last 7 days"). A card that only tells or confirms something, such as a reminder that is now set, has no actions; its title says what it is about ("Take the pizza out") and its subtitle what will happen ("I'll ring at 12:01"), never how it works inside ("Message scheduled").
actions: up to 4, each with label and style. main is the likely choice, plain is another, no declines, hold must be pressed and held. Always use hold for spending money, sending something in the user's name, deleting or publishing. Without actions the card only informs.
layout and motion override the kind. layouts: {", ".join(sorted(LAYOUTS))}. motions: {", ".join(sorted(MOTIONS))}.
art: your own picture, up to 24 strings of up to 24 characters, # for a light that is on. Bold solid shapes read best.
Never put passwords, card numbers or codes on a card, or ask for them. Use real facts only."""
