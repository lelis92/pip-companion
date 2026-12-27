"""Signed releases: only what the maintainer's key signed is installed, exactly, and nothing else gets in."""
import re
import asyncio, importlib.util, json, logging, os, shutil, subprocess, sys, types
from pathlib import Path
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[1]
pkg = sys.modules.get("pipc") or types.ModuleType("pipc"); pkg.__path__ = [str(ROOT)]; sys.modules["pipc"] = pkg
from pipc import renew, signed  # noqa: E402

GIT = ["git", "-c", "user.email=t@example.org", "-c", "user.name=t", "-c", "init.defaultBranch=main", "-c", "commit.gpgsign=false"]


def pub(k) -> str:
    return signed.b64(k.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw))


KEY, OTHER, SPARE = Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate(), Ed25519PrivateKey.generate()


def fields(**k) -> dict:
    return {"v": 1, "half": "hermes", "name": "pip-companion", "version": "9.0.0", "commit": "a" * 40, "files": "b" * 64,
            "installed": "b" * 64, "made": "2026-12-27T00:00:00Z", "sequence": 5} | k


def git(*a, cwd=None) -> str:
    return subprocess.run([*GIT, *a], cwd=cwd, check=True, capture_output=True, text=True).stdout.strip()


def repo(path: Path, files: dict) -> str:
    path.mkdir(parents=True, exist_ok=True)
    if not (path / ".git").exists():
        git("init", "-q", str(path))
    for name, body in files.items():
        p = path / name; p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(body if isinstance(body, bytes) else body.encode())
    git("add", "-A", cwd=path); git("commit", "-q", "-m", "c", "--allow-empty", cwd=path)
    return git("rev-parse", "HEAD", cwd=path)


# ---- the statement

def test_only_the_maintainers_signature_counts():
    keys = (pub(KEY), pub(SPARE))
    st = signed.read(signed.make(fields(), KEY), "hermes", keys)
    assert st["version"] == "9.0.0" and st["sequence"] == 5
    assert signed.read(signed.make(fields(), SPARE), "hermes", keys)["commit"] == "a" * 40, "the second key slot works too"
    for blob, why in [(signed.make(fields(), OTHER), "not signed"), (None, "no release"), (b"", "no release"),
                      (signed.make(fields(), KEY)[:60], "arrive whole"), (b"x" * 5000, "too long"),
                      (signed.make(fields(half="codex", name="pip-codex"), KEY), "not for this half"),
                      (signed.make(fields(commit="main"), KEY), "not for this half"),
                      (signed.make(fields(sequence=True), KEY), "not for this half")]:
        with pytest.raises(signed.Refused, match=why):
            signed.read(blob, "hermes", keys)
    with pytest.raises(signed.Refused, match="not signed"):
        signed.read(signed.make(fields(), KEY), "hermes", ())  # no key in the code: nothing is ever accepted
    outer = json.loads(signed.make(fields(), KEY)); other = json.loads(signed.make(fields(version="9.9.9"), KEY))
    outer["statement"] = other["statement"]  # a signature moved onto another statement
    with pytest.raises(signed.Refused, match="not signed"):
        signed.read(json.dumps(outer).encode(), "hermes", keys)
    assert signed.KEYS == renew.signed.KEYS


def test_an_old_statement_again_is_refused(tmp_path):
    ledger = tmp_path / "signed.json"; keys = (pub(KEY),)
    first = signed.read(signed.make(fields(sequence=7), KEY), "hermes", keys)
    signed.check_sequence(first, ledger); signed.remember(first, ledger)
    signed.check_sequence(first, ledger)  # the same one again is fine: nothing new
    with pytest.raises(signed.Refused, match="older"):
        signed.check_sequence(signed.read(signed.make(fields(sequence=6), KEY), "hermes", keys), ledger)
    assert signed.seen(ledger, "codex") == 0
    ro = tmp_path / "ro"; ro.mkdir(); ro.chmod(0o500)
    try:
        signed.remember(first, ro / "signed.json")  # a read-only disk costs only the note
    finally:
        ro.chmod(0o700)


def test_digest_is_the_same_from_git_and_from_disk(tmp_path):
    files = {"plugin.yaml": "version: 1.0.0\n", "a/b.py": "print(1)\r\n", ".gitattributes": "* -text\n", "icons.json": b"\x00\x01"}
    sha = repo(tmp_path / "r", files)
    d = signed.digest_git(tmp_path / "r", sha)
    assert d == signed.digest(tmp_path / "r"), ".git is left out, the bytes are the same"
    (tmp_path / "r" / "__pycache__").mkdir(); (tmp_path / "r" / "__pycache__" / "x.pyc").write_bytes(b"1")
    assert signed.digest(tmp_path / "r") == d
    assert signed.digest_git(tmp_path / "r", sha, "a/") == signed.digest(tmp_path / "r" / "a", "a/") != d
    (tmp_path / "r" / "a" / "b.py").write_text("print(2)\n")
    assert signed.digest(tmp_path / "r") != d, "one changed byte changes it"
    (tmp_path / "r" / "a" / "b.py").write_bytes(b"print(1)\r\n"); (tmp_path / "r" / "l").symlink_to("/etc/passwd")
    with pytest.raises(signed.Refused, match="link"):
        signed.digest(tmp_path / "r")


