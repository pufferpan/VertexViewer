"""`python -m app` entry point."""

from __future__ import annotations

import os
import sys
import traceback
from pathlib import Path

from core.gpu import apply_saved_preference
try:
    apply_saved_preference()
except OSError:
    pass  # Settings can still report the current renderer and retry the write.

from PySide6.QtCore import QRect


def _open_log():
    """打包版没有控制台，把 stdout/stderr 落到 %LOCALAPPDATA%\\VertexViewer\\logs\\startup.log。"""
    try:
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        logdir = os.path.join(base, "VertexViewer", "logs")
        os.makedirs(logdir, exist_ok=True)
        path = os.path.join(logdir, "startup.log")
        fh = open(path, "w", encoding="utf-8", buffering=1)
    except Exception:                                        # noqa: BLE001
        return None
    for name in ('stdout', 'stderr'):
        stream = getattr(sys, name, None)
        try:
            if stream is None:
                raise OSError('No console stream')
            os.fstat(stream.fileno())
            stream.flush()
        except (OSError, ValueError, AttributeError):
            setattr(sys, name, fh)
    return fh


def main(argv=None) -> int:
    argv = list(sys.argv if argv is None else argv)
    # The offscreen platform plugin looks for fonts in a bogus bundled dir;
    # point it at the real Windows font directory before Qt starts.
    if os.environ.get("QT_QPA_PLATFORM", "").lower() in ("offscreen", "minimal"):
        os.environ.setdefault("QT_QPA_FONTDIR", r"C:\Windows\Fonts")

    frozen = getattr(sys, "frozen", False)
    retried = os.environ.pop("VERTEXVIEWER_RUNTIME_RETRY", "") == "1" if frozen else False
    log = _open_log() if frozen else None
    try:
        return _run(argv, log)
    except BaseException as exc:                             # noqa: BLE001
        if log is not None:
            traceback.print_exc(file=log)
            log.flush()
        if frozen and sys.platform == "win32" and _numpy_file_missing(exc, sys._MEIPASS):
            if not retried:
                import subprocess
                env = dict(os.environ, PYINSTALLER_RESET_ENVIRONMENT="1", VERTEXVIEWER_RUNTIME_RETRY="1")
                try:
                    subprocess.Popen([sys.executable, *argv[1:]], env=env)
                    return 0
                except OSError:
                    if log is not None:
                        traceback.print_exc(file=log)
            from PySide6.QtWidgets import QApplication, QMessageBox
            app = QApplication.instance() or QApplication(argv)
            QMessageBox.critical(None, "模型组件加载失败",
                                 "无法从此 EXE 恢复 NumPy 模型组件。请重新复制完整的 VertexViewer.exe 后启动。")
            return 1
        raise


def _numpy_file_missing(exc, bundle):
    """Retry only when the reported extension has disappeared from this extraction."""
    from importlib.machinery import EXTENSION_SUFFIXES
    while exc is not None:
        if isinstance(exc, ModuleNotFoundError) and exc.name == "numpy._core._multiarray_umath":
            directory = Path(bundle) / "numpy" / "_core"
            return not any((directory / ("_multiarray_umath" + suffix)).is_file() for suffix in EXTENSION_SUFFIXES)
        exc = exc.__cause__ or (None if exc.__suppress_context__ else exc.__context__)
    return False


