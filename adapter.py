"""The live connection between Hermes and the phone."""
import asyncio, base64, logging, mimetypes, os, random, re, time, uuid
from dataclasses import replace
from pathlib import Path
import aiohttp
from hermes_sdk.platform import ApprovalCard, Attachment, ChatInfo, ClarifyCard, Inbound, Media, Outbound, Receipt
from . import bells, cards, doing, hands, naming, pictures, plainly, proactive, relay, renew, signed, soul
from .seal import Channel, unb64
from .store import Store

log = logging.getLogger(__name__)
CHAT = USER = "owner"
WAITING = "The card could not leave from here yet. It is saved and goes out by itself as soon as the line is back, so do not send it again. Say that it may take a moment."
ECHO = re.compile(r'^\U0001F399\uFE0F?\s*["\u201C\u00AB](.*)["\u201D\u00BB]\s*$', re.S)  # how Hermes shows what it heard
PART, MAX_FILE = 330_000, 15_000_000


def _receipt(e: Exception) -> Receipt:
    status = getattr(e, "status", None)
    return Receipt(success=False, error=str(e), never_sent=status == 0, permanent=status == 403)


def deliver(store: Store, m: Outbound) -> Receipt:
    """Send one message without a live connection; the relay holds it and wakes the phone."""
    dev = store.device()
    if not dev:
        return Receipt(success=False, error="No phone is paired with Pip", permanent=True)
    ch, url, mid = Channel(unb64(dev["secret"])), dev["relay"], uuid.uuid4().hex
    plain = proactive.unwrap(m.text); mood, words = soul.feel(plain)
    body = {"k": "say", "text": words, "at": int(time.time() * 1000), "first": m.origin is not None} | soul.marks(plain)
    try:
        p = m.payload
        if isinstance(p, ApprovalCard):
            body |= {"k": "ask", "kind": "approval", "session": p.session_key, "ref": p.request_id, "actions": [list(a) for a in p.actions]}
        elif isinstance(p, ClarifyCard):
            body |= {"k": "ask", "kind": "clarify", "session": p.session_key, "ref": p.clarify_id, "choices": list(p.choices), "many": p.multi_select}
        elif isinstance(p, Media):
            raw, name = b"", ""
            if p.kind.endswith("_url"):
                try:
                    raw, ext = pictures.fetch(p.source); name = f"picture.{ext}"
                except ValueError as e:
                    log.info("Pip: a picture goes as a link: %s", e); body["media"] = {"url": p.source, "mime": "image/*"}
            else:
                path = Path(p.source)
                if path.stat().st_size > MAX_FILE:
                    return Receipt(success=False, error="Pip takes files up to 15 MB", permanent=True)
                raw, name = path.read_bytes(), p.filename or path.name
            if name:
                size, fid = len(raw), uuid.uuid4().hex
                n = max(1, -(-size // PART))
                for i in range(n):
                    relay.put(url, ch, {"k": "part", "f": fid, "i": i, "n": n, "b": base64.b64encode(raw[i * PART:(i + 1) * PART]).decode()})
                body["media"] = {"f": fid, "name": name, "mime": mimetypes.guess_type(name)[0] or "application/octet-stream", "size": size, "voice": p.kind == "voice"}
        relay.put(url, ch, body, push=not m.interim, mid=mid)
    except (relay.RelayError, OSError) as e:
        return _receipt(e)
    if plain != m.text:  # it came from a schedule, so Pip spoke first
        store.said(words)
    return Receipt(success=True, message_id=mid)


def show_card(store: Store, card: dict) -> Receipt:
    """Send a tailored card. Apps too old to draw one get the same thing in words."""
    dev = store.device()
    if not dev:
        return Receipt(success=False, error="No phone is paired with Pip", permanent=True)
    words = cards.plain(card); options = [a[0] for a in card["actions"]]; mid = uuid.uuid4().hex
    body = {"k": "card", "card": card, "text": words, "at": int(time.time() * 1000)}
    if store.app() < 2:
        body = {"k": "say", "text": words + (f"\n\nReply with: {', '.join(options)}" if options else ""), "at": body["at"]}
    store.save_card(mid, words)
    try:
        gone = relay.send(store, body, push=True, mid=mid)
    except relay.RelayError as e:
        return _receipt(e)
    store.said("Card: " + words)
    return Receipt(success=True, message_id=mid, error=None if gone else WAITING)


def show_prefs(store: Store) -> None:
    """Let the phone's settings follow a change made in conversation."""
    if store.device():
        relay.send(store, {"k": "prefs"} | store.prefs(), patience=0)


LIVE: set["PipAdapter"] = set()


def started(name: str, args) -> None:
    """A tool begins, somewhere in an agent's own thread, for the chat on the phone."""
    for a in list(LIVE):
        a.loop.call_soon_threadsafe(a._doing, doing.tool(name, args), args)


class PipAdapter:
    def __init__(self, services) -> None:
        self.services, self.store = services, Store(services.data_dir)
        # Hermes can reload the add-on and keep this connection. Its services then refuse every call, so what is needed later is read now.
        self.store.name = str(services.settings.get("name", "") or "")
        self.proactive, self.profile = bool(services.settings.get("proactive", True)), services.profiles.active
        self.stuck: dict[str, int] = {}; self.mood = ""; self.life = ""; self.spoken: list[str] = []; self.fresh = False
        self.busy = False; self.tools: set[str] = set(); self.commands: list[str] = []; self.logs: set[str] = set()
        self.typed = False; self.told: list[str] = []
        self.nudge = asyncio.Event(); self.news: dict = {}; self.keeper: asyncio.Task | None = None
        self.offer: dict = {}; self.said = ""  # the signed statement waiting for a yes; the last update trouble written to the log
        self.task: asyncio.Task | None = None
        self.ws: aiohttp.ClientWebSocketResponse | None = None
        self.ch: Channel | None = None
        self.asks: dict[str, dict] = {}
        self.parts: dict[str, dict[int, bytes]] = {}

    async def connect(self, dispatch, *, report_failure, is_reconnect: bool, report_status) -> bool:
        self.dispatch, self.status, self.failed = dispatch, report_status, report_failure
        self.loop = asyncio.get_running_loop(); LIVE.add(self)
        self.task = asyncio.create_task(self._run()); self.keeper = asyncio.create_task(self._keep())
        return True

    async def disconnect(self) -> None:
        LIVE.discard(self)
        # Hermes gives us this clean shutdown/reload moment. Do not guess sleep or shutdown.
        if self.ws and not self.ws.closed and self.ch:
            try:
                mid = uuid.uuid4().hex
                body = {"k": "bye", "why": "stop", "at": int(time.time() * 1000)}
                await asyncio.wait_for(self.ws.send_json({"t": "put", "id": mid, "c": self.ch.seal(mid, body)}), 1)
                await asyncio.sleep(.1)
                await asyncio.wait_for(self.ws.close(code=1001, message=b"going away"), 1)
            except Exception:
                pass  # shutting down must not depend on the network
        for t in (self.task, self.keeper):
            if t:
                t.cancel(); await asyncio.gather(t, return_exceptions=True)
        self.ws = None

    async def get_chat_info(self, chat_id: str) -> ChatInfo:
        return ChatInfo("Pip", "dm")

    # ---- what he is doing, and staying up to date
    def _doing(self, name: str, args) -> None:
        if not self.busy:
            return
        self.tools.add(name)
        if name in ("terminal", "execute_code"):
            self.commands = [*self.commands, *[str(args.get(k)).strip() for k in ("command", "code") if args.get(k)]][-40:]
        if name != "clarify":
            self.saying = asyncio.create_task(self._live({"k": "doing", "text": doing.words(name)}))

    def _half(self) -> dict:
        return {"k": "half", "v": renew.VERSION, "of": "Hermes"} | self.news

    async def _keep(self) -> None:
        """Look for a newer half now and then, and when the phone asks. Never in the middle of an answer."""
        wait = 90.0
        while True:
            try:
                await asyncio.wait_for(self.nudge.wait(), wait)
            except asyncio.TimeoutError:
                pass
            self.nudge.clear(); wait = 6 * 3600.0; dev = self.store.device()
            if not dev:
                continue
            blob = await asyncio.to_thread(signed.get, dev["relay"].rstrip("/") + signed.PATH[renew.HALF])
            if blob is None:
                wait = 1800.0; continue
            try:
                st = await asyncio.to_thread(renew.check, blob, self.store.dir / "signed.json")
                if not await asyncio.to_thread(renew.wanted, st):
                    continue
            except signed.Refused as e:  # nobody signed it, it is an old one again, or it came cut off: this version stays
                self._trouble("", str(e)); continue
            there = st["version"]
            if self.news.get("new") == there:
                continue
            while self.busy:
                await asyncio.sleep(5)
            how, what = await asyncio.to_thread(renew.apply, st)
            if how in ("asks", "look"):
                log.info("Pip: update to %s: %s", there, how)
                self.offer = st; self.news = {"new": there, "how": how, "what": what}; await asyncio.to_thread(self._tell, self._half())
            elif how in ("refused", "failed"):
                self._trouble(there, what); wait = 1800.0 if how == "failed" and not self.said.endswith(" again") else 6 * 3600.0
            elif how == "later":
                wait = 1800.0
            elif how != "off":
                self.said = ""; log.info("Pip: update to %s: %s", there, how)

    def _trouble(self, version: str, why: str) -> None:
        """One calm line in the log when updating meets something new; the same trouble again is not written again."""
        if why and why != self.said.removesuffix(" again"):
            log.warning("Pip: an update%s was not taken: %s. This version stays.", f" to {version}" if version else "", why); self.said = why
        elif why:
            self.said = why + " again"

    async def _run(self) -> None:
        if self.proactive and self.store.device():
            await asyncio.to_thread(self._look)  # an update or a changed setting reaches the check-in now, not when the phone next reports
        wait = 1.0
        while True:
            dev = self.store.device()
            invited = self.store.invite() is not None
            if invited:
                try:
                    if await asyncio.to_thread(relay.try_finish, self.store):
                        continue
                except relay.RelayError as e:
                    log.info("Pip pairing: %s", e)
            if not dev:
                await asyncio.sleep(1.5 if invited else 3); continue
            began = time.monotonic()
            try:
                await self._listen(dev)
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                log.info("Pip connection: %s", type(e).__name__)
            finally:
                self.ws = None
            wait = 1.0 if time.monotonic() - began > 60 else min(wait * 2, 60)
            if self.store.device() == dev:
                await self.status("retrying", "Relay connection lost")
                await asyncio.sleep(wait * random.uniform(.7, 1.3))

    async def _listen(self, dev: dict) -> None:
        self.ch = ch = Channel(unb64(dev["secret"]))
        head = {"authorization": f"Bearer {ch.agent_token}", "x-pip-peer": ch.phone_hash, "user-agent": "pip-companion/0.1"}
        async with aiohttp.ClientSession(trust_env=True) as s, s.ws_connect(f"{dev['relay'].replace('http', 'ws', 1)}/v1/{ch.room}?role=agent", headers=head, max_msg_size=2_000_000, timeout=aiohttp.ClientWSTimeout(ws_close=5)) as ws:
            self.ws = ws
            await self.status("connected")
            watch = asyncio.create_task(self._watch(ws, dev))
            try:
                async for m in ws:
                    self.heard = time.monotonic()
                    if m.type == aiohttp.WSMsgType.TEXT and m.data != "pong":
                        await self._frame(ws, m.json())
            finally:
                watch.cancel()

    async def _watch(self, ws, dev: dict) -> None:
        """Notice a dead line, a removed phone, or a new invitation."""
        self.heard = time.monotonic(); n = 0
        while not ws.closed:
            await asyncio.sleep(2); n += 1
            if self.store.device() != dev:
                return await ws.close()
            if self.store.invite():
                try:
                    if await asyncio.to_thread(relay.try_finish, self.store):
                        return await ws.close()
                except relay.RelayError:
                    pass
            await asyncio.to_thread(relay.send_left, self.store)
            if n % 12 == 0:
                if time.monotonic() - self.heard > 70:
                    return await ws.close()
                await ws.send_str("ping")

    async def _frame(self, ws, m: dict) -> None:
        if m.get("t") == "gone":
            self.store.forget(); return await ws.close()
        if m.get("t") != "msg":
            return
        seen = self.store.seen()
        if m["id"] not in seen:
            try:
                body = self.ch.open(m["id"], m["c"])
            except Exception:
                log.warning("Pip: dropped a message that did not open"); body = None
            if body:
                try:
                    await self._take(m["id"], body)
                except RuntimeError as e:
                    # usually the gateway closing; the relay keeps the message. If it goes on, this connection is worn out and Hermes must make a new one.
                    n = self.stuck[m["id"]] = self.stuck.get(m["id"], 0) + 1
                    log.warning("Pip: a message has to wait (%s, try %s)", e, n, exc_info=n == 3)
                    if n == 3:
                        await self.failed("Pip needs a fresh connection to Hermes", retryable=True)
                    raise asyncio.TimeoutError from None
                except Exception:
                    log.exception("Pip: could not handle a message")
            self.store.save_seen([*seen, m["id"]])
        await ws.send_json({"t": "ack", "n": m["n"]})

    async def _take(self, mid: str, b: dict) -> None:
        kind = b.get("k")
        if kind == "part":
            if len(self.parts) > 8:
                self.parts.pop(next(iter(self.parts)))
            self.parts.setdefault(str(b["f"]), {})[int(b["i"])] = base64.b64decode(b["b"])
        elif kind == "answer":
            ok = self._answer(b)
            await asyncio.to_thread(self._tell, {"k": "settled", "ref": b.get("ref"), "ok": ok, "value": b.get("value")})
        elif kind == "app":
            first = self.store.app() == 0; self.store.save_app(int(b["v"]))
            await asyncio.to_thread(self._tell, self._half()); await asyncio.to_thread(self._tell, {"k": "you", "name": soul.called(self.store.dir)})
            await asyncio.to_thread(self._tell, {"k": "host", "name": naming.computer(self.store.name, self.profile)})
            await asyncio.to_thread(self._tell, {"k": "prefs"} | self.store.prefs())
            if self.proactive:
                await asyncio.to_thread(self._look)
            if first and int(b["v"]) < bells.APP:  # newer apps first let the two get acquainted, and then report it
                await self._hear(Inbound(chat_id=CHAT, user_id=USER, text=proactive.HELLO, message_id=mid, user_name="Owner", media=(), kind="text"))
        elif kind == "met":
            name, wants = " ".join(str(b.get("name", "")).split())[:40], [" ".join(str(w).split())[:60] for w in (b.get("wants") or [])[:8]]
            await asyncio.to_thread(soul.know, self.store.dir, name, wants)
            if b.get("shy") and not name:
                soul.call(self.store, "-")
            if self.proactive:
                await asyncio.to_thread(self._look)
            if b.get("spoke"):
                self.fresh = True
            else:
                await self._hear(Inbound(chat_id=CHAT, user_id=USER, text=proactive.met(name or soul.called(self.store.dir), wants, bool(b.get("shy"))), message_id=mid, user_name="Owner", media=(), kind="text"))
        elif kind == "half":
            if b.get("yes") and self.news.get("how") == "asks" and b["yes"] == self.news.get("new"):
                self.news = {}; offer = self.offer if self.offer.get("version") == b["yes"] else None  # the very statement that asked
                how, _ = (await asyncio.to_thread(renew.apply, offer, True)) if offer else ("failed", ""); log.info("Pip: agreed update: %s", how)
                if how not in ("done", "same"):
                    self.news = {"new": b["yes"], "how": "look", "what": ""}
            elif b.get("go"):
                self.nudge.set()
            await asyncio.to_thread(self._tell, self._half()); await asyncio.to_thread(self._tell, {"k": "you", "name": soul.called(self.store.dir)})
        elif kind == "alarms":
            await asyncio.to_thread(bells.heard, self.store, b.get("items") or [])
        elif kind == "did":
            await asyncio.to_thread(hands.heard, self.store, b)
        elif kind == "prefs":
            await asyncio.to_thread(self.store.save_prefs, b)
            if self.proactive:
                await asyncio.to_thread(self._look)
        elif kind == "act":
            card = self.store.cards().get(str(b.get("card")), str(b.get("title", "a card"))[:120])
            lines = [f"I answered your card: {str(b.get('label', ''))[:200]}"]
            if b.get("value") is not None:
                lines.append(f"Value: {str(b['value'])[:40]}")
            if isinstance(b.get("ticked"), list):
                lines.append("Ticked: " + (", ".join(str(x)[:120] for x in b["ticked"][:30]) or "nothing"))
            lines.append("The card said:\n" + "\n".join("> " + x for x in card.splitlines()))
            await self._hear(Inbound(chat_id=CHAT, user_id=USER, text="\n".join(lines), message_id=mid, user_name="Owner", media=(), kind="text"))
        elif kind == "say":
            self.mood = str(b.get("feel", "")); self.life = str(b.get("life", ""))[:700]
            files = tuple(a for f in b.get("files", [])[:10] if (a := self._file(f)))
            voice = bool(files) and all(a.mime_type.startswith("audio/") for a in files)
            if voice and self.store.app() >= 12:
                self.spoken = [*self.spoken, mid][-5:]
            text = str(b.get("text", ""))[:60_000]
            kind = "voice" if voice else "photo" if files and files[0].mime_type.startswith("image/") else "document" if files else "command" if text.startswith("/") else "text"
            await self._hear(Inbound(chat_id=CHAT, user_id=USER, text=text, message_id=mid, user_name="Owner", media=files, kind=kind))

    async def _hear(self, m: Inbound) -> None:
        """Hand a message to the agent, together with who it is when it answers here."""
        self.typed = m.kind == "command" and m.text.split()[0] != "/stop"
        who = await asyncio.to_thread(soul.prompt, self.store.dir, self.store.prefs(), True, self.mood, self.life); self.life = ""
        news = "" if m.kind == "command" else plainly.told(self.told)
        if news:
            self.told = []
        ask = "" if m.kind == "command" else await asyncio.to_thread(soul.nameless, self.store)
        await self.dispatch(replace(m, channel_prompt="\n\n".join(x for x in (who, ask, news, proactive.FIRST if self.fresh else "") if x)))
        self.fresh = False

    def _look(self) -> None:
        proactive.start(self.store.prefs(), soul.prompt(self.store.dir, self.store.prefs(), face=False))

    def _file(self, f: dict) -> Attachment | None:
        got = self.parts.pop(str(f.get("f")), None)
        if not got or len(got) != int(f.get("n", 0)):
            return None
        mime = str(f.get("mime", "application/octet-stream"))
        ext = mimetypes.guess_extension(mime) or Path(str(f.get("name", ""))).suffix[:8] or ".bin"
        folder = self.store.dir / "inbox"; folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        for old in folder.iterdir():
            if time.time() - old.stat().st_mtime > 7 * 86400:
                old.unlink(missing_ok=True)
        path = folder / (uuid.uuid4().hex + ext); path.write_bytes(b"".join(got[i] for i in sorted(got))); os.chmod(path, 0o600)
        return Attachment(str(path), mime)

    def _answer(self, b: dict) -> bool:
        ask = self.asks.pop(str(b.get("ref")), None)
        if not ask:
            return False
        value = b.get("value")
        if ask["kind"] == "approval":
            if value not in ask["allowed"]:
                return False
            from approval.gate import resolve_gateway_approval_card
            return resolve_gateway_approval_card(ask["session"], value, str(b["ref"]), actor_id=USER) > 0
        from approval.clarify_gateway import resolve_gateway_clarify
        return resolve_gateway_clarify(str(b["ref"]), ", ".join(map(str, value)) if isinstance(value, list) else str(value))

    def _tell(self, body: dict, push: bool = False) -> None:
        dev = self.store.device()
        if dev:
            try:
                relay.put(dev["relay"], Channel(unb64(dev["secret"])), body, push=push)
            except relay.RelayError as e:
                log.info("Pip: %s", e)

    async def _live(self, body: dict) -> None:
        if self.ws and not self.ws.closed and self.ch:
            await self.ws.send_json({"t": "live", "c": self.ch.seal("live", body)})

    async def send(self, m: Outbound) -> Receipt:
        p = m.payload
        if isinstance(p, ApprovalCard) and p.request_id:
            self.asks[p.request_id] = {"kind": "approval", "session": p.session_key, "allowed": {a[1] for a in p.actions}}
        elif isinstance(p, ClarifyCard):
            self.asks[p.clarify_id] = {"kind": "clarify"}
        elif p is None and self.spoken and (e := ECHO.match(m.text)):
            # the words belong to the recording they came from, not in a message of their own
            await asyncio.to_thread(self._tell, {"k": "heard", "of": self.spoken.pop(0), "text": e.group(1)})
            return Receipt(success=True, message_id=uuid.uuid4().hex)
        if p is None and doing.is_log(m.text, self.tools, self.commands):
            # Hermes' list of tools is for engineers; the phone has already been told in words
            mid = uuid.uuid4().hex; self.logs.add(mid)
            return Receipt(success=True, message_id=mid)
        if p is None and m.interim and m.text.lstrip().startswith("\u23F3"):  # "still working, 3 min"; the face shows that
            log.debug("Pip: kept a status line to itself"); return Receipt(success=True, message_id=uuid.uuid4().hex)
        # somebody who types a command wants its real answer; Stop is a button
        if p is None and not self.typed and (how := plainly.said(m.text)):
            log.info("Pip: Hermes said: %s", " ".join(m.text.split())[:300]); self.told = [*self.told, m.text][-5:]
            if how[0] == plainly.HUSH or how[0] == plainly.NOTES and time.time() - (self.store._read("noted.json") or {}).get("at", 0) < 7 * 86400:
                mid = uuid.uuid4().hex; self.logs.add(mid); return Receipt(success=True, message_id=mid)
            if how[0] == plainly.NOTES:
                self.store._write("noted.json", {"at": time.time()})
            m = replace(m, text=how[1])
        return await asyncio.to_thread(deliver, self.store, m)

    async def edit(self, chat_id: str, message_id: str, text: str, *, final: bool) -> Receipt:
        if message_id in self.logs:
            return Receipt(success=True, message_id=message_id)
        extra = soul.marks(text); mood, text = soul.feel(text)
        body = {"k": "edit", "of": message_id, "text": text, "final": final} | extra
        if not final:
            await self._live(body)
            return Receipt(success=True, message_id=message_id)
        dev = self.store.device()
        try:
            await asyncio.to_thread(relay.put, dev["relay"], Channel(unb64(dev["secret"])), body, push=True)
        except (relay.RelayError, TypeError) as e:
            return _receipt(e)
        return Receipt(success=True, message_id=message_id)

    async def typing(self, chat_id: str, active: bool, *, thread_id: str | None) -> None:
        await self._live({"k": "busy", "on": active})

    async def processing_started(self, chat_id: str, message_id: str | None) -> None:
        self.busy = True; self.tools.clear(); self.commands = []; self.logs.clear()
        await self._live({"k": "busy", "on": True})

    async def processing_finished(self, chat_id: str, message_id: str | None, outcome: str) -> None:
        self.busy = False
        await self._live({"k": "busy", "on": False, "how": outcome})