def test_fetch_takes_exactly_the_commit(tmp_path):
    a = repo(tmp_path / "src", {"x": "1"}); b = repo(tmp_path / "src", {"x": "2"})
    got = signed.fetch((tmp_path / "src").as_uri(), a, tmp_path)
    assert signed.digest_git(got, a) == signed.digest_git(tmp_path / "src", a) != signed.digest_git(tmp_path / "src", b)
    with pytest.raises(signed.Refused):
        signed.fetch((tmp_path / "src").as_uri(), "1" * 40, tmp_path)


# ---- the add-on's updater, with Hermes' installer standing in

class Hermes:
    """The parts of Hermes the add-on's updater uses, behaving like Hermes: a clone at the commit, the before-swap
    check on it, then the tree takes the place of the old one and the install is recorded as held at that commit."""

    def __init__(self, tmp: Path, source: str, rev: str):
        self.dir = tmp / "plugins"; self.target = self.dir / "pip-companion"; self.auto, self.skew, self.live, self.calls = True, None, [], []
        git("clone", "-q", source, str(self.target)); git("checkout", "-q", rev, cwd=self.target)
        self.meta = {"pip-companion": {"pinned": False, "revision": rev, "source": source}}
        e = Exception

        class PluginOperationError(e):
            failure_class = "other"

            def __init__(self, msg, failure_class="other"):
                super().__init__(msg); self.failure_class = failure_class
        self.Err = PluginOperationError
        m = {}
        m["gateway"] = types.ModuleType("gateway"); m["gateway.code_skew"] = types.SimpleNamespace(detect_code_skew=lambda: self.skew)
        m["hermes_cli"] = types.ModuleType("hermes_cli")
        m["hermes_cli.plugins_cadence"] = types.SimpleNamespace(auto_apply_enabled=lambda: self.auto)
        m["hermes_cli.plugins_cmd"] = types.SimpleNamespace(
            _user_installed_plugin_dir=lambda n: self.target if self.target.exists() else None, _read_install_metadata=lambda: self.meta,
            _install_plugin_core=self.install, PluginOperationError=PluginOperationError)
        m["hermes_cli.plugins_auto_update"] = types.SimpleNamespace(unattended_gate=lambda n, t: self.gate)
        m["hermes_cli.plugins_cmd_catalog"] = types.SimpleNamespace(_local_changes=self.changes, _carry_user_files=lambda old, new, local: [])
        m["hermes_cli.plugins_transaction"] = types.SimpleNamespace(consent_turning_on=lambda *a, **k: None)
        m["hermes_cli.plugins_activation"] = types.SimpleNamespace(load_and_go_live=self.live.append)
        m["hermes_cli"].plugins_cmd = m["hermes_cli.plugins_cmd"]
        self.modules = m

    def gate(self, manifest, tree):
        if (tree / "new_tool.py").exists() and not (self.target / "new_tool.py").exists():
            e = Exception("adds"); e.delta = {"tools": ["new_tool"]}  # as Hermes' RepinConsentRequired
            raise e

    def changes(self, target):
        out = git("status", "--porcelain", cwd=target)
        return [], [line[3:] for line in out.splitlines() if not line.startswith("??")]

    def install(self, source, *, force, accept_caution, ref, before_swap):
        self.calls.append(ref); tmp = self.dir / ".install-x"; shutil.rmtree(tmp, ignore_errors=True)
        try:
            git("clone", "-q", "--no-checkout", source, str(tmp)); git("checkout", "-q", ref, cwd=tmp)
            manifest = {k: v.strip() for k, v in (line.split(":", 1) for line in (tmp / "plugin.yaml").read_text().splitlines() if ":" in line)}
            before_swap(manifest, tmp)
            shutil.rmtree(self.target); tmp.rename(self.target)
            self.meta["pip-companion"] = {"pinned": True, "revision": ref, "source": source}
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


@pytest.fixture
def hermes(tmp_path, monkeypatch):
    src = tmp_path / "mirror"
    old = repo(src, {"plugin.yaml": "name: pip-companion\nversion: 1.0.0\n", "renew.py": "old\n", ".gitattributes": "* -text\n"})
    h = Hermes(tmp_path, src.as_uri(), old)
    for k, v in h.modules.items():
        monkeypatch.setitem(sys.modules, k, v)
    monkeypatch.setattr(renew, "VERSION", "1.0.0"); h.src, h.old = src, old
    return h


