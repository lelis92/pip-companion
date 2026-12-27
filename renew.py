"""Keeps this half of Pip up to date, with versions the maintainer signed and nothing else. It installs exactly the
commit a signed statement names, through Hermes' own installer with its security scan and its rule that new powers
need a yes, and checks every fetched file against the statement before Hermes scans, prepares or loads any of it.
The install is then held at that commit, so Hermes' own plugin updates no longer follow the branch."""
import logging, re
from pathlib import Path
from . import signed

log = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
VERSION = (re.search(r"^version:\s*([\d.]+)", (HERE / "plugin.yaml").read_text(encoding="utf-8"), re.M) or [0, "0"])[1]
NAME, HALF = "pip-companion", "hermes"
SOURCE = "https://github.com/lelis92/pip-companion"


def newer(there: str, here: str = VERSION) -> bool:
    n = lambda v: [int(x) for x in re.findall(r"\d+", str(v))[:4]]
    return n(there) > n(here)


def check(blob: bytes | None, ledger: Path) -> dict:
    """The signed statement in blob, if it is the maintainer's and not older than one seen before. Raises signed.Refused."""
    st = signed.read(blob, HALF); signed.check_sequence(st, ledger); signed.remember(st, ledger)
    return st


def _record() -> dict:
    from hermes_cli.plugins_cmd import _read_install_metadata
    return _read_install_metadata().get(NAME) or {}


def wanted(st: dict) -> bool:
    """A newer signed version; or this very version not yet held at its signed commit, as when it came the old way, from the branch."""
    if newer(st["version"], VERSION):
        return True
    if newer(VERSION, st["version"]):
        return False
    try:
        rec = _record()
    except Exception:  # noqa: BLE001  not inside Hermes
        return False
    return not (rec.get("pinned") is True and rec.get("revision") == st["commit"])


def apply(st: dict, yes: bool = False) -> tuple[str, str]:
    """Install the signed version now. Returns how it went, and what it asks for if it needs the owner (or why it was
    not taken). yes means they have just agreed to exactly that."""
    try:
        from gateway.code_skew import detect_code_skew
        from hermes_cli.plugins_cadence import auto_apply_enabled
        if detect_code_skew() is not None:
            return "later", ""
        if not yes and not auto_apply_enabled():
            return "off", ""
        from hermes_cli import plugins_cmd as pc
        from hermes_cli.plugins_auto_update import unattended_gate
        from hermes_cli.plugins_cmd_catalog import _carry_user_files, _local_changes
        from hermes_cli.plugins_transaction import consent_turning_on
        target = pc._user_installed_plugin_dir(NAME)
        if target is None:
            return "failed", "the add-on's folder was not found"
        rec = pc._read_install_metadata().get(target.name) or {}
        before, gate = str(rec.get("revision") or ""), None if yes else unattended_gate(NAME, target)

        def checked(manifest: dict, tree: Path):
            # Runs on Hermes' fresh clone of the signed commit: before its scan, its dependencies and any loading.
            if signed.digest(tree) != st["files"]:
                raise signed.Refused("the fetched files are not the signed ones")
            if str(manifest.get("name")) != NAME or str(manifest.get("version")) != st["version"]:
                raise signed.Refused("the fetched version is not the signed one")
            if gate:
                gate(manifest, tree)  # new tools, hooks or powers wait for the owner's yes
            consent_turning_on(target, tree, manifest, interactive=False)
            local, edited = _local_changes(target)
            if edited:  # someone changed the add-on's own files on this computer; leave them as they are
                raise pc.PluginOperationError("the add-on's files were changed on this computer")
            return _carry_user_files(target, tree, local)

        pc._install_plugin_core(str(rec.get("source") or SOURCE), force=True, accept_caution=False, ref=st["commit"], before_swap=checked)
        if before == st["commit"]:
            return "held", ""  # the same files, now held at their signed commit: nothing to reload
        from hermes_cli.plugins_activation import load_and_go_live
        load_and_go_live(target.name)
        return "done", ""
    except signed.Refused as e:
        return "refused", str(e)
    except Exception as e:
        delta = getattr(e, "delta", None)
        if delta:
            return "asks", "; ".join(f"{k.replace('_', ' ')}: {', '.join(v)}" for k, v in delta.items())[:300]
        # a scan or new dependencies are for the owner to look at on the computer; never pushed through from here
        if getattr(e, "failure_class", "") in ("scan_blocked", "deps_declined"):
            return "look", ""
        return "failed", " ".join(str(e).split())[:200]
