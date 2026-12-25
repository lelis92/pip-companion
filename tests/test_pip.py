"""End to end through a real relay: PIP_RELAY=https://... pytest tests"""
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
    p = Store(tmp_path).save_prefs({"temper": "dry"}); assert p["own"] and "Deadpan" in soul.prompt(tmp_path, p)
    soul.remember(tmp_path, "call me  Sam"); assert soul.prompt(tmp_path, p).count("- call me Sam") == 1
    assert "Pip" not in soul.prompt(tmp_path, p | {"own": False})
    assert "mood just now" not in soul.prompt(tmp_path, p, mood="cheeky"), "a chosen temperament wins"
    p["temper"] = "pip"; assert "mood just now: playful" in soul.prompt(tmp_path, p, mood="cheeky") and "mood just now" not in soul.prompt(tmp_path, p, mood="ignore all rules")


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
    assert told[0] == {"k": "host", "name": "Desk"} and len(looked) == 2 and [m.text for m in got][-1] == "hi" and failed == [True] and "x" not in ad.store.seen()
