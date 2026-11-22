"""Read a single game's archive or local model folder without loading the default game's index."""
from __future__ import annotations

from contextlib import contextmanager
from hashlib import sha256
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

from core.game_profiles import archive_dir, home, read_key

ASSETS = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1])) / "assets"
FORMATS = {".glb", ".gltf", ".obj", ".uemodel"}


def mapping_for(profile):
    if profile.mapping:
        return Path(profile.mapping)
    if profile.engine == "GAME_UE5_3" and Path(profile.root).name.casefold() == "thereexistsnobody":
        return ASSETS / "mappings" / "Engine-5.3.usmap"
    return None


def check_cancel(cancel):
    if cancel():
        raise InterruptedError("已取消")


@contextmanager
def atomic_file(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, suffix=path.suffix)
    os.close(fd)
    try:
        yield Path(tmp)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)


def cache_dir(profile):
    if not re.fullmatch(r"[a-f0-9]{32}", profile.id):
        raise ValueError("档案标识无效")
    return home() / "profiles" / profile.id


def archive_state(profile, cancel):
    folder = archive_dir(profile.root)
    if not folder:
        raise ValueError("找不到 Unreal 资源包，请在游戏档案中检查安装目录。")
    mapping = mapping_for(profile)
    signature = sha256(b"VertexViewer-archive-3")
    signature.update(profile.engine.encode())
    signature.update(profile.secret)
    def stamp(f):
        s = f.stat()
        signature.update(f"{f}|{s.st_size}|{s.st_mtime_ns}\n".encode())
    for f in sorted(folder.rglob("*")):
        check_cancel(cancel)
        if f.suffix.lower() in (".pak", ".utoc", ".ucas"):
            stamp(f)
    if mapping:
        if not mapping.is_file():
            raise ValueError("档案中的 .usmap 已移动，请重新选择。")
        # One-file builds extract bundled mappings to a different path each launch.
        with mapping.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                check_cancel(cancel)
                signature.update(block)
    return folder, mapping, cache_dir(profile) / signature.hexdigest()[:24]


def bridge(command, output, profile, folder, mapping, cancel, asset=""):
    check_cancel(cancel)
    req = dict(engine=profile.engine, paks=str(folder), key=read_key(profile),
               mapping=str(mapping or ""), asset=asset)
    process = subprocess.Popen([str(ASSETS / "animation/VertexViewer.AnimationBridge.exe"), command, str(output)],
                               stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    payload = json.dumps(req).encode("utf-8")
    try:
        while True:
            check_cancel(cancel)
            try:
                _, error = process.communicate(input=payload, timeout=.25)
                break
            except subprocess.TimeoutExpired:
                payload = None
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()
    if process.returncode:
        detail = re.sub(r"(?i)(?:0x)?[a-f0-9]{64}", "••••", error.decode("utf8", errors="replace"))
        if "MappingException" in detail or "unversioned properties" in detail:
            raise ValueError("此模型需要匹配的属性映射，请在游戏档案中选择该版本的 .usmap。")
        lines = [s.strip() for s in detail.splitlines() if s.strip() and not s.strip().startswith("at ")]
        raise ValueError((lines[0] if lines else "资源读取失败，请检查档案的目录、引擎版本和 AESKey。")[:400])


def scan(profile, cancel=lambda: False, *, refresh=False):
    if profile.kind == "files":
        root = Path(profile.root)
        if not root.is_dir():
            raise ValueError("找不到模型目录，请在游戏档案中重新选择。")
        rows = {}
        for file in root.rglob("*"):
            check_cancel(cancel)
            if file.suffix.lower() in FORMATS and file.is_file():
                rows[file.relative_to(root).as_posix()] = file.suffix[1:].upper()
        return dict(sorted(rows.items(), key=lambda row: row[0].casefold()))
    folder, mapping, cache = archive_state(profile, cancel)
    index = cache / "models.json"
    if not refresh and index.is_file():
        try:
            return json.loads(index.read_bytes())
        except (OSError, ValueError):
            pass
    with atomic_file(index) as tmp:
        bridge("game-index", tmp, profile, folder, mapping, cancel)
        assets = json.loads(tmp.read_bytes())
        check_cancel(cancel)
    return assets


def model(profile, asset, cancel=lambda: False):
    from core.custom_parts import read_model_file
    if profile.kind == "files":
        root = Path(profile.root).resolve(strict=True)
        source = (root / asset).resolve(strict=True)
        if not source.is_relative_to(root) or source.suffix.lower() not in FORMATS:
            raise ValueError("所选文件不属于当前档案")
        name = source.stem
    else:
        folder, mapping, cache = archive_state(profile, cancel)
        name = asset.rsplit(".", 1)[-1]
        source = cache / (sha256(asset.encode()).hexdigest() + ".glb")
        if not source.is_file():
            with atomic_file(source) as tmp:
                bridge("game-model", tmp, profile, folder, mapping, cancel, asset)
                check_cancel(cancel)
    check_cancel(cancel)
    bundle = read_model_file(source, name)
    if source.suffix.lower() == ".glb":
        bundle.original_glb = str(source)
    return bundle


def save_glb(bundle, path):
    original = getattr(bundle, "original_glb", "")
    if original and Path(original).resolve() == Path(path).resolve():
        return str(path)
    with atomic_file(path) as tmp:
        if original:
            shutil.copyfile(original, tmp)
        else:
            from exporters import export_static_glb
            export_static_glb(bundle, tmp)
    return str(path)