def release(h, files, version="1.1.0", seq=2, key=KEY, **k):
    sha = repo(h.src, {"plugin.yaml": f"name: pip-companion\nversion: {version}\n", **files})
    d = signed.digest_git(h.src, sha)
    return sha, signed.read(signed.make(fields(version=version, commit=sha, files=d, installed=d, sequence=seq) | k, key), "hermes", (pub(KEY),))


def test_the_signed_commit_is_installed_and_held_there(hermes):
    sha, st = release(hermes, {"renew.py": "new\n"})
    repo(hermes.src, {"renew.py": "pushed by someone else\n"})  # main moves on, unsigned
    assert renew.wanted(st) and renew.apply(st) == ("done", "")
    assert (hermes.target / "renew.py").read_text() == "new\n" and hermes.meta["pip-companion"] == {"pinned": True, "revision": sha, "source": hermes.src.as_uri()}
    assert hermes.live == ["pip-companion"] and hermes.calls == [sha]
    renew.VERSION = "1.1.0"; assert not renew.wanted(st), "held at the signed commit: nothing more to do"


def test_the_first_signed_version_that_came_from_the_branch_is_held_without_a_reload(hermes):
    sha, st = release(hermes, {"renew.py": "new\n"}, version="1.0.0")
    git("checkout", "-q", "main", cwd=hermes.target); git("pull", "-q", cwd=hermes.target)  # the old way: Hermes followed main
    hermes.meta["pip-companion"]["revision"] = sha
    assert renew.wanted(st) and renew.apply(st) == ("held", "") and hermes.live == []
    assert hermes.meta["pip-companion"]["pinned"] and not renew.wanted(st)


def test_files_that_are_not_the_signed_ones_never_land(hermes):
    sha, st = release(hermes, {"renew.py": "new\n"})
    bad = dict(st, files="0" * 64)  # as if the commit held other files than the maintainer signed
    assert renew.apply(bad) == ("refused", "the fetched files are not the signed ones")
    assert (hermes.target / "renew.py").read_text() == "old\n" and not hermes.meta["pip-companion"]["pinned"] and hermes.live == []
    hermes.auto = False; assert renew.apply(st) == ("off", ""), "Hermes' own switch for plugin updates still rules"
    hermes.auto, hermes.skew = True, "hermes moved"; assert renew.apply(st) == ("later", "")


def test_new_powers_and_local_edits_wait(hermes):
    sha, st = release(hermes, {"renew.py": "new\n", "new_tool.py": "x\n"})
    assert renew.apply(st) == ("asks", "tools: new_tool") and (hermes.target / "renew.py").read_text() == "old\n"
    assert renew.apply(st, yes=True) == ("done", "") and (hermes.target / "new_tool.py").exists()
    sha2, st2 = release(hermes, {"renew.py": "newer\n"}, version="1.2.0", seq=3)
    (hermes.target / "renew.py").write_text("edited by hand\n")
    assert renew.apply(st2) == ("failed", "the add-on's files were changed on this computer")
    assert (hermes.target / "renew.py").read_text() == "edited by hand\n"


def test_trouble_is_written_once(tmp_path, monkeypatch, caplog):
    from pipc.adapter import PipAdapter
    sv = types.SimpleNamespace(data_dir=tmp_path, settings=types.SimpleNamespace(get=lambda k, d=None: False), profiles=types.SimpleNamespace(active="default"))
    ad = PipAdapter(sv); ad.store.save_device({"secret": "x", "relay": "http://127.0.0.1:9", "phone": "p", "at": 0})
    told = []; monkeypatch.setattr(ad, "_tell", lambda b, push=False: told.append(b))
    monkeypatch.setattr(signed, "KEYS", (pub(KEY),))
    blobs = {"now": signed.make(fields(sequence=9), OTHER)}
    monkeypatch.setattr(signed, "get", lambda url, timeout=20: blobs["now"])
    monkeypatch.setattr(renew, "apply", lambda *a, **k: pytest.fail("nothing unsigned is ever applied"))

    async def go():
        job = asyncio.create_task(ad._keep())
        for _ in range(4):
            ad.nudge.set(); await asyncio.sleep(.2)
        blobs["now"] = signed.make(fields(sequence=9), KEY)[:50]  # a cut-off answer
        ad.nudge.set(); await asyncio.sleep(.2)
        job.cancel(); await asyncio.gather(job, return_exceptions=True)
    with caplog.at_level(logging.WARNING):
        asyncio.run(go())
    lines = [r.getMessage() for r in caplog.records if "update" in r.getMessage()]
    assert len(lines) == 2 and "not signed by the maintainer" in lines[0] and "arrive whole" in lines[1], lines
    assert told == [] and ad.news == {}, "the phone hears nothing about it"


