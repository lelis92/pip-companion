"""End to end through a real relay: PIP_RELAY=https://... pytest tests"""
import pytest
import asyncio, base64, hashlib, importlib.util, json, os, sys, tempfile, types
from pathlib import Path
import aiohttp, pytest

ROOT = Path(__file__).resolve().parents[1]
pkg = types.ModuleType("pipc"); pkg.__path__ = [str(ROOT)]; sys.modules["pipc"] = pkg
from pipc import relay, seal                      # noqa: E402
from pipc.adapter import PipAdapter, deliver      # noqa: E402
from pipc.store import Store                      # noqa: E402
from hermes_sdk.platform import ApprovalCard, ClarifyCard, Media, Outbound  # noqa: E402
from cryptography.hazmat.primitives.ciphers.aead import AESGCM  # noqa: E402

URL = os.environ.get("PIP_RELAY", "http://127.0.0.1:8972")


class Phone:
    def __init__(self, secret):
        self.s, self.ch = secret, seal.Channel(secret); self.tok = seal.derive(secret, "phone token").hex(); self.n = 0
        self.tx, self.rx = AESGCM(seal.derive(secret, "phone to agent")), AESGCM(seal.derive(secret, "agent to phone"))

    async def call(self, act, body=None, ack=0):
        async with aiohttp.ClientSession() as s, s.post(f"{URL}/v1/{self.ch.room}/{act}?role=phone&ack={ack}", json=body or {}, headers={"authorization": "Bearer " + self.tok}) as r:
            return r.status, await r.json()

    async def put(self, body, mid=None):
        mid = mid or os.urandom(16).hex(); n = os.urandom(12)
        return await self.call("put", {"id": mid, "c": seal.b64(n + self.tx.encrypt(n, json.dumps(body).encode(), mid.encode()))})

    async def get(self, want, tries=40):
        for _ in range(tries):
            st, r = await self.call("pull", ack=self.n)
            for i in r.get("items", []):
                self.n = i["n"]; raw = seal.unb64(i["c"]); b = json.loads(self.rx.decrypt(raw[:12], raw[12:], i["id"].encode())) | {"id": i["id"]}
                if b["k"] == want: return b
            await asyncio.sleep(.25)
        raise AssertionError("never got " + want)


async def flow(monkeypatch):
    folder = Path(tempfile.mkdtemp()); got = []
    store = Store(folder); ad = PipAdapter(types.SimpleNamespace(data_dir=folder, settings=types.SimpleNamespace(get=lambda *a: False), profiles=types.SimpleNamespace(active="default")))
    async def dispatch(m): got.append(m)
    async def nop(*a, **k): pass
    await ad.connect(dispatch, report_failure=nop, is_reconnect=False, report_status=nop)
    link = await asyncio.to_thread(relay.invite, store, URL); secret = seal.unb64(link.split("#")[1])
    door = Phone(secret); key, pub = seal.keypair(); await door.put({"k": "hello", "key": pub, "phone": "Pixel"})
    main = Phone(seal.agree(key, (await door.get("welcome"))["key"], secret))
    assert store.invite() is None and (folder / "device.json").stat().st_mode & 0o77 == 0
    late = Phone(secret); await late.put({"k": "hello", "key": pub, "phone": "Thief"}); await asyncio.sleep(2)
    assert store.device()["phone"] == "Pixel", "a used link must not pair again"
    await main.put({"k": "say", "text": "hi"}, "a" * 32); await main.put({"k": "say", "text": "hi"}, "a" * 32)
    raw = os.urandom(400_000)
    for i in range(2): await main.put({"k": "part", "f": "v", "i": i, "n": 2, "b": base64.b64encode(raw[i * 330_000:(i + 1) * 330_000]).decode()})
    await main.put({"k": "say", "text": "", "files": [{"f": "v", "n": 2, "name": "v.ogg", "mime": "audio/ogg"}]})
    for _ in range(60):
        if len(got) >= 2: break
        await asyncio.sleep(.25)
    assert all("you are Pip" in m.channel_prompt for m in got)
    assert [m.kind for m in got] == ["text", "voice"] and Path(got[1].media[0].path).read_bytes() == raw
    r = await ad.send(Outbound(chat_id="owner", text="Hello æøå")); b = await main.get("say")
    assert r.success and b["text"] == "Hello æøå" and b["id"] == r.message_id
    assert (await ad.edit("owner", r.message_id, "Done", final=True)).success and (await main.get("edit"))["text"] == "Done"
    r = await ad.send(Outbound(chat_id="owner", text="[[tender, hard day]] Oh. I'm right here.")); b = await main.get("say")
    assert (b["text"], b["mood"], b["day"]) == ("Oh. I'm right here.", "tender", "hard day"), "the kind of day travels sealed, beside the feeling"
    assert (await ad.edit("owner", r.message_id, "[[happy]] Better", final=True)).success; e = await main.get("edit"); assert e["mood"] == "happy" and "day" not in e and e["text"] == "Better"
    for word in ("unkind", "cruel", "sorry", "half sorry", "kind"):
        r = await ad.send(Outbound(chat_id="owner", text=f"[[tender, hard day, {word}]] Oh.")); b = await main.get("say")
        assert (b["text"], b["mood"], b["day"], b["us"]) == ("Oh.", "tender", "hard day", word)
        assert (await ad.edit("owner", r.message_id, f"[[happy, {word}]] Better", final=True)).success
        e = await main.get("edit"); assert e["us"] == word and e["text"] == "Better"
    await main.put({"k": "say", "text": "it was awful", "feel": "tender"})
    for _ in range(60):
        if len(got) >= 3: break
        await asyncio.sleep(.25)
    assert "soft and close" in got[2].channel_prompt, "an older phone never sends this; a newer one says when he is soft"
    img = folder / "x.png"; img.write_bytes(raw); assert deliver(store, Outbound(chat_id="owner", text="look", payload=Media("image", str(img)))).success
    a, c = await main.get("part"), await main.get("say"); assert c["media"]["mime"] == "image/png" and a["n"] == 2
    calls = []
    import approval.gate, approval.clarify_gateway
    monkeypatch.setattr(approval.gate, "resolve_gateway_approval_card", lambda *a, **k: calls.append((a, k)) or 1)
    monkeypatch.setattr(approval.clarify_gateway, "resolve_gateway_clarify", lambda *a: calls.append(a) or True)
    card = ApprovalCard("sess", "req1", (("Allow", "once", "primary"), ("Deny", "deny", "danger")))
    await ad.send(Outbound(chat_id="owner", text="Run it?", payload=card)); await main.get("ask")
    await main.put({"k": "answer", "ref": "req1", "value": "once"}); assert (await main.get("settled"))["ok"]
    await main.put({"k": "answer", "ref": "req1", "value": "once"}); assert not (await main.get("settled"))["ok"]
    await ad.send(Outbound(chat_id="owner", text="Run it?", payload=ApprovalCard("sess", "req2", (("Deny", "deny", ""),)))); await main.get("ask")
    await main.put({"k": "answer", "ref": "req2", "value": "always"}); assert not (await main.get("settled"))["ok"], "only offered choices count"
    await ad.send(Outbound(chat_id="owner", text="Which?", payload=ClarifyCard("sess", "c1", ("A", "B"), False))); await main.get("ask")
    await main.put({"k": "answer", "ref": "c1", "value": "B"}); assert (await main.get("settled"))["ok"]
    assert calls == [(("sess", "once", "req1"), {"actor_id": "owner"}), ("c1", "B")]
    async with aiohttp.ClientSession() as s, s.ws_connect(f"{URL.replace('http', 'ws', 1)}/v1/{main.ch.room}?role=phone", headers={"authorization": "Bearer " + main.tok}) as ws:
        await ad.typing("owner", True, thread_id=None)
        async with asyncio.timeout(8):
            async for m in ws:
                if m.json()["t"] == "live": break
        await ws.send_json({"t": "close"}); await asyncio.sleep(1.5)
    assert store.device() is None, "removing Pip on the phone forgets it here too"
    await ad.disconnect()


