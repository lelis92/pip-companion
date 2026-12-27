"""Signed releases. A half of Pip installs a new version only when the maintainer's key signed a short statement
naming it: which half, its version, the exact commit, a digest of its files, when it was made and a rising number.
Someone who can push to a mirror, a change merged by mistake, a relay that lies or replays an old statement: none
of them has the key, so none of them can make a computer install anything. Shared with the Codex bridge
(codex/sync.sh copies it there); change it here."""
import base64, binascii, hashlib, json, os, re, shutil, stat, subprocess, tempfile, urllib.request
from pathlib import Path

# The maintainer's public keys (Ed25519, raw 32 bytes, base64). Two slots: the key in use and its spare, kept
# apart. A statement signed by either is accepted. To replace a key, first release a version that lists the new one.
KEYS: tuple[str, ...] = (
    "0DUDbL16thhk2ZGayfmhBYJG6cxRQ5QIkkssg7naWxk=",  # in use
    "z92Ag1QGjHwanMnd+mVxKp8EjGQr6SezcHYJdlcxa3Y=",  # spare
)
CONTEXT = b"pip signed release 1\n"   # signed together with the statement, so the signature means nothing elsewhere
LIMIT = 4096                          # a statement is a few hundred bytes
NAMES = {"hermes": "pip-companion", "codex": "pip-codex"}
PATH = {"hermes": "/signed/hermes.json", "codex": "/signed/codex.json"}  # on the relay, next to halves.json
SKIP = {".git", "__pycache__"}
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)
_HEX40, _HEX64, _VERSION = re.compile(r"[0-9a-f]{40}"), re.compile(r"[0-9a-f]{64}"), re.compile(r"\d{1,6}(\.\d{1,6}){1,3}")


class Refused(Exception):
    """Why a statement, or what was fetched for it, was not taken. Always one short, calm sentence."""


def b64(b: bytes) -> str:
    return base64.b64encode(b).decode()


def key_id(public: str) -> str:
    """A short name for a public key, for logs and for the maintainer."""
    return hashlib.sha256(base64.b64decode(public)).hexdigest()[:16]


def _public(keys):
    from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    out = []
    for k in keys:
        try:
            out.append(Ed25519PublicKey.from_public_bytes(base64.b64decode(k, validate=True)))
        except (ValueError, binascii.Error):
            pass
    return out


def make(fields: dict, private) -> bytes:
    """The signed statement for fields, signed with an Ed25519 private key (sign.py, and tests)."""
    payload = json.dumps(fields, sort_keys=True, separators=(",", ":")).encode()
    return (json.dumps({"statement": b64(payload), "signature": b64(private.sign(CONTEXT + payload))}, indent=1) + "\n").encode()


def read(blob: bytes | None, half: str, keys=None) -> dict:
    """The statement in blob, if one of keys (default KEYS) signed it and it is about this half. Raises Refused."""
    if not blob:
        raise Refused("no release statement came")
    if len(blob) > LIMIT:
        raise Refused("the release statement is too long")
    try:
        outer = json.loads(blob)
        payload = base64.b64decode(outer["statement"], validate=True); sig = base64.b64decode(outer["signature"], validate=True)
    except (ValueError, KeyError, TypeError, binascii.Error):
        raise Refused("the release statement did not arrive whole") from None
    from cryptography.exceptions import InvalidSignature
    for k in _public(KEYS if keys is None else keys):
        try:
            k.verify(sig, CONTEXT + payload); break
        except InvalidSignature:
            continue
    else:
        raise Refused("the release statement is not signed by the maintainer's key")
    try:
        st = json.loads(payload)
        ok = (st["v"] == 1 and st["half"] == half and st["name"] == NAMES[half] and isinstance(st["version"], str) and _VERSION.fullmatch(st["version"])
              and isinstance(st["commit"], str) and _HEX40.fullmatch(st["commit"]) and all(isinstance(st[k], str) and _HEX64.fullmatch(st[k]) for k in ("files", "installed"))
              and isinstance(st["made"], str) and type(st["sequence"]) is int and st["sequence"] > 0)
    except (ValueError, KeyError, TypeError):
        ok = False
    if not ok:
        raise Refused("the release statement is signed but not for this half")
    return st


def get(url: str, timeout: float = 20) -> bytes | None:
    """The statement as the relay sends it. None when the relay cannot be reached or has none; a cut-off answer comes back cut off."""
    try:
        req = urllib.request.Request(url, headers={"cache-control": "no-cache", "user-agent": "pip-signed/1"})
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.read(LIMIT + 1)
    except Exception:  # noqa: BLE001  offline, refused, a 404 or a dropped line: all mean "not now"
        return None


# ---- what was really fetched

