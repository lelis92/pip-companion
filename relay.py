"""Plain calls to the relay, and the pairing that runs over them."""
import json, logging, os, time, urllib.error, urllib.request, uuid
from . import naming
from .seal import Channel, agree, b64, keypair, unb64
from .store import Store

log = logging.getLogger(__name__)


class RelayError(Exception):
    def __init__(self, status: int, why: str) -> None:
        super().__init__(f"relay {status}: {why}"); self.status = status


def call(relay: str, ch: Channel, act: str, body: dict | None = None, *, short: bool = False, ack: int = 0) -> dict:
    head = {"authorization": f"Bearer {ch.agent_token}", "x-pip-peer": ch.phone_hash, "content-type": "application/json", "user-agent": "pip-companion/0.1"}
    if short:
        head["x-pip-short"] = "1"
    url = f"{relay}/v1/{ch.room}/{act}?role=agent" + (f"&ack={ack}" if ack else "")
    try:
        with urllib.request.urlopen(urllib.request.Request(url, json.dumps(body or {}).encode(), head), timeout=20) as r:
            return json.load(r)
    except urllib.error.HTTPError as e:
        raise RelayError(e.code, e.reason) from None
    except (OSError, ValueError) as e:
        raise RelayError(0, f"{type(e).__name__}: {getattr(e, 'reason', '') or e}"[:200]) from None


def put(relay: str, ch: Channel, body: dict, *, push: bool = False, mid: str | None = None, short: bool = False) -> str:
    """Leave one message for the phone. Retries reuse the ID, so the phone never sees it twice."""
    mid = mid or uuid.uuid4().hex
    env = {"id": mid, "c": ch.seal(mid, body)} | ({"p": 1} if push else {})
    for wait in (1, 3, None):
        try:
            r = call(relay, ch, "put", env, short=short)
            if r.get("t") != "ok":
                raise RelayError(507, str(r.get("why")))
            return mid
        except RelayError as e:
            if wait is None or e.status in (403, 507):
                raise
            time.sleep(wait)
    raise AssertionError


def send(store: Store, body: dict, *, push: bool = False, mid: str | None = None, patience: float = 8) -> bool:
    """Send from wherever this runs. Tools may run in a process without network access, so what cannot leave from here is handed to the part that holds the line.
    True when it is on its way, False when it is still waiting for that."""
    dev = store.device()
    if not dev:
        raise RelayError(0, "no phone is connected")
    mid = mid or uuid.uuid4().hex
    try:
        put(dev["relay"], Channel(unb64(dev["secret"])), body, push=push, mid=mid); return True
    except RelayError as e:
        if e.status in (403, 507):
            raise
        log.warning("Pip: handing a message over (%s)", e)
    store.leave(mid, {"body": body, "push": push, "at": time.time()})
    end = time.monotonic() + patience
    while time.monotonic() < end:
        time.sleep(.5)
        if mid not in store.left():
            return True
    return False


def send_left(store: Store) -> None:
    """Send what other processes could not. Called by the part that holds the line."""
    for mid, m in store.left().items():
        dev = store.device()
        if not dev:
            return
        if time.time() - m["at"] < 86400:
            try:
                put(dev["relay"], Channel(unb64(dev["secret"])), m["body"], push=m["push"], mid=mid)
            except RelayError as e:
                if e.status not in (403, 507):
                    return
        store.unleave(mid)


def invite(store: Store, relay: str) -> str:
    """Open a short-lived room and return the link for the phone. The secret sits after the #, which browsers never send."""
    secret = os.urandom(32)
    call(relay, Channel(secret), "pull", short=True)
    store.save_invite({"secret": b64(secret), "relay": relay, "at": time.time()})
    return f"{relay}/p#{b64(secret)}"


def try_finish(store: Store) -> dict | None:
    """Look once for a phone answering the open invitation, and pair with it."""
    inv = store.invite()
    if not inv:
        return None
    secret, relay = unb64(inv["secret"]), inv["relay"]
    ch = Channel(secret)
    for item in call(relay, ch, "pull", short=True)["items"]:
        try:
            hello = ch.open(item["id"], item["c"])
            key, public = keypair()
            lasting = agree(key, str(hello["key"]), secret)
        except Exception:
            log.warning("Pip: ignored an unreadable pairing message"); continue
        if not store.claim_invite():
            return None
        main = Channel(lasting)
        call(relay, main, "pull")
        dev = {"secret": b64(lasting), "relay": relay, "phone": str(hello.get("phone", "Phone"))[:60], "at": time.time()}
        store.save_device(dev)
        put(relay, ch, {"k": "welcome", "key": public, "host": naming.computer(store.name)}, short=True)
        return dev
    return None