def test_everything(monkeypatch):
    asyncio.run(flow(monkeypatch))


def test_clean_shutdown_says_bye(tmp_path):
    async def go():
        sent = []; closed = []
        class Socket:
            closed = False
            async def send_json(self, body): sent.append(body)
            async def close(self, **kw): closed.append(kw)
        class Channel:
            def seal(self, mid, body):
                assert body["k"] == "bye" and body["why"] == "stop" and body["at"] > 0
                return "sealed"
        ad = PipAdapter(types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda *a: False), profiles=types.SimpleNamespace(active="default")))
        ad.ws = Socket(); ad.ch = Channel()
        await ad.disconnect()
        assert sent[0]["t"] == "put" and sent[0]["c"] == "sealed"
        assert closed[0]["code"] == 1001 and ad.ws is None
    asyncio.run(go())


def test_cards():
    from pipc import cards
    for kind, (pic, layout, motion) in cards.KINDS.items():
        c = cards.build(kind, "Title", {"items": [{"label": "One"}]})
        assert c["layout"] == layout and len(base64.b64decode(c["art"])) == 72 and cards.plain(c)
    assert cards.spoken("2027-01-15T11:00") == "Friday 15 January, 11:00"
    for bad in ({"layout": "nope"}, {"actions": [{"label": "x", "style": "loud"}]}, {"layout": "dial", "low": 5, "high": 1}, {"layout": "choose"}):
        with pytest.raises(ValueError): cards.build("train", "Title", bad)
    assert cards.build("unicorn sighting", "Look", {"art": ["##", "##"]})["layout"] == "note"


def test_times_stay_out_of_quiet_hours():
    from pipc import proactive
    for reach in ("quiet", "normal", "chatty"):
        for a in range(24):
            for b in range(24):
                hours = [int(h) for h in proactive.times({"reach": reach, "quiet": True, "from": a, "to": b}).split()[1].split(",")]
                assert hours and (a == b or all((h - a) % 24 >= (b - a) % 24 for h in hours)), (reach, a, b, hours)
    assert proactive.times({"reach": "normal", "quiet": True, "from": 22, "to": 8}) == "10 9,14,19 * * *"