def _run(argv, log=None) -> int:
    from PySide6.QtGui import QIcon
    from PySide6.QtWidgets import QApplication
    from app.startup_guard import allow_startup

    if sys.platform == "win32":
        from ctypes import windll
        windll.shell32.SetCurrentProcessExplicitAppUserModelID("PufferPan.VertexViewer")
    app = QApplication.instance() or QApplication(argv)
    app.setApplicationName("VertexViewer")
    app.setApplicationDisplayName("VertexViewer · 模型浏览器")
    app.setWindowIcon(QIcon(str(Path(__file__).resolve().parents[1] / "assets/vertexviewer.ico")))
    close_mode = app.quitOnLastWindowClosed()
    app.setQuitOnLastWindowClosed(False)
    try:
        from core import game_profiles as games
        from app.fluent_api import apply_fluent_theme, apply_dark_palette
        apply_fluent_theme(True)
        apply_dark_palette(app, True)
        bypass_wizard = bool(os.environ.get("VERTEXVIEWER_NOSPLASH_WIZARD")) or any(
            arg.startswith("--verify-") for arg in argv[1:])
        explicit = argv[2] if len(argv) >= 3 and argv[1] == "--game-profile" else ""
        active = explicit or games.active_id()
        profile = next((p for p in games.profiles() if p.id == active), None)
        welcomed = False
        if bypass_wizard and not explicit:
            profile = games.builtin()
        elif profile is None or (not explicit and
                                 (not games.onboarding_complete() or os.environ.get("VERTEXVIEWER_WIZARD") == "1")):
            from app.wizard import choose_profile
            show_card = not (os.environ.get("VERTEXVIEWER_NOSPLASH") or os.environ.get("VERTEXVIEWER_AUTOSHOT"))
            profile = choose_profile(current=active, skip_to=profile or games.builtin(), opening_card=show_card)
            if profile is None:
                return 0
            welcomed = True
        if explicit == "builtin" and len(argv) == 5 and argv[3] == "--profile-root":
            from dataclasses import replace
            profile = replace(profile, root=argv[4])
        targets = games.game_executables(profile)
        if not (allow_startup() if targets is None else allow_startup(targets)):
            return 0
        if profile.kind == "native":
            if profile.root and not bypass_wizard:
                os.environ["VERTEXVIEWER_GAME"] = profile.root
            from app.keyfile_dialog import ensure_keyfile
            if not ensure_keyfile():
                return 0
            if profile.root and not bypass_wizard:
                from core import loader
                loader.set_game_root(profile.root)
        if not bypass_wizard or explicit:
            games.remember(profile, activate=True, welcomed=welcomed)
    finally:
        app.setQuitOnLastWindowClosed(close_mode)
    if profile.kind != "native":
        from app.game_library_window import LibraryWindow
        window = LibraryWindow(profile)
        window.show()
        return app.exec()

    from app.fluent_api import (LEVEL_NAME, SOURCE, apply_dark_palette,
                                apply_fluent_theme)

    if log is not None:
        print(f"[vertexviewer] ui level={LEVEL_NAME} source={SOURCE}", file=log)
        try:
            from core import loader as _ld
            from core.version import stamp
            print(f"[vertexviewer] version={stamp()} frozen={getattr(sys, 'frozen', False)}",
                  file=log)
            print("[vertexviewer] " + _ld.search_report().replace("\n", " | "), file=log)
        except Exception as exc:                             # noqa: BLE001
            print(f"[vertexviewer] report failed: {exc}", file=log)

    # 贴图绑定策略（FModel 语义：只按模型/材质自己的目录找）默认开启，
    # 用户可以在「设置 → 材质」里关掉退回全局按名字猜。
    try:
        from core import loader as _loader

        _strict = (_loader._read_config() or {}).get("strict_dirs", True)
        _loader.set_strict_dirs(bool(_strict))
        if log is not None:
            print(f"[vertexviewer] strict_dirs={_loader.STRICT_DIRS}", file=log)
    except Exception:                                       # noqa: BLE001
        pass

    # 支持端排查用：VERTEXVIEWER_DIAG=1 启动就写一份诊断报告（不弹窗、不阻塞）
    if (os.environ.get("VERTEXVIEWER_DIAG") or "").strip() in ("1", "true", "yes"):
        # 延后 2.5s：太早写报告的话 Qt 还没起来，OpenGL 那一栏只能是「未测」；
        # 这时窗口也差不多好了，报告才拿得到显卡/驱动信息。
        def _write_diag() -> None:
            try:
                from core import diag as _diag0
                _p = _diag0.write_report()
                if log is not None:
                    print(f"[diag] 诊断报告 -> {_p}", file=log)
            except Exception:                               # noqa: BLE001
                pass
        try:
            from PySide6.QtCore import QTimer as _QT
            _QT.singleShot(2500, _write_diag)
        except Exception:                                   # noqa: BLE001
            _write_diag()

    # 未捕获异常自动落一份「崩溃-时间.txt」（带完整诊断报告），
    # 别人只要把 logs 里那个文件发回来就能定位，不用来回问。
    try:
        from core import diag as _diag
        _diag.install_excepthook()
    except Exception:                                       # noqa: BLE001
        pass

    try:
        apply_fluent_theme(True)
        apply_dark_palette(app, True)
    except Exception:                                       # noqa: BLE001
        if log is not None:
            traceback.print_exc(file=log)
        print("[vertexviewer] theme failed", file=log or sys.stderr)

    if len(argv)==3 and argv[1]=='--verify-character-studio':
        from tools.verify_character_studio import run
        return run(argv[2])
    if len(argv) == 3 and argv[1] == '--verify-melee-skins':
        from tools.verify_melee_skins import run
        return run(argv[2])
    if len(argv) == 3 and argv[1] == '--verify-operator-workflow':
        from tools.verify_melee_skins import run
        return run(argv[2], operators=True)
    if len(argv)==3 and argv[1]=='--verify-gpu-preview':
        from tools.verify_gpu_preview import run
        return run(argv[2])
    if len(argv)==4 and argv[1]=='--verify-action-studio':
        from tools.verify_action_studio import run
        return run(argv[2], argv[3])
    if len(argv)==4 and argv[1]=='--verify-gunsmith-bricks':
        from tools.verify_gunsmith_bricks import run
        return run(argv[2], argv[3])
    if len(argv)==4 and argv[1]=='--verify-weapon-events':
        from tools.verify_weapon_events import run
        return run(argv[2], argv[3])
    if len(argv)==4 and argv[1]=='--verify-gunsmith-inspection':
        from tools.verify_gunsmith_inspection import run
        return run(argv[2], argv[3])
    if len(argv)==3 and argv[1] in ('--verify-action-props', '--verify-coffee-props'):
        from tools.verify_action_props import run
        return run(argv[2], coffee=argv[1]=='--verify-coffee-props')
    if len(argv)==3 and argv[1]=='--verify-release':
        from tools.verify_release import run
        return run(argv[2])
    if len(argv)==3 and argv[1]=='--verify-inspection-hands':
        from tools.verify_inspection_hands import run
        return run(argv[2])
    if len(argv)==3 and argv[1]=='--verify-first-person':
        from tools.verify_first_person import run
        return run(argv[2])
    if len(argv)==3 and argv[1]=='--verify-credits':
        from tools.verify_credits import run
        return run(argv[2])

    from app.startup_audio import StartupAudio
    app._startup_audio=StartupAudio()
    app.aboutToQuit.connect(app._startup_audio.stop)
    app._startup_audio.play()

    from app.main_window import VertexViewerWindow

    # 小方框必须在**构造主窗口之前**亮出来：VertexViewerWindow 的构造函数要建整棵
    # 导航/模型库控件树（这里要好几秒），先建窗口再显示加载框的话，用户前几秒
    # 面对的是一片什么都没的桌面。
    splash = None
    if not os.environ.get("VERTEXVIEWER_NOSPLASH") and not os.environ.get("VERTEXVIEWER_AUTOSHOT"):
        try:
            from app.splash import SplashWindow
            from PySide6.QtWidgets import QApplication as _QApp

            splash = SplashWindow()
            splash.set_status("正在准备界面…")
            splash.center_on_screen()
            _QApp.processEvents()          # 立刻把这一帧画出来，别等构造函数跑完
        except Exception:                                    # noqa: BLE001
            if log is not None:
                traceback.print_exc(file=log)
            splash = None

    if splash is not None:
        # 让构造函数别急着弹「选游戏目录」，等展开完再问
        VertexViewerWindow._defer_game_dir = True

        # 索引放到后台线程先读：读的过程里进度条要能一条一条往上走，
        # 如果等构造函数里同步读，GUI 线程被占住，加载框就是一张冻住的黑卡。
        import threading as _threading

        from core import loader as _ld0

        _idx = {"done": False, "error": ""}

        def _warm_index():
            try:
                _ld0.index()
            except Exception as exc:                        # noqa: BLE001
                _idx["error"] = f"{type(exc).__name__}: {exc}"
            finally:
                _idx["done"] = True

        _threading.Thread(target=_warm_index, daemon=True, name="dfv-index").start()
        window = None
        # 同时持有 splash 的引用：FluentPy 的 theme 订阅挂在窗口上，
        # 对象一旦被回收就会对已释放的 C++ 对象回调并抛 RuntimeError。
        _splash_build = {"window": None, "splash": splash}
    else:
        window = VertexViewerWindow()
        _splash_build = {"window": window, "splash": splash}
    if splash is not None:
        try:
            splash.set_status("正在读取资产索引…")
        except Exception:                                    # noqa: BLE001
            pass
    if splash is not None:
        # 加载界面：屏幕正中一个小长方形，索引读完后展开成主窗口。
        # 截图/自检/离屏跑的时候用 VERTEXVIEWER_NOSPLASH=1 直接显示窗口。
        try:
            from PySide6.QtCore import QTimer as _QTimer
            from PySide6.QtWidgets import QApplication as _QApp

            import time as _time

            def _target_rect():
                from app import ui_scale as _ui
                win = _splash_build.get("window")
                want_w = win.width() if win is not None else 1500
                want_h = win.height() if win is not None else 940
                w, h = _ui.fit(want_w, want_h)      # 别硬撑 1200×780，小屏会被裁
                screen = _QApp.primaryScreen()
                area = screen.availableGeometry() if screen else QRect(0, 0, w, h)
                return QRect(area.center().x() - w // 2,
                             area.center().y() - h // 2, w, h)

            state = {"opened": False, "ticks": 0, "t0": _time.monotonic(),
                     "built": False, "scheduled": False}
            FADE_WAIT_MS = 220           # 展开 660ms + 淡出 130ms 之后
            MIN_SHOW = 0.75          # 至少露个脸，别一闪而过看不见动画

            def _build_window():
                """索引读完后才建主窗口：构造函数要建整棵控件树，会卡住 GUI。"""
                if state["built"]:
                    return
                state["built"] = True
                try:
                    # 别把「请享用这款软件吧！」盖掉：建窗口要卡住 GUI 一两秒，
                    # 这一两秒里屏幕上就停着那句话，正好。
                    if "请享用" not in getattr(splash, "_status", ""):
                        splash.set_status("正在构建界面…")
                    splash.set_fraction(1.0)
                    _QApp.processEvents()
                except Exception:                            # noqa: BLE001
                    pass
                _splash_build["window"] = VertexViewerWindow()

            def _open(*_a):
                if state["opened"]:
                    return
                state["opened"] = True
                _build_window()
                win = _splash_build.get("window")
                rect = _target_rect()

                # 主窗口一建出来，浏览器那边排队等着跑的「索引到了 → 给 9397 个
                # 资产建卡片数据 + 排序」就会回到事件循环里执行，实测要 1.4 秒。
                # 如果这时正好开始展开动画，动画定时器会被饿死，用户看到的就是
                # 「小框停在那儿，然后主窗口直接出现」。所以先把这段活干完，
                # 页面上明写「正在整理模型库…」，再开始放大。
                if win is not None:
                    try:
                        # 别再盖掉「请享用这款软件吧！」——它就停在这一帧上，
                        # 用户看得到，直到展开动画开始。
                        _QApp.processEvents()
                    except Exception:                    # noqa: BLE001
                        pass
                    deadline = _time.monotonic() + 8.0
                    browser = getattr(win, "browser", None)
                    while _time.monotonic() < deadline:
                        _QApp.processEvents()
                        if browser is None or getattr(browser, "is_ready", True):
                            break
                        _time.sleep(0.01)
                    _QApp.processEvents()

                def _after():
                    # 主窗口直接落在展开后的矩形上，不然它会跳回自己默认的位置
                    if win is None:
                        return
                    win.setGeometry(rect)
                    win.show()
                    win.raise_()
                    win.activateWindow()
                    # 向导已经在加载阶段走完了，这里只等窗口淡入再问游戏目录
                    _QTimer.singleShot(FADE_WAIT_MS, _ask_dir)

                def _ask_dir():
                    try:
                        win.ensure_game_dir()
                    except Exception:                    # noqa: BLE001
                        pass

                splash.expand_to(rect, done=_after)

            def _poll():
                if state["opened"] or splash is None:
                    return
                state["ticks"] += 1
                info = {}
                try:
                    from core import loader as _ld
                    info = _ld.progress()
                except Exception:                            # noqa: BLE001
                    info = {}
                total = int(info.get("total") or 0)
                done = int(info.get("done") or 0)
                stage = str(info.get("stage") or "")
                detail = str(info.get("detail") or "")
                # 真进度：loader 每读一段就写字节数/条目数，这里只做翻译。
                if not _idx["done"]:
                    if total > 0:
                        frac = max(0.0, min(1.0, done / total))
                        try:
                            splash.set_fraction(frac)
                        except Exception:                # noqa: BLE001
                            pass
                        text = stage or "正在加载…"
                        if detail:
                            text = f"{text} · {detail}"
                        splash.set_status(text)
                    else:
                        splash.set_status(stage or "正在读取资产索引…")
                    if state["ticks"] > 300:             # 约 15s 兜底，别把人卡在黑屏
                        _open()
                    return
                # 索引好了：先把进度拉满、换上「请享用这款软件吧！」，停一下再展开
                try:
                    splash.set_fraction(1.0)
                    splash.set_status("请享用这款软件吧！")
                except Exception:                            # noqa: BLE001
                    pass
                if state["scheduled"]:       # 只排一次，别每 50ms 排一个 _open
                    return
                state["scheduled"] = True
                left = MIN_SHOW - (_time.monotonic() - state["t0"])
                _QTimer.singleShot(int(max(0.0, left) * 1000) + 420, _open)

            poll = _QTimer(splash)
            poll.setInterval(50)
            poll.timeout.connect(_poll)
            poll.start()
            # splash 自己管生命周期，别被 GC 掉
            splash._dfv_poll = poll
            splash._dfv_state = state
            _splash_build["splash"] = splash

        except Exception:                                    # noqa: BLE001
            if log is not None:
                traceback.print_exc(file=log)
            splash = None
            window = VertexViewerWindow()
            _splash_build["window"] = window
            window.show()
    elif _splash_build.get("window") is not None:
        _splash_build["window"].show()
    window = _splash_build.get("window")

    # Headless self-test hook: VERTEXVIEWER_AUTOSHOT=<png> grabs the window after
    # VERTEXVIEWER_AUTOEXIT ms (default 1500) so `python -m app` can be verified
    # under QT_QPA_PLATFORM=offscreen without a human closing it.
    shot = os.environ.get("VERTEXVIEWER_AUTOSHOT")
    if shot:
        from app.fluent_api import QTimer

        delay = int(os.environ.get("VERTEXVIEWER_AUTOEXIT", "1500"))

        def _grab():
            win = _splash_build.get("window")
            if win is None:                       # 索引还没读完就先等一下
                QTimer.singleShot(400, _grab)
                return
            path = os.path.abspath(shot)
            os.makedirs(os.path.dirname(path), exist_ok=True)
            ok = win.grab().save(path)
            print(f"[vertexviewer] autoshot {path} ok={ok}", flush=True)
            if os.environ.get("VERTEXVIEWER_LAYOUT_DUMP") == "1":
                _dump_layout(win, log or sys.stdout)
            if os.environ.get("VERTEXVIEWER_AUTOQUIT", "1") == "1":
                win.close()
                app.quit()

        QTimer.singleShot(delay, _grab)

    return app.exec()


def _dump_layout(window, out) -> None:
    """排查冻结版「导航栏消失 / 窗口一片白」：把关键控件几何和图标状态打出来。"""
    try:
        from app import fluent_api as F
        print(f"[vertexviewer] size={window.size().toTuple()} "
              f"visible={window.isVisible()} dark={F.isDarkTheme()}", file=out)
        nav = getattr(window, "navigationInterface", None)
        print(f"[vertexviewer] nav={type(nav).__name__ if nav else None} "
              f"nav_width={nav.width() if nav else -1} "
              f"nav_items={nav.count() if hasattr(nav, 'count') else '?'}", file=out)
        icon = F.FluentIcon.HOME.icon()
        print(f"[vertexviewer] icon_home_null={icon.isNull()} "
              f"size={icon.availableSizes()[:2]}", file=out)
        for child in window.findChildren(F.QWidget):
            name = child.objectName()
            if name and child.width() > 0:
                print(f"[vertexviewer]   {name}: {child.width()}x{child.height()}"
                      f"@{child.x()},{child.y()} visible={child.isVisible()}", file=out)
    except Exception:                                       # noqa: BLE001
        traceback.print_exc(file=out)


if __name__ == "__main__":
    raise SystemExit(main())
