"""Keeps this half of Pip up to date through Hermes' own unattended update, with its security scan and its rule that new powers need a yes."""
import logging, re
from pathlib import Path

log = logging.getLogger(__name__)
HERE = Path(__file__).resolve().parent
VERSION = (re.search(r"^version:\s*([\d.]+)", (HERE / "plugin.yaml").read_text(encoding="utf-8"), re.M) or [0, "0"])[1]
NAME = "pip-companion"


def newer(there: str, here: str = VERSION) -> bool:
    n = lambda v: [int(x) for x in re.findall(r"\d+", str(v))[:4]]
    return n(there) > n(here)


def apply(yes: bool = False) -> tuple[str, str]:
    """Update now. Returns how it went, and what it asks for if it needs the owner. yes means they have just agreed to exactly that."""
    try:
        from gateway.code_skew import detect_code_skew
        from hermes_cli.plugins_auto_update import apply_unattended
        from hermes_cli.plugins_cadence import auto_apply_enabled
        if detect_code_skew() is not None:
            return "later", ""
        if not yes:
            return ("done" if apply_unattended(NAME) else "same", "") if auto_apply_enabled() else ("off", "")
        from hermes_cli.plugins_activation import load_and_go_live
        from hermes_cli.plugins_cmd import _console, _user_installed_plugin_dir
        from hermes_cli.plugins_cmd_update import update_one
        folder = _user_installed_plugin_dir(NAME)
        if folder is None:
            return "failed", ""
        if not update_one(NAME, folder, _console(), interactive=False):
            return "same", ""
        load_and_go_live(folder.name)
        return "done", ""
    except Exception as e:
        delta = getattr(e, "delta", None)
        if delta:
            return "asks", "; ".join(f"{k.replace('_', ' ')}: {', '.join(v)}" for k, v in delta.items())[:300]
        log.warning("Pip: the update did not go through: %s", e)
        # a scan or new dependencies are for the owner to look at on the computer; never pushed through from here
        return ("look" if getattr(e, "failure_class", "") in ("scan_blocked", "deps_declined") else "failed"), ""
