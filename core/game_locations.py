"""Locate the native game without initializing model loading or writing settings."""
import json
import os
import sys
from typing import Optional


_DEFAULT_GAMES = [
    r"G:\Game\Game",
    r"D:\Game\Game",
    r"E:\Game\Game",
    r"C:\Game\Game",
    r"D:\Program Files\Game\Game",
]


def _paks_under(root: str) -> Optional[str]:
    for sub in ("", "Game", "DeltaForce"):
        p = os.path.join(root, sub, "DeltaForce", "Content", "Paks")
        if os.path.isdir(p):
            return p
        p2 = os.path.join(root, sub, "Content", "Paks")
        if os.path.isdir(p2):
            return p2
    return None


def _pak_files(paks: str) -> list:
    try:
        return [e for e in os.scandir(paks)
                if e.is_file() and e.name.lower().endswith(".pak")]
    except OSError:
        return []


def _pak_score(paks: str) -> tuple:
    """(pak 个数, pak 总字节)。个数优先：装了全量包的机器一定比残包多。"""
    files = _pak_files(paks)
    total = 0
    for e in files:
        try:
            total += e.stat().st_size
        except OSError:
            pass
    return (len(files), total)


_LEGACY_CONFIGS = [
    os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                 "DFViewer", "config.json"),
    os.path.join(os.environ.get("LOCALAPPDATA") or os.path.expanduser("~"),
                 "DFMapViewer", "config.json"),
]


def _candidate_roots(cfg) -> list:
    """所有可能是游戏安装根的分支：环境变量、配置、旧版配置、默认路径、盘符扫出来的。"""
    env = os.environ.get("VERTEXVIEWER_GAME")
    cands: list = []

    def _add(path) -> None:
        if not path:
            return
        try:
            path = os.path.abspath(path)
        except (OSError, ValueError):
            return
        if path not in cands:
            cands.append(path)

    _add(env)
    _add(cfg.get("game_root"))
    # 旧版（改名前）配置里记着的安装根：用户从旧版升级上来时，那才是全量安装
    for legacy in _LEGACY_CONFIGS:
        try:
            with open(legacy, encoding="utf-8") as fh:
                _add(json.load(fh).get("game_root"))
        except Exception:                                          # noqa: BLE001
            pass
    for cached in (cfg.get("known_roots") or []):
        _add(cached)
    for root in _DEFAULT_GAMES:
        _add(root)
    for drive in "CDEFGHIJ":
        base = drive + ":\\"
        if not os.path.isdir(base):
            continue
        for name in ("Game", "DeltaForce", "Games\\Game",
                     "Steam\\steamapps\\common\\Game"):
            root = os.path.join(base, name)
            _add(root)
            _add(os.path.join(root, "Game"))
        for found in _scan_drive_for_game(base):
            _add(found)
    return cands


def find_game_root(cfg, write_config=None) -> Optional[str]:
    """返回安装根（其下某一层有 Content\\Paks）。

    以前是「第一个命中就返回」，结果配置里记着一个只装了 9 个 pak 的残包时，
    隔壁 61G 的全量安装永远轮不到，模型库里就只剩一小撮资产。
    现在把候选都称一遍挑 pak 最多的；候选都像残包时再深度扫第三层，
    并在配置里的目录明显更少时自动改配置。
    """
    explicit = os.environ.get("VERTEXVIEWER_GAME")
    if explicit and _paks_under(explicit):
        return os.path.abspath(explicit)
    saved = cfg.get("game_root")
    best, best_root = (0, 0), None
    saved_score = (0, 0)
    for root in _candidate_roots(cfg):
        paks = _paks_under(root)
        if not paks:
            continue
        score = _pak_score(paks)
        if saved and os.path.abspath(saved) == root:
            saved_score = score
        if score > best:
            best, best_root = score, root
    if not best_root or best[0] < 20:
        # 只找到残包：完整版常常装在 `盘:\\WeGameApps\\rail_apps\\<游戏>`（三层），
        # 两层扫描看不到。这时才付一次深度扫描的代价，结果缓存进配置的 known_roots。
        deep: list = []
        for drive in "CDEFGHIJ":
            base = drive + ":\\"
            if os.path.isdir(base):
                deep.extend(_deep_scan_for_game(base))
        for root in deep:
            paks = _paks_under(root)
            if not paks:
                continue
            score = _pak_score(paks)
            if score > best:
                best, best_root = score, root
        if deep and write_config:
            try:
                cfg["known_roots"] = sorted(set(deep))
                write_config(cfg)
            except Exception as exc:                                # noqa: BLE001
                print("[loader] config write failed: %s" % exc, file=sys.stderr)
    if not best_root:
        return None
    # 只有「明显更全」才自动切换，别把用户手动指定的目录抢掉
    if write_config and saved and os.path.abspath(saved) != best_root:
        if best[0] >= 20 and best[0] >= saved_score[0] * 2:
            print("[loader] 自动改用资源更全的游戏目录：%s（%d 个 pak；配置里的 %s 只有 %d 个）"
                  % (best_root, best[0], saved, saved_score[0]), file=sys.stderr)
            try:
                cfg["game_root"] = best_root
                write_config(cfg)
            except Exception as exc:                                # noqa: BLE001
                print("[loader] config write failed: %s" % exc, file=sys.stderr)
    return best_root


_SKIP_SCAN_DIRS = {"$recycle.bin", "system volume information", "windows", "program files",
                   "program files (x86)", "programdata", "recovery", "perflogs", "intel",
                   "amd", "nvidia", "temp", "tmp"}


def _scan_drive_for_game(base: str) -> list:
    """在盘符根下扫两层目录，返回所有含 DeltaForce/Content/Paks 的目录。"""
    found: list = []
    try:
        tops = [e for e in os.scandir(base) if e.is_dir()]
    except OSError:
        return found
    tops = [e for e in tops if e.name.lower() not in _SKIP_SCAN_DIRS]
    for top in tops:
        if _paks_under(top.path):
            found.append(top.path)
    for top in tops:
        try:
            subs = [e for e in os.scandir(top.path) if e.is_dir()]
        except OSError:
            continue
        if len(subs) > 400:
            continue
        for sub in subs:
            if _paks_under(sub.path):
                found.append(sub.path)
    return found


def _deep_scan_for_game(base: str, max_dirs: int = 24000) -> list:
    """扫到第三层目录（盘:\\WeGameApps\\rail_apps\\<游戏>）。

    只在浅层候选都不像完整安装时调用一次，结果写进配置的 known_roots，
    下次启动直接用它，不会每次都扫。
    """
    found: list = []
    seen = 0

    def _take(path: str, cap: int) -> list:
        nonlocal seen
        try:
            subs = [e for e in os.scandir(path) if e.is_dir()]
        except OSError:
            return []
        if len(subs) > cap:
            return []
        out = []
        for e in subs:
            seen += 1
            if seen > max_dirs:
                break
            if e.name.lower() in _SKIP_SCAN_DIRS:
                continue
            out.append(e.path)
        return out

    for top in _take(base, 400):
        if _paks_under(top):
            found.append(top)
            continue
        for mid in _take(top, 400):
            if _paks_under(mid):
                found.append(mid)
                continue
            for leaf in _take(mid, 200):
                if _paks_under(leaf):
                    found.append(leaf)
    return found