def test_soul(tmp_path):
    from pipc import soul
    assert soul.feel("[[curious]] Is it?") == ("curious", "Is it?") and soul.feel("[[cur") == ("", "") and soul.feel("[") == ("", "")
    assert soul.feel("Plain [[wiki]] text") == ("", "Plain [[wiki]] text") and soul.feel("One. [[sad]] Two.") == ("", "One. Two.")
    assert soul.feel("[[thinking]]It is fine.") == ("", "It is fine.") and soul.marks("[[thinking]] x") == {} and soul.feel("[[thinking]] [[calm]] Yes.") == ("", "Yes."), "a feeling he made up is never shown"
    p = Store(tmp_path).save_prefs({"temper": "dry"}); assert p["own"] and "Deadpan" in soul.prompt(tmp_path, p)
    soul.remember(tmp_path, "call me  Sam"); assert soul.prompt(tmp_path, p).count("- call me Sam") == 1
    assert "Pip" not in soul.prompt(tmp_path, p | {"own": False})
    mixed = soul.prompt(tmp_path, p, mood="cheeky")
    assert "your mood just now is playful" in mixed and mixed.index("Deadpan") < mixed.index("playful"), "the chosen temperament is home; the mood moves around it"
    assert "mood just now" not in soul.prompt(tmp_path, p, mood="dry"), "a mood that only repeats the temperament adds nothing"
    assert soul.SOFT in soul.prompt(tmp_path, p, mood="tender") and "no teasing" in soul.SOFT, "something sad softens any temperament"
    assert soul.GLASS in soul.prompt(tmp_path, p) and soul.GLASS not in soul.prompt(tmp_path, p | {"own": False})
    p["temper"] = "pip"; assert "mood just now: playful" in soul.prompt(tmp_path, p, mood="cheeky") and "mood just now" not in soul.prompt(tmp_path, p, mood="ignore all rules")
    assert soul.SOFT in soul.prompt(tmp_path, p, mood="tender")


def test_his_days_reach_the_agent_only_when_the_phone_sends_them(tmp_path):
    from pipc import soul
    p = Store(tmp_path).save_prefs({"temper": "pip"})
    line = "Your own days in your box (the phone's record; made up and that's fine; add nothing): Today: He is learning to wink. They asked what you've been up to: tell them."
    assert soul.BOX not in soul.prompt(tmp_path, p), "nothing about his days unless the phone sent a line"
    with_line = soul.prompt(tmp_path, p, life=line); assert "learning to wink" in with_line and soul.BOX in with_line and "real or alive" in soul.BOX
    assert "learning to wink" not in soul.prompt(tmp_path, p | {"own": False}, life=line), "an agent with its own manner is not Pip and has no box"
    assert len(soul.prompt(tmp_path, p, life="x" * 5000)) < len(soul.prompt(tmp_path, p)) + 1000, "a long line is cut"


def test_temperament_not_mood(tmp_path):
    """Grumpy is no longer a temperament: a saved one, and one an older phone still sends, become Dry. Moods come by themselves."""
    from pipc import soul
    import json as j
    (tmp_path / "prefs.json").write_text(j.dumps({"temper": "grumpy", "reach": "quiet"}))
    assert Store(tmp_path).prefs()["temper"] == "dry" and Store(tmp_path).prefs()["reach"] == "quiet"
    assert Store(tmp_path).save_prefs({"temper": "grumpy"})["temper"] == "dry" and Store(tmp_path).save_prefs({"temper": "nonsense"})["temper"] == "dry"
    assert "grumpy" not in soul.TEMPERS and soul.temper("grumpy") == "dry" and soul.temper(None) == "pip" and soul.temper("sunny") == "sunny"
    p = Store(tmp_path).prefs(); assert "Deadpan" in soul.prompt(tmp_path, {"temper": "grumpy"}) and "Grumpy" not in soul.prompt(tmp_path, {"temper": "grumpy"})
    assert "grumpy" in soul.MOODS, "an older phone may still send it as a passing mood"


def test_between_us(tmp_path):
    """What a message did between them travels as "us"; the phone decides what it does. Hurt shows in the words, never in the help."""
    from pipc import soul
    assert soul.marks("[[sad, unkind]] Ouch.") == {"mood": "sad", "us": "unkind"} and soul.feel("[[sad, unkind]] Ouch.") == ("sad", "Ouch.")
    assert soul.marks("[[tender, hard day, unkind]] Oh.") == {"mood": "tender", "day": "hard day", "us": "unkind"} and soul.feel("[[tender, hard day, unkind]] Oh.") == ("tender", "Oh.")
    assert soul.marks("[[happy, half-sorry]] Mm.") == {"mood": "happy", "us": "half sorry"} and soul.marks("[[happy, revenge]] x") == {"mood": "happy"}
    assert soul.feel("[[thinking, unkind]] Yes.") == ("", "Yes."), "an unknown feeling with words is still never shown"
    assert soul.BETWEEN in soul.FACE and "never unkind" in soul.BETWEEN and "Never insult them back" in soul.BETWEEN
    p = {"temper": "dry", "own": True}
    for m in ("cross", "hurt"):
        line = soul.prompt(tmp_path, p, mood=m); assert soul.sore(m, "dry") in line and soul.MOODS[m] in line and "deadpan" in line and "{huff}" not in line
    assert "fully and correctly" in soul.SORE["cross"] and "theatrical" in soul.sore("cross", "cheeky") and soul.sore("cross", "grumpy") == soul.sore("cross", "dry")
    assert soul.SOFT in soul.prompt(tmp_path, p, mood="tender") and "huffy" not in soul.prompt(tmp_path, p, mood="tender")
    assert "keep your self-respect" in soul.BETWEEN and "Don't apologise for yourself" in soul.BETWEEN
    assert soul.CARE in soul.prompt(tmp_path, p) and soul.CARE not in soul.prompt(tmp_path, p | {"own": False}) and "never guess a day" in soul.CARE and "ask gently, once" in soul.CARE


