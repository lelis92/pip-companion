"""Keys and envelopes. The relay sees room names, token hashes and sealed text, never a key."""
import base64, hashlib, json, os
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric.x25519 import X25519PrivateKey, X25519PublicKey
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat


def b64(b: bytes) -> str:
    return base64.urlsafe_b64encode(b).decode().rstrip("=")


def unb64(s: str) -> bytes:
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def derive(secret: bytes, label: str, n: int = 32) -> bytes:
    return HKDF(hashes.SHA256(), n, b"pip/1", label.encode()).derive(secret)


class Channel:
    """Everything both ends work out from one shared secret."""

    def __init__(self, secret: bytes) -> None:
        self.room = derive(secret, "room", 16).hex()
        self.agent_token = derive(secret, "agent token").hex()
        self.phone_hash = hashlib.sha256(derive(secret, "phone token").hex().encode()).hexdigest()
        self._out, self._in = AESGCM(derive(secret, "agent to phone")), AESGCM(derive(secret, "phone to agent"))

    def seal(self, mid: str, body: dict) -> str:
        n = os.urandom(12)
        return b64(n + self._out.encrypt(n, json.dumps(body, ensure_ascii=False).encode(), mid.encode()))

    def open(self, mid: str, c: str) -> dict:
        raw = unb64(c)
        return json.loads(self._in.decrypt(raw[:12], raw[12:], mid.encode()))


def keypair() -> tuple[X25519PrivateKey, str]:
    k = X25519PrivateKey.generate()
    return k, b64(k.public_key().public_bytes(Encoding.Raw, PublicFormat.Raw))


def agree(mine: X25519PrivateKey, theirs: str, link_secret: bytes) -> bytes:
    """The lasting secret needs both the link and a private key that never left its device."""
    return derive(mine.exchange(X25519PublicKey.from_public_bytes(unb64(theirs))) + link_secret, "lasting")
