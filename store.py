"""The paired phone and any open invitation, kept in the plugin's own folder and readable by the owner only."""
import json, os, time
from pathlib import Path
from .soul import RENAMED, TEMPERS, temper

INVITE_SECONDS = 15 * 60


class Store:
    def __init__(self, folder: Path) -> None:
        self.dir = Path(folder)
        self.name = ""  # what the owner calls this computer, if they chose something

    def _read(self, name: str) -> dict | None:
        try:
            return json.loads((self.dir / name).read_text())
        except (OSError, ValueError):
            return None

    def _write(self, name: str, data: dict) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        tmp = self.dir / f".{name.replace('/', '-')}.{os.getpid()}"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump(data, f)
        os.replace(tmp, self.dir / name)

    def _drop(self, name: str) -> None:
        (self.dir / name).unlink(missing_ok=True)

    def device(self) -> dict | None:
        return self._read("device.json")

    def save_device(self, d: dict) -> None:
        self._write("device.json", d)

    def forget(self) -> None:
        for name in ("device.json", "seen.json", "app.json", "cards.json", "prefs.json", "watch.json", "alarms.json", "bell.json", "name.json", "hands.json"):
            self._drop(name)
        for mid in self.left():
            self.unleave(mid)

    def app(self) -> int:
        """The version of the phone app; 0 before it has said so."""
        return int((self._read("app.json") or {}).get("v", 0))

    def save_app(self, v: int) -> None:
        self._write("app.json", {"v": v})

    def prefs(self) -> dict:
        """What the owner chose on the phone: who Pip is, how often it writes first, and when it should not."""
        p = {"reach": "normal", "quiet": True, "from": 22, "to": 8, "own": True, "temper": "pip"} | (self._read("prefs.json") or {})
        return p | {"temper": temper(p.get("temper"))}  # a saved Grumpy is Dry now

    def save_prefs(self, p: dict) -> dict:
        new = self.prefs()
        if p.get("reach") in ("quiet", "normal", "chatty"):
            new["reach"] = p["reach"]
        for k in ("quiet", "own"):
            if isinstance(p.get(k), bool):
                new[k] = p[k]
        if p.get("temper") in TEMPERS or p.get("temper") in RENAMED:  # an older phone may still choose Grumpy
            new["temper"] = temper(p["temper"])
        for k in ("from", "to"):
            if isinstance(p.get(k), int) and 0 <= p[k] <= 23:
                new[k] = p[k]
        self._write("prefs.json", new)
        return new

    def watch(self) -> dict:
        """What Pip is following for its person, and what it said lately without being asked."""
        return {"next": 1, "items": [], "said": []} | (self._read("watch.json") or {})

    def follow(self, text: str, due: str = "") -> dict:
        w = self.watch(); item = {"id": w["next"], "text": " ".join(text.split())[:300], "due": due, "since": time.strftime("%Y-%m-%d")}
        w["items"] = [*w["items"], item][-40:]; w["next"] += 1
        self._write("watch.json", w)
        return item

    def change(self, n: int, text: str = "", due: str = "", drop: bool = False) -> bool:
        w = self.watch(); hit = [i for i in w["items"] if i["id"] == n]
        for i in hit:
            if drop:
                w["items"].remove(i)
            else:
                i["text"] = " ".join(text.split())[:300] or i["text"]; i["due"] = due or i["due"]
        if hit:
            self._write("watch.json", w)
        return bool(hit)

    def said(self, text: str) -> None:
        w = self.watch(); w["said"] = [*w["said"], {"at": time.strftime("%Y-%m-%d %H:%M"), "text": " ".join(text.split())[:200]}][-25:]
        self._write("watch.json", w)

    def cards(self) -> dict[str, str]:
        return self._read("cards.json") or {}

    def save_card(self, mid: str, words: str) -> None:
        self._write("cards.json", dict([*self.cards().items(), (mid, words)][-60:]))

    def leave(self, mid: str, m: dict) -> None:
        """One file per message, so that two processes never overwrite each other."""
        (self.dir / "outbox").mkdir(parents=True, exist_ok=True, mode=0o700)
        self._write(f"outbox/{mid}.json", m)

    def left(self) -> dict[str, dict]:
        return {p.stem: m for p in sorted((self.dir / "outbox").glob("*.json"), key=lambda p: p.name) if (m := self._read(f"outbox/{p.name}"))}

    def unleave(self, mid: str) -> None:
        self._drop(f"outbox/{mid}.json")

    def invite(self) -> dict | None:
        d = self._read("invite.json")
        if d and time.time() - d["at"] > INVITE_SECONDS:
            self._drop("invite.json"); return None
        return d

    def save_invite(self, d: dict) -> None:
        self._write("invite.json", d)

    def claim_invite(self) -> bool:
        """Only one process may finish an invitation."""
        try:
            os.rename(self.dir / "invite.json", self.dir / ".claimed"); self._drop(".claimed"); return True
        except OSError:
            return False

    def seen(self) -> list[str]:
        return (self._read("seen.json") or {}).get("ids", [])

    def save_seen(self, ids: list[str]) -> None:
        self._write("seen.json", {"ids": ids[-400:]})