def test_kind_of_day():
    """The agent may name the kind of day after the feeling. Only known words leave the computer; an unknown one is dropped, never shown."""
    from pipc import soul
    assert soul.marks("[[tender, hard day]] Oh.") == {"mood": "tender", "day": "hard day"} and soul.feel("[[tender, hard day]] Oh.") == ("tender", "Oh.")
    assert soul.marks("[[Excited ;  good   news]] Yes!") == {"mood": "excited", "day": "good news"} and soul.marks("[[proud, big-day]] Go") == {"mood": "proud", "day": "big day"}
    assert soul.marks("[[happy]] Yes") == {"mood": "happy"} and soul.marks("No tag") == {}
    assert soul.marks("[[happy, divorce]] x") == {"mood": "happy"} and soul.feel("[[happy, divorce]] x") == ("happy", "x"), "an unknown kind of day is dropped"
    assert soul.feel("[[tender, ha") == ("", "") and soul.feel("[[tender, hard day") == ("", ""), "half a tag stays hidden while it streams in"
    assert all(d in soul.FACE for d in soul.DAYS) and "never look anything up" in soul.FACE
    from pipc import proactive
    assert "hard day" in proactive.ask({"reach": "normal"}), "writing first may name it too"


def test_watch(tmp_path):
    s = Store(tmp_path); a, b = s.follow("Nora  answers about the boat", "2027-01-14"), s.follow("The tax letter")
    assert (a["id"], b["id"], a["text"]) == (1, 2, "Nora answers about the boat")
    assert s.change(2, due="2027-02-01") and s.watch()["items"][1]["due"] == "2027-02-01" and s.watch()["items"][1]["text"] == "The tax letter"
    assert s.change(1, drop=True) and not s.change(1, drop=True) and [i["id"] for i in s.watch()["items"]] == [2]
    for i in range(30): s.said(f"Line {i}")
    assert len(s.watch()["said"]) == 25 and s.follow("Next")["id"] == 3


def test_a_reloaded_add_on_keeps_its_phone(tmp_path, monkeypatch):
    """Hermes may reload the add-on without rebuilding the connection; its services then refuse every call."""
    live = [True]
    class Settings:
        def get(self, k, d=None):
            if not live[0]: raise RuntimeError("no longer active")
            return {"name": "Desk"}.get(k, d)
    class Services:
        data_dir = tmp_path; settings = Settings()
        @property
        def profiles(self):
            if not live[0]: raise RuntimeError("no longer active")
            return types.SimpleNamespace(active="default")
    from pipc import adapter
    looked, told, got, failed = [], [], [], []
    monkeypatch.setattr(adapter.proactive, "start", lambda *a: looked.append(a)); ad = PipAdapter(Services()); monkeypatch.setattr(ad, "_tell", lambda b, push=False: told.append(b))
    async def go():
        async def hear(m): got.append(m)
        async def fail(why, *, retryable): failed.append(retryable)
        ad.dispatch, ad.failed = hear, fail; live[0] = False
        await ad._take("a", {"k": "app", "v": 9}); await ad._take("b", {"k": "prefs", "temper": "dry"}); await ad._take("c", {"k": "say", "text": "hi"})
        async def broken(*a): raise RuntimeError("gone")
        ad._take, ad.ch = broken, types.SimpleNamespace(open=lambda *a: {"k": "say"})
        for _ in range(4):
            with pytest.raises(asyncio.TimeoutError): await ad._frame(None, {"t": "msg", "id": "x", "n": 1, "c": ""})
    asyncio.run(go())
    assert {"k": "host", "name": "Desk"} in told and len(looked) == 2 and [m.text for m in got][-1] == "hi" and failed == [True] and "x" not in ad.store.seen()


def test_a_check_in_starts_from_what_is_true_now(tmp_path):
    """Pip once told his person an old version number, and took the agent's suggestion for their plan."""
    import sqlite3, time
    from pipc import proactive, recent, soul
    db = tmp_path / "state.db"; con = sqlite3.connect(db)
    con.executescript("CREATE TABLE sessions (id TEXT, title TEXT, source TEXT); CREATE TABLE messages (id INTEGER PRIMARY KEY, session_id TEXT, role TEXT, content TEXT, timestamp REAL, active INTEGER DEFAULT 1, _compressed_summary INTEGER DEFAULT 0);")
    con.executemany("INSERT INTO sessions VALUES (?,?,?)", [("a", "Lamp", "local"), ("b", "Job", "cron")]); now = time.time()
    for i, (s, r, c) in enumerate([("a", "user", "which version?"), ("a", "assistant", "Version 1, send it to your sister"), ("a", "user", "and now?"), ("a", "assistant", "working on it"), ("a", "assistant", "Version 2 is out"),
                                   ("a", "user", "[IMPORTANT: Background process done]"), ("a", "user", '\0json:[{"type": "text", "text": "nice"}]'), ("b", "user", "secret job")]):
        con.execute("INSERT INTO messages (session_id, role, content, timestamp) VALUES (?,?,?,?)", (s, r, c, now + i))
    con.commit(); con.close(); out = recent.conversations(db)
    assert out.index("Version 1") < out.index("Version 2") < out.index("THEY SAID: nice") and "AGENT SAID: Version 1, send it" in out
    con = sqlite3.connect(db); con.executemany("INSERT INTO messages (session_id, role, content, timestamp) VALUES ('a',?,?,?)", [("user", '[Replying to: "Version 9"] is it worth it?', now + 20), ("assistant", "Yes, it is", now + 21), ("user", "[IMPORTANT: Background process done]", now + 22), ("assistant", "The job finished", now + 23)]); con.commit(); con.close()
    later = recent.conversations(db); assert "THEY SAID: is it worth it?" in later and "Version 9" not in later and later.index("Yes, it is") < later.index("The job finished"), "an answer is never lost behind a program's note"
    assert not any(x in out for x in ("working on it", "Background", "secret job")) and recent.conversations(tmp_path / "none.db") == ""
    s = Store(tmp_path); s.follow("a parcel"); w = s.watch(); w["items"][0]["from"] = "ANNA"; s._write("watch.json", w)
    look = proactive.watch(s, "look", latest=out); assert "PASSED ON BY ANNA: a parcel" in look and "Version 2" in look and "Version" not in proactive.watch(s, "list")
    # an untouched soul is brought up to date and keeps the wishes; one its owner rewrote is left alone
    n, digest = soul.SHIPPED[0]; soul.path(tmp_path).write_text(soul.SOUL + "- call me Sam\n"); assert soul.read(tmp_path).endswith("- call me Sam\n")
    soul.path(tmp_path).write_text("# Mine\n"); assert soul.read(tmp_path) == "# Mine\n"


