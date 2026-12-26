"""Fetches a picture from the internet, so it can be shown in the chat instead of only linked to. Public web addresses only."""
import ipaddress, socket, urllib.error, urllib.parse, urllib.request

MAX = 15_000_000
KINDS = ((b"\x89PNG\r\n", "png"), (b"\xff\xd8\xff", "jpg"), (b"GIF8", "gif"))


def _public(url: str) -> bool:
    """Never a machine at home or this computer itself, whatever a web page asks for."""
    u = urllib.parse.urlsplit(url)
    if u.scheme != "https" or not u.hostname or u.username or u.port not in (None, 443):
        return False
    try:
        found = {i[4][0] for i in socket.getaddrinfo(u.hostname, 443, type=socket.SOCK_STREAM)}
    except (OSError, UnicodeError):
        return False
    return bool(found) and all(ipaddress.ip_address(a.split("%")[0]).is_global for a in found)


class _Careful(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not _public(newurl):
            raise urllib.error.URLError("that address is not a public one")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def kind(raw: bytes) -> str:
    """What sort of picture it really is, by its first bytes; nothing if the phone cannot show it."""
    return next((e for head, e in KINDS if raw.startswith(head)), "webp" if raw[:4] == b"RIFF" and raw[8:12] == b"WEBP" else "")


def fetch(url: str) -> tuple[bytes, str]:
    """The picture and its kind. Raises ValueError in words the agent can act on."""
    if not _public(url):
        raise ValueError("Only public https addresses can be shown.")
    try:
        req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (compatible; Pip/1.0)", "Accept": "image/png,image/jpeg,image/webp,image/gif"})
        with urllib.request.build_opener(_Careful).open(req, timeout=20) as r:
            raw = r.read(MAX + 1)
    except (OSError, ValueError) as e:
        raise ValueError(f"The picture could not be fetched ({e}). Try another address.") from None
    if len(raw) > MAX:
        raise ValueError("The picture is larger than 15 MB.")
    if not (k := kind(raw)):
        raise ValueError("That address does not hold a picture the phone can show. Use the direct address of a PNG, JPEG, WebP or GIF, not of the page around it.")
    return raw, k
