"""What to call this computer. A network name like "localhost" or "archlinux" means nothing to a person; the model usually does."""
import platform, plistlib, re, socket
from pathlib import Path

JUNK = re.compile(r"^(none|default string|not (specified|applicable|available)|to be filled.*|system (version|product name|name)|oem|unknown|invalid|[\d.\s-]*|(rev|version|ver)[\s.\d]*.*|[\w.-]{1,3})$", re.I)


def _read(path: str) -> str:
    try:
        return Path(path).read_text(errors="replace").strip()
    except OSError:
        return ""


def _model() -> str:
    system = platform.system()
    if system == "Darwin":
        try:
            with open("/Library/Preferences/SystemConfiguration/preferences.plist", "rb") as f:
                return str(plistlib.load(f)["System"]["System"]["ComputerName"]).strip()
        except (OSError, KeyError, TypeError, ValueError):
            return ""
    if system == "Linux":
        if m := re.search(r'^PRETTY_HOSTNAME="?([^"\n]+)', _read("/etc/machine-info"), re.M):
            return m.group(1).strip()
        dmi = "/sys/class/dmi/id/"
        # Lenovo keeps the name people know in the version field, and a part number in the other
        for field in (("product_version",) if "lenovo" in _read(dmi + "sys_vendor").lower() else ()) + ("product_name", "product_family"):
            if (name := _read(dmi + field)) and not JUNK.match(name):
                return name
    return ""


def computer(chosen: object = "", profile: str = "default") -> str:
    """A machine can hold several agents; any but the main one is named too."""
    name = (str(chosen or "").strip() or _model() or socket.gethostname())[:40]
    return name if profile in ("", "default") else f"{name}, {profile}"[:60]