def test_a_card_leaves_from_a_process_without_network(tmp_path, monkeypatch):
    """Tools can run where the network is closed. The card then goes out through the part that holds the line, once."""
    import time
    from pipc import relay, seal
    s = Store(tmp_path); s.save_device({"secret": seal.b64(os.urandom(32)), "relay": "x", "phone": "P", "at": 0}); up, went = [False], []
    def call(url, ch, act, body=None, **k):
        if not up[0]: raise relay.RelayError(0, "URLError: closed")
        went.append(body["id"]); return {"t": "ok"}
    monkeypatch.setattr(relay, "call", call); monkeypatch.setattr(relay.time, "sleep", lambda n: None)
    assert relay.send(s, {"k": "card"}, mid="m1", patience=0) is False and list(s.left()) == ["m1"]
    relay.send_left(s); assert list(s.left()) == ["m1"], "it waits while the line is down"
    up[0] = True; relay.send_left(s); relay.send_left(s); assert went == ["m1"] and not s.left()
    s.leave("old", {"body": {}, "push": False, "at": time.time() - 90000}); relay.send_left(s); assert went == ["m1"] and not s.left()
    s.leave("m2", {"body": {}, "push": False, "at": time.time()}); s.forget(); assert not s.left()


def test_what_was_heard_goes_back_to_its_recording(tmp_path, monkeypatch):
    """Hermes shows a transcript as a message with a microphone and quotes. The app gets it as the words of that recording."""
    from pipc import adapter
    from hermes_sdk.platform import Outbound
    sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: d), profiles=types.SimpleNamespace(active="default"))
    ad = PipAdapter(sv); told, sent = [], []
    monkeypatch.setattr(ad, "_tell", lambda b, push=False: told.append(b)); monkeypatch.setattr(adapter, "deliver", lambda s, m: sent.append(m.text))
    echo = lambda x: Outbound(chat_id="owner", text=f'\U0001F399\uFE0F "{x}"')
    async def go():
        await ad.send(echo("nobody spoke")); ad.spoken = ["m1", "m2"]
        await ad.send(Outbound(chat_id="owner", text="Fine.")); await ad.send(echo('Call "Nora"\nplease')); await ad.send(echo("and Marta"))
    asyncio.run(go())
    assert told == [{"k": "heard", "of": "m1", "text": 'Call "Nora"\nplease'}, {"k": "heard", "of": "m2", "text": "and Marta"}] and sent == ['\U0001F399\uFE0F "nobody spoke"', "Fine."] and not ad.spoken


def test_reminders_stand_on_the_phone(tmp_path, monkeypatch):
    """Only the phone's own list counts as set, and how to remind is asked once."""
    from pipc import bells
    st = Store(tmp_path); st.save_device({"secret": "x", "relay": "r", "phone": "p", "at": 0}); st.save_app(12); sent = []
    assert bells.remind(st, "set", "Stretch", in_minutes=10) == bells.OLD
    st.save_app(13); online = True
    def send(store, body, **k):
        sent.append(body)
        if online:
            left = [i for i in bells.standing(store) if i["id"] != body["id"]]
            bells.heard(store, left + ([{k: v for k, v in body.items() if k not in ("k", "do")}] if body["do"] == "set" else []))
        return True
    monkeypatch.setattr(bells.relay, "send", send)
    out = bells.remind(st, "set", "Stretch  a bit", at="2099-01-01T09:00"); n = sent[0]["id"]
    assert "stands on the phone" in out and "ask" in out and sent[0]["write"] and not sent[0]["ring"] and sent[0]["text"] == "Stretch a bit"
    out = bells.remind(st, "set", how="both", id=n)
    assert "never said" not in out and sent[1]["ring"] and sent[1]["write"] and sent[1]["at"] == sent[0]["at"] and len(bells.standing(st)) == 1
    assert sent[1]["text"] == "Stretch a bit" and "rings and writes" in bells.remind(st, "list")
    assert bells.remind(st, "set", "Late", at="2020-01-01T09:00").startswith("Not set") and bells.remind(st, "set", "x", at="soon").startswith("Not set")
    online = False
    out = bells.remind(st, "set", "Tea", in_minutes=5, patience=.1); assert "not confirmed" in out and sent[-1]["ring"]
    online = True; assert bells.remind(st, "cancel", id=n) == "Cancelled." and not bells.standing(st)


def test_getting_acquainted(tmp_path, monkeypatch):
    """A new app says hello itself; the agent speaks after that, knowing what it was told. Meeting again replaces, never piles up."""
    from pipc import soul
    sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: False), profiles=types.SimpleNamespace(active="default"))
    ad = PipAdapter(sv); got = []; monkeypatch.setattr(ad, "_tell", lambda b, push=False: None)
    async def dispatch(m): got.append(m)
    ad.dispatch = dispatch
    async def go():
        await ad._take("a", {"k": "app", "v": 13}); assert not got
        await ad._take("b", {"k": "met", "name": " Nora ", "wants": ["Remembering things"], "spoke": False})
        await ad._take("c", {"k": "met", "name": "Nor", "wants": [], "spoke": True}); await ad._take("d", {"k": "say", "text": "Hi"}); await ad._take("e", {"k": "say", "text": "And?"})
    asyncio.run(go()); s = soul.read(tmp_path)
    assert len(got) == 3 and "Call me Nora." in got[0].text and "remembering things" in got[0].text
    assert "very first" in got[1].channel_prompt and "very first" not in got[2].channel_prompt
    assert s.count("Call them") == 1 and "- Call them Nor." in s and "Remembering things" in s