# ---- the maintainer's signing command

SIGN = ROOT.parent / "sign.py"
needs_sign = pytest.mark.skipif(not SIGN.exists(), reason="sign.py lives next to the add-on only in the main repository")


def run_sign(*a, env=None, ok=True):
    p = subprocess.run([sys.executable, "-I", str(SIGN), *a], capture_output=True, text=True, env=os.environ | (env or {}), stdin=subprocess.DEVNULL)
    assert (p.returncode == 0) == ok, p.stdout + p.stderr
    return p.stdout + p.stderr


def keyed(text: str, *keys: str) -> str:
    return re.sub(r"KEYS: tuple\[str, \.\.\.\] = \([^)]*\)", lambda _: f"KEYS: tuple[str, ...] = {tuple(keys)!r}", text, count=1)


@needs_sign
def test_signing_from_a_tag(tmp_path):
    keyfile = tmp_path / "home" / "keys" / "release-key.pem"; env = {"PIP_RELEASE_KEY": str(keyfile)}
    out = run_sign("key", env=env)
    assert keyfile.stat().st_mode & 0o777 == 0o600 and "PRIVATE" not in out and keyfile.read_text() not in out
    public = out.split("Public key: ")[1].split()[0]
    run_sign("key", env=env, ok=False)  # made once
    base = (ROOT / "signed.py").read_text(); code = keyed(base, public)
    pub_repo, mirror = tmp_path / "pub", tmp_path / "mirror"
    repo(pub_repo, {"addon/plugin.yaml": "name: pip-companion\nversion: 2.0.0\n", "addon/signed.py": code, "addon/a.py": "1\n", "README.md": "x"})
    git("tag", "v1.0.0", cwd=pub_repo)
    assert "inside the repository" in run_sign("key", env={"PIP_RELEASE_KEY": str(pub_repo / "k.pem")}, ok=False)
    repo(mirror, {"plugin.yaml": "name: pip-companion\nversion: 2.0.0\n", "signed.py": code, "a.py": "2\n", ".gitignore": "*.pyc\n"})
    outdir = tmp_path / "signed"; args = ["release", "v1.0.0", "hermes", "--public", str(pub_repo), "--mirror", str(mirror), "--out", str(outdir)]
    assert "is not v1.0.0's addon/" in run_sign(*args, env=env, ok=False) and not outdir.exists()
    m = repo(mirror, {"a.py": "1\n"})
    keyfile.chmod(0o644); assert "read by others" in run_sign(*args, env=env, ok=False); keyfile.chmod(0o600)
    run_sign(*args, env=env)
    st = signed.read((outdir / "hermes.json").read_bytes(), "hermes", (public,))
    assert st["commit"] == m and st["version"] == "2.0.0" and st["files"] == st["installed"] == signed.digest(mirror) and st["sequence"] == 1
    assert "not newer" in run_sign(*args, env=env, ok=False)
    repo(pub_repo, {"addon/plugin.yaml": "name: pip-companion\nversion: 2.1.0\n", "addon/signed.py": keyed(base)}); git("tag", "v1.1.0", cwd=pub_repo)
    repo(mirror, {"plugin.yaml": "name: pip-companion\nversion: 2.1.0\n", "signed.py": keyed(base)})
    assert "trusts no key" in run_sign(*args[:1], "v1.1.0", *args[2:], env=env, ok=False)
    repo(pub_repo, {"addon/signed.py": keyed(base, pub(OTHER))}); git("tag", "v1.1.1", cwd=pub_repo); repo(mirror, {"signed.py": keyed(base, pub(OTHER))})
    assert "does not trust this key" in run_sign(*args[:1], "v1.1.1", *args[2:], env=env, ok=False)
    repo(pub_repo, {"addon/signed.py": keyed(base, public, pub(OTHER))}); git("tag", "v1.2.0", cwd=pub_repo); m2 = repo(mirror, {"signed.py": keyed(base, public, pub(OTHER))})
    run_sign(*args[:1], "v1.2.0", *args[2:], env=env)
    st2 = signed.read((outdir / "hermes.json").read_bytes(), "hermes", (public,))
    assert st2["sequence"] == 2 and st2["commit"] == m2 and st2["version"] == "2.1.0"
    (outdir / "hermes.json").unlink()  # even when the statement file is lost, the number keeps rising
    repo(pub_repo, {"addon/plugin.yaml": "name: pip-companion\nversion: 2.2.0\n"}); git("tag", "v1.3.0", cwd=pub_repo); repo(mirror, {"plugin.yaml": "name: pip-companion\nversion: 2.2.0\n"})
    run_sign(*args[:1], "v1.3.0", *args[2:], env=env)
    assert signed.read((outdir / "hermes.json").read_bytes(), "hermes", (public,))["sequence"] == 3