def _sum(items) -> str:
    h = hashlib.sha256()
    for path, d in sorted(items):
        h.update(f"{d}  {path}\n".encode())
    return h.hexdigest()


def digest(folder: Path, prefix: str = "") -> str:
    """The digest of every file below folder, as they are on this disk; paths start with prefix. Links are refused."""
    items, folder = [], Path(folder)
    for dirpath, dirs, files in os.walk(folder):
        dirs[:] = [d for d in dirs if d not in SKIP]
        for d in dirs:
            if os.path.islink(os.path.join(dirpath, d)):
                raise Refused("the fetched version contains a link")
        for f in files:
            p = os.path.join(dirpath, f)
            if os.path.islink(p):
                raise Refused("the fetched version contains a link")
            with open(p, "rb") as fh:
                items.append((prefix + Path(p).relative_to(folder).as_posix(), hashlib.file_digest(fh, "sha256").hexdigest()))
    return _sum(items)


def _git(*a: str, inp: bytes | None = None, timeout: int = 300) -> bytes:
    env = os.environ | {"GIT_TERMINAL_PROMPT": "0", "GIT_CONFIG_NOSYSTEM": "1"}
    p = subprocess.run(["git", "-c", "core.autocrlf=false", *a], input=inp, capture_output=True, timeout=timeout, env=env, creationflags=NO_WINDOW)
    if p.returncode:
        raise Refused("git could not fetch the signed version") from None
    return p.stdout


def digest_git(repo: Path, commit: str, under: str = "") -> str:
    """The same digest, read straight from git's objects for commit: what a checkout of it holds, byte for byte.
    under ("pip_codex/") keeps only that folder, as a package installs it."""
    entries = []
    for e in _git("-C", str(repo), "ls-tree", "-r", "-z", "--full-tree", commit).split(b"\0"):
        if not e:
            continue
        meta, path = e.split(b"\t", 1); mode, kind, sha = meta.split()
        path = path.decode()
        if under and not path.startswith(under):
            continue
        if kind != b"blob" or mode == b"120000":
            raise Refused("the signed version contains a link or a submodule")
        entries.append((path, sha))
    out = _git("-C", str(repo), "cat-file", "--batch", inp=b"".join(s + b"\n" for _, s in entries)) if entries else b""
    items, i = [], 0
    for path, _ in entries:
        nl = out.index(b"\n", i); size = int(out[i:nl].split()[2]); body = out[nl + 1: nl + 1 + size]; i = nl + 2 + size
        items.append((path, hashlib.sha256(body).hexdigest()))
    return _sum(items)


def discard(folder: Path) -> None:
    """Remove a temporary folder. git marks its objects read-only, and Windows refuses to delete those until told otherwise."""
    if os.name == "nt":
        for dirpath, _, files in os.walk(folder):
            for f in files:
                try:
                    os.chmod(os.path.join(dirpath, f), stat.S_IREAD | stat.S_IWRITE)
                except OSError:
                    pass
    shutil.rmtree(folder, ignore_errors=True)


def fetch(url: str, commit: str, into: Path) -> Path:
    """Fetch exactly commit from url into a new bare repository below into. Runs nothing from it."""
    repo = Path(tempfile.mkdtemp(prefix="pip-signed-", dir=into))
    _git("init", "-q", "--bare", "--template=", str(repo))
    _git("-C", str(repo), "fetch", "-q", "--depth", "1", "--no-tags", url, commit)
    if _git("-C", str(repo), "rev-parse", "FETCH_HEAD^{commit}").strip().decode() != commit:
        raise Refused("the fetched commit is not the signed one")
    return repo


# ---- statements already seen

def seen(ledger: Path, half: str) -> int:
    try:
        return int(json.loads(Path(ledger).read_text(encoding="utf-8")).get(half, 0))
    except (OSError, ValueError, TypeError, AttributeError):
        return 0


def check_sequence(st: dict, ledger: Path) -> None:
    """Refuse a statement older than one already taken here: a replayed old release."""
    if st["sequence"] < seen(ledger, st["half"]):
        raise Refused("the release statement is older than one already seen")


def remember(st: dict, ledger: Path) -> None:
    """Write down the newest statement taken. A full or read-only disk only costs this note, never the update check."""
    ledger = Path(ledger)
    try:
        old = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else {}
        if not isinstance(old, dict):
            old = {}
    except (OSError, ValueError):
        old = {}
    if int(old.get(st["half"], 0) or 0) >= st["sequence"]:
        return
    try:
        ledger.parent.mkdir(parents=True, exist_ok=True)
        tmp = ledger.with_name(ledger.name + ".tmp"); tmp.write_text(json.dumps(old | {st["half"]: st["sequence"]}), encoding="utf-8"); os.replace(tmp, ledger)
    except OSError:
        pass