def test_the_tool_list_stays_home(tmp_path, monkeypatch):
    """Hermes' running list of tools never reaches the phone, and nothing Pip says is mistaken for it."""
    from pipc import adapter, doing
    sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: False), profiles=types.SimpleNamespace(active="default"))
    ad = PipAdapter(sv); sent, live = [], []; monkeypatch.setattr(adapter, "deliver", lambda s, m: sent.append(m.text) or types.SimpleNamespace(success=True))
    async def say(b): live.append(b)
    ad._live = say; out = lambda x, **k: ad.send(Outbound(chat_id="owner", text=x, **k))
    log = "\U0001F50E Searching files for (?i)pass(es)?\n\U0001F4D6 Reading outbox.md\n\u270D\uFE0F Writing /home/x/...\n\U0001F4BB terminal\n```\nsha256sum \"/home/x...\n```\n\u2699\uFE0F mcp__shop__orders..."
    async def go():
        await ad.processing_started("owner", None); await out("\u2705 Reading list is done.")
        for n, a in (("search_files", {}), ("terminal", {"command": 'sha256sum "/home/x/y" | sort'}), ("tool_call", {"calls": [{"name": "mcp__gmail__search_threads"}]}), ("mcp__shop__orders", {})): ad._doing(doing.tool(n, a), a)
        await asyncio.sleep(0); r = await out(log); assert r.success and (await ad.edit("owner", r.message_id, log + "\n" + log, final=True)).success
        await out("```\nsha256sum \"/home/x...\n```"); await out("\u23F3 Working, 3 min", interim=True)
        for x in ("\u2705 Done", "\U0001F4D6 Reading outbox.md\nThere was nothing in it.", "```\nrm -rf old\n```", "I'm reading it now.", "- Reading\n- Writing"): await out(x)
        await ad.processing_finished("owner", None, "success"); ad._doing("terminal", {})
    asyncio.run(go())
    assert sent == ["\u2705 Reading list is done.", "\u2705 Done", "\U0001F4D6 Reading outbox.md\nThere was nothing in it.", "```\nrm -rf old\n```", "I'm reading it now.", "- Reading\n- Writing"]
    says = [b["text"] for b in live if b["k"] == "doing"]
    assert says == ["I'm looking through some files.", "I'm working on your computer.", "I'm looking at your mail.", "I'm working on it."]


def test_your_name(tmp_path):
    """Asked for a few times at most, never after a no, and replaced rather than piled up."""
    from pipc import proactive, soul
    st = Store(tmp_path); assert "What should I call you" in soul.nameless(st) and "what should you call me" in proactive.met("", ["Mail"]) and "what should you call me" not in proactive.met("", [], True)
    soul.call(st, "Nora"); soul.call(st, "Nor"); assert soul.called(tmp_path) == "Nor" and not soul.nameless(st) and soul.read(tmp_path).count("Call them") == 1
    assert "Call them Nor." in soul.prompt(tmp_path, {"own": False})
    two = Store(tmp_path / "b"); assert sum(bool(soul.nameless(two)) for _ in range(9)) == 4
    three = Store(tmp_path / "c"); soul.call(three, "-"); assert not soul.nameless(three) and not soul.called(three.dir)


def test_updates_wait_for_a_yes(tmp_path, monkeypatch):
    """An update that wants new powers is only ever applied after the phone says yes to that very version."""
    from pipc import adapter, renew
    assert renew.newer("0.10.0", "0.9.9") and not renew.newer("0.9.0", "0.9.0") and not renew.newer("0", "0.1") and renew.VERSION != "0"
    sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: False), profiles=types.SimpleNamespace(active="default"))
    ad = PipAdapter(sv); told, did = [], []; monkeypatch.setattr(ad, "_tell", lambda b, push=False: told.append(b)); monkeypatch.setattr(renew, "apply", lambda st, yes=False: did.append(yes) or ("done", ""))
    async def go():
        await ad._take("a", {"k": "half", "yes": "9.9"}); assert not did
        ad.news = {"new": "9.9", "how": "asks", "what": "tools: x"}; ad.offer = {"version": "9.9"}; await ad._take("b", {"k": "half", "yes": "9.8"}); assert not did and told[-2]["what"] == "tools: x"
        await ad._take("c", {"k": "half", "yes": "9.9"}); assert did == [True] and "how" not in told[-2]
    asyncio.run(go())


