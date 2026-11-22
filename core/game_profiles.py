"""Game profile settings and Windows user-bound credentials."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import re
import sqlite3
import uuid


def home():
    return Path(os.getenv("LOCALAPPDATA") or Path.home()) / "VertexViewer"


@dataclass(frozen=True)
class Profile:
    id: str
    name: str
    kind: str
    root: str = ""
    engine: str = ""
    mapping: str = ""
    secret: bytes = field(default=b"", repr=False)


def native_settings():
    try:
        config = json.loads((home() / "config.json").read_text(encoding="utf-8-sig"))
        return config if isinstance(config, dict) else {}
    except (ValueError, OSError):
        return {}


def builtin():
    return Profile("builtin", "三角洲行动", "native", native_settings().get("game_root", ""))


def _db():
    base = home()
    base.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(base / "game-profiles.sqlite3", timeout=10)
    db.execute("""CREATE TABLE IF NOT EXISTS profiles(id TEXT PRIMARY KEY, name TEXT NOT NULL,
        kind TEXT NOT NULL, root TEXT NOT NULL, engine TEXT, mapping TEXT, secret BLOB)""")
    db.execute("CREATE TABLE IF NOT EXISTS prefs(k TEXT PRIMARY KEY,v TEXT)")
    return db


def profiles():
    with closing(_db()) as db:
        rows = db.execute("SELECT id,name,kind,root,engine,mapping,secret FROM profiles ORDER BY name COLLATE NOCASE")
        return [builtin(), *(Profile(*row) for row in rows)]


def active_id():
    with closing(_db()) as db:
        row = db.execute("SELECT v FROM prefs WHERE k='active'").fetchone()
    return row[0] if row else ""


def onboarding_complete():
    with closing(_db()) as db:
        return db.execute("SELECT 1 FROM prefs WHERE k='profile_welcome'").fetchone() is not None


def remember(profile, *, activate=False, welcomed=False):
    with closing(_db()) as db, db:
        if profile.kind != "native":
            if not re.fullmatch(r"[0-9a-f]{32}", profile.id):
                raise ValueError("游戏档案标识无效")
            db.execute("""INSERT INTO profiles VALUES(?,?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                name=excluded.name,kind=excluded.kind,root=excluded.root,engine=excluded.engine,
                mapping=excluded.mapping,secret=excluded.secret""",
                (profile.id, profile.name, profile.kind, profile.root, profile.engine, profile.mapping, profile.secret))
        if activate:
            db.execute("INSERT OR REPLACE INTO prefs VALUES('active',?)", (profile.id,))
        if welcomed:
            db.execute("INSERT OR REPLACE INTO prefs VALUES('profile_welcome','1')")


def seal_key(value):
    if not value.strip():
        return b""
    value = value.strip().removeprefix("0x").removeprefix("0X")
    if not re.fullmatch(r"[0-9a-fA-F]{64}", value):
        raise ValueError("AESKey 应包含 64 个十六进制字符，可带 0x 前缀。")
    import win32crypt
    return win32crypt.CryptProtectData(("0x" + value).encode(), "VertexViewer", None, None, None, 1)


def read_key(profile):
    if not profile.secret:
        return ""
    import win32crypt
    try:
        return win32crypt.CryptUnprotectData(profile.secret, None, None, None, 1)[1].decode()
    except Exception as exc:
        raise ValueError("无法用当前 Windows 账户读取此档案的密钥，请在档案中重新输入。") from exc


def archive_dir(root):
    if not root or not Path(root).is_dir():
        return None
    base = Path(root)
    candidates = [base, base / "Content/Paks", *sorted(base.glob("*/Content/Paks"))]
    for folder in candidates:
        if folder.is_dir() and any(f.suffix.lower() in (".pak", ".utoc") for f in folder.iterdir()):
            return folder
    return None


PRESETS = {"Hello Neighbor Alpha 4": "GAME_UE4_15", "ThereExistsNobody": "GAME_UE5_3"}


def detect_engine(root):
    base = Path(root)
    for folder, version in PRESETS.items():
        if folder.casefold() == base.name.casefold():
            return version
    try:
        config = json.loads((base / "Engine/Build/Build.version").read_text(encoding="utf-8-sig"))
        return f"GAME_UE{int(config['MajorVersion'])}_{int(config['MinorVersion'])}"
    except (OSError, ValueError, KeyError):
        return ""


def discover_installs():
    import string
    libs = set()
    for letter in string.ascii_uppercase:
        drive = Path(f"{letter}:/")
        for sub in ("Steam", "SteamLibrary", "Program Files (x86)/Steam"):
            path = drive / sub
            if (path / "steamapps").is_dir():
                libs.add(path)
    try:
        import winreg
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, r"Software\Valve\Steam") as k:
            libs.add(Path(winreg.QueryValueEx(k, "SteamPath")[0]))
    except OSError:
        pass
    for path in tuple(libs):
        try:
            vdf = (path / "steamapps/libraryfolders.vdf").read_text(encoding="utf-8-sig")
            libs.update(Path(p.replace("\\\\", "\\")) for p in re.findall(r'"path"\s+"([^"]+)"', vdf))
        except OSError:
            continue
    candidates = sorted({lib / "steamapps/common" / name for lib in libs for name in PRESETS})
    return [new_profile(str(p)) for p in candidates if p.is_dir()]


def new_profile(root=""):
    name = Path(root).name
    return Profile(uuid.uuid4().hex, name, "unreal" if archive_dir(root) else "files",
                   root, detect_engine(root) if root else "")


def game_executables(profile):
    if profile.kind == "native":
        return None
    if profile.kind != "unreal":
        return set()
    archive = archive_dir(profile.root)
    if not archive:
        return set()
    shipping = archive.parent.parent / "Binaries/Win64"
    names = {p.name.casefold() for p in shipping.glob("*-Win64-Shipping.exe")}
    names.update({name.removesuffix("-win64-shipping.exe") + ".exe" for name in names})
    project = archive.parent.parent.name.lower()
    for candidate in (project, Path(profile.root).name.lower().replace(" ", "")):
        names.add(candidate + ".exe")
    return names