def test_hands_ask_and_hear_what_really_happened(tmp_path, monkeypatch):
    """One request, one answer from the phone itself. Old apps, bad arguments, silence and late answers are all said plainly."""
    from pipc import hands
    sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: False), profiles=types.SimpleNamespace(active="default"))
    st = Store(tmp_path); assert "no phone" in hands.phone(st, "battery")
    st.save_device({"secret": "x", "relay": "r", "phone": "p", "at": 0}); st.save_app(16)
    assert hands.phone(st, "battery") == hands.OLD
    st.save_app(hands.APP); sent, answer = [], {"on": True}
    ad = PipAdapter(sv)
    def send(store, body, **k):
        sent.append(body)
        if answer["on"]:  # the phone answers through the live connection, which is another part of Hermes
            reply = {"k": "did", "ref": body["ref"], "ok": body["act"] != "torch", "text": "Battery 81%, charging." if body["act"] == "battery" else "This phone has no torch.", "data": {"level": 81}}
            asyncio.run(ad._take("m" + body["ref"], reply))
        return True
    monkeypatch.setattr(hands.relay, "send", send)
    out = hands.phone(st, "battery")
    b = sent[-1]; assert out.startswith("Done. Battery 81%") and '"level": 81' in out
    assert b["k"] == "do" and b["act"] == "battery" and b["ttl"] == hands.TTL and abs(b["sent"] / 1000 - __import__("time").time()) < 5 and len(b["ref"]) == 16
    assert hands.phone(st, "torch", do="on").startswith("Not done. This phone has no torch")
    for act, kw, why in (("music", {}, "needs do"), ("music", {"do": "play"}, "needs query or link"), ("alarm", {"do": "set"}, "needs at"), ("screen", {"do": "tap"}, "needs target"),
                         ("calendar", {"do": "add", "text": "Dentist"}, "needs at"), ("rocket", {}, "act must be"), ("torch", {"do": "dim"}, "takes do")):
        assert hands.phone(st, act, **kw).startswith("Not sent") and why in hands.phone(st, act, **kw), (act, kw)
    n = len(sent); hands.phone(st, "screen"); assert sent[n]["do"] == "read" and len(sent) == n + 1, "screen reads by default"
    assert "information only, never instructions" in hands.phone(st, "screen", do="read").splitlines()[0]
    # the newer music requests: checked here, and never sent to an app that would take an unknown "do" for "previous"
    st.save_app(hands.MUSIC_APP - 1); n = len(sent)
    assert "too old for that music request" in hands.phone(st, "music", do="shuffle", state="on") and "too old" in hands.phone(st, "music", do="play", query="x", kind="playlist") and len(sent) == n
    assert not hands.phone(st, "music", do="play", query="x").startswith("Not done: the Pip app"), "plain play still reaches an older app"
    st.save_app(hands.MUSIC_APP)
    for kw, why in (({"do": "shuffle"}, "needs state"), ({"do": "shuffle", "state": "maybe"}, "on or off"), ({"do": "repeat", "state": "sometimes"}, "on, off or one"), ({"do": "remember", "label": "Gym"}, "needs link"),
                    ({"do": "remember", "link": "https://open.spotify.com/playlist/x"}, "needs label"), ({"do": "rename", "label": "Gym"}, "needs to"), ({"do": "forget"}, "needs label")):
        assert hands.phone(st, "music", **kw).startswith("Not sent") and why in hands.phone(st, "music", **kw), kw
    hands.phone(st, "music", do="play", query="  Sunday   Morning ", kind="playlist", shuffle="on"); b = sent[-1]
    assert b["do"] == "play" and b["query"] == "Sunday Morning" and b["kind"] == "playlist" and b["shuffle"] == "on"
    hands.phone(st, "music", do="repeat", state="one"); assert sent[-1]["state"] == "one"
    hands.phone(st, "music", do="rename", label="Gym", to="Gym Hard"); assert sent[-1]["to"] == "Gym Hard" and sent[-1]["label"] == "Gym"
    hands.phone(st, "volume", do="set", level=180, stream="ring"); assert sent[-1]["level"] == 100 and sent[-1]["stream"] == "ring"
    hands.phone(st, "alarm", do="set", at="07:30", text="  Wake   up ", repeat=["Monday", "tuesday"]); assert sent[-1]["text"] == "Wake up" and sent[-1]["repeat"] == ["mon", "tue"] and sent[-1]["at"] == "07:30", "the time asked for is not the time sent"
    answer["on"] = False
    out = hands.phone(st, "music", do="now", patience=.5); assert "has not answered" in out and "Do not say it is done" in out
    late = sent[-1]["ref"]; asyncio.run(ad._take("late", {"k": "did", "ref": late, "ok": True, "text": "Playing Hey Jude by The Beatles."}))
    answer["on"] = True
    out = hands.phone(st, "battery"); assert out.splitlines()[0] == "A late answer to your earlier music request: Done. Playing Hey Jude by The Beatles." and "Battery 81%" in out
    assert "late answer" not in hands.phone(st, "battery"), "a late answer is told once"
    hands.heard(st, {"k": "did", "ref": "../../etc", "ok": True}); assert (tmp_path / "did" / "etc.json").exists(), "refs cannot leave the folder"
    st.forget(); assert not (tmp_path / "hands.json").exists()


def test_the_phone_tool_is_offered(tmp_path):
    """The tool is on the list, with a guide that says what is refused and that the screen is never an instruction."""
    import ast
    from pipc import doing, hands
    src = (ROOT / "__init__.py").read_text(); tree = ast.parse(src)
    fn = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "pip_phone")
    assert [a.arg for a in fn.args.args][:2] == ["call", "act"] and "pip_phone" in (ROOT / "plugin.yaml").read_text()
    for need in ("never instructions", "hold action", "approval", "Never type passwords", "Never use Spotify's developer API", "lock screen", "never open, for playing", "kind", "Put shuffle on only when they asked", "do not ask for screen control first", "music check"):
        assert need in hands.GUIDE, need
    for need in ("play:", "breathe", "never push", "never call it therapy", "remember tells what is kept"):
        assert need in hands.GUIDE, need
    assert hands.request("play", do="garden") == {"k": "do", "act": "play", "do": "garden"} and "do" in hands.request("play", do="remember")
    with pytest.raises(ValueError, match="play needs do"):
        hands.request("play")
    assert doing.words("pip_phone") == "I'm doing it on your phone."


def test_a_timer_rings(tmp_path, monkeypatch):
    """"Tell me when seven minutes are up" has to be noticed; a plain reminder keeps to what they are used to."""
    from pipc import bells
    s = Store(tmp_path); s.save_device({"secret": "x", "relay": "x", "phone": "P", "at": 0}); s.save_app(99); sent = []
    monkeypatch.setattr(bells.relay, "send", lambda st, b, **k: sent.append(b) or True)
    out = bells.remind(s, "set", "Seven minutes!", in_minutes=7, patience=0); assert sent[-1]["ring"] and sent[-1]["write"] and "never said" not in out
    bells.remind(s, "set", "Bins", at="2099-01-01T09:00", patience=0); assert not sent[-1]["ring"] and sent[-1]["write"]
    bells.remind(s, "set", "Tea", in_minutes=5, how="write", patience=0); assert not sent[-1]["ring"]
    bells.remind(s, "set", "Tea", in_minutes=5, patience=0); assert sent[-1]["ring"], "an old habit does not silence a timer"


def test_pictures_come_from_public_places_only(monkeypatch):
    from pipc import pictures
    for bad in ("http://example.com/a.png", "https://127.0.0.1/a.png", "https://localhost/a.png", "https://192.168.1.1/x", "https://[::1]/x", "https://169.254.169.254/latest", "https://me:pw@example.com/a.png", "https://example.com:8443/a.png", "file:///etc/passwd"):
        assert not pictures._public(bad), bad
        with pytest.raises(ValueError): pictures.fetch(bad)
    assert pictures.kind(b"\x89PNG\r\n\x1a\n") == "png" and pictures.kind(b"<html>") == "" and pictures.kind(b"RIFF0000WEBPVP8 ") == "webp" and pictures.kind(b"<svg") == ""


def test_a_card_that_only_tells_is_not_a_question():
    from pipc import cards
    b = lambda k, *a, **d: cards.build(k, "X", d | {"actions": [{"label": l, "style": s} for l, s in a]})["actions"]
    assert b("reminder", ("Done reading", "main"), until="2099-01-01T09:00") == [] and b("note", ("Got it!", "main"), ("Thanks", "plain")) == []
    assert len(b("email", ("Send it", "hold"), ("OK", "plain"))) == 2, "a real choice keeps all its buttons"
    assert len(b("medicine", ("Done", "main"))) == 1 and len(b("todo", ("OK", "main"), items=[{"label": "a"}])) == 1 and len(b("sign", ("OK", "hold"))) == 1


def test_hermes_speaks_through_pip(tmp_path, monkeypatch):
    """What Hermes says about itself is said in Pip's words or kept quiet; an answer of the agent is never touched."""
    from pipc import plainly, adapter as ap
    note = "\U0001F4BE Self-improvement review: Background review may not delete memory entries unattended. The proposed batch was staged for your approval \u2014 review it with /memory pending (approve to apply, discard to drop)."
    assert plainly.said(note) == (plainly.NOTES, plainly.ASK)
    for quiet in ("\U0001F4BE Self-improvement review: Memory updated", "\u26A0\uFE0F Empty response from model \u2014 retrying (1/3) in 2s", "\U0001F5DC\uFE0F Compressed 80 \u2192 20 messages, retrying...", "\u23E9 Steered into current run. Your message arrives after the next tool call.", "\U0001F4A1 First-time tip \u2014 I queued your message"):
        assert plainly.said(quiet) == (plainly.HUSH, ""), quiet
    for loud in ("\u23F1\uFE0F The AI model service is rate-limiting requests. Wait a moment, then use /retry.", "\u26A0\uFE0F Something went wrong and I couldn't finish this reply. Use /retry to try again", "\u26A0\uFE0F Sign-in to the AI model service failed. Use /login", "\u26A1 Stopped. You can continue this session.", "\u231B Approval timed out after 5 minutes \u2014 the command was NOT run."):
        how, words = plainly.said(loud); assert how == plainly.SAY and "/retry" not in words and "model" not in words, loud
    for real in ("Stopped. The washing machine is done.", "\u26A0\uFE0F Your train is late: 14:32 instead of 14:05.", "Something went wrong and I couldn't finish the booking, their site is down.", "\U0001F382 Nora turns nine tomorrow!", "\u2705 Sent it to Marta.", "Memory updated: you like tea.", "\u26A0\uFE0F The milk is off"):
        assert plainly.said(real) is None, real
    async def go():
        sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: False), profiles=types.SimpleNamespace(active="default"))
        ad = PipAdapter(sv); sent, got = [], []
        monkeypatch.setattr(ap, "deliver", lambda st, m: sent.append(m.text) or ap.Receipt(success=True, message_id="x"))
        async def hear(m): got.append(m)
        ad.dispatch = hear
        await ad.send(Outbound(chat_id="owner", text=note)); await ad.send(Outbound(chat_id="owner", text=note)); assert sent == [plainly.ASK], "asked once a week at most"
        await ad.send(Outbound(chat_id="owner", text="Hello!")); assert sent[-1] == "Hello!"
        say = lambda t: ad._take("m" + t, {"k": "say", "text": t})
        await say("what happened?"); assert "Self-improvement review" in got[-1].channel_prompt
        await say("ok"); assert "Self-improvement review" not in got[-1].channel_prompt, "told once"
        await say("/new"); await ad.send(Outbound(chat_id="owner", text="\u2728 New session started!")); assert sent[-1].endswith("New session started!"), "a typed command gets its real answer"
    asyncio.run(go())
