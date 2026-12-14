import os
import sys
import json
import time
import subprocess
import threading

HELPER_VERSION = "1.0.8"
IDLE_TIMEOUT_SECONDS = 900  # Auto-exit after 15 minutes idle (also stops immediately when Aseprite exits)


def atomic_write(path, text):
    tmp = path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        try:
            with open(path, "w", encoding="utf-8") as f:
                f.write(text)
        except OSError:
            pass


def _win32_force_foreground(hwnd):
    """Restores a minimized window and reliably brings it to the foreground on Windows 10/11."""
    if sys.platform != "win32" or not hwnd:
        return
    try:
        import ctypes
        user32 = ctypes.windll.user32
        kernel32 = ctypes.windll.kernel32
        SW_SHOWNORMAL = 1
        SW_RESTORE = 9

        if user32.IsIconic(hwnd):
            user32.ShowWindow(hwnd, SW_RESTORE)
        else:
            user32.ShowWindow(hwnd, SW_SHOWNORMAL)

        fg_hwnd = user32.GetForegroundWindow()
        if fg_hwnd == hwnd:
            return

        fg_tid = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        tgt_tid = user32.GetWindowThreadProcessId(hwnd, None)
        cur_tid = kernel32.GetCurrentThreadId()

        attached_fg = False
        attached_tgt = False
        try:
            if fg_tid and fg_tid != cur_tid:
                attached_fg = bool(user32.AttachThreadInput(cur_tid, fg_tid, True))
            if tgt_tid and tgt_tid != cur_tid and tgt_tid != fg_tid:
                attached_tgt = bool(user32.AttachThreadInput(cur_tid, tgt_tid, True))
            user32.BringWindowToTop(hwnd)
            ok = user32.SetForegroundWindow(hwnd)
            if not ok:
                # Minimal Alt-key unlock fallback if Windows Foreground Lock blocks activation
                VK_MENU = 0x12
                KEYEVENTF_KEYUP = 0x0002
                user32.keybd_event(VK_MENU, 0, 0, 0)
                user32.keybd_event(VK_MENU, 0, KEYEVENTF_KEYUP, 0)
                user32.BringWindowToTop(hwnd)
                user32.SetForegroundWindow(hwnd)
        finally:
            if attached_tgt:
                user32.AttachThreadInput(cur_tid, tgt_tid, False)
            if attached_fg:
                user32.AttachThreadInput(cur_tid, fg_tid, False)
    except Exception:
        pass


def _win32_enum_windows_by_class(class_name):
    """Returns list of (hwnd, title) for top-level windows matching class_name."""
    results = []
    if sys.platform != "win32":
        return results
    try:
        import ctypes
        from ctypes import wintypes

        user32 = ctypes.windll.user32
        cls_buf = ctypes.create_unicode_buffer(256)
        title_buf = ctypes.create_unicode_buffer(512)
        WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def _cb(hwnd, _lparam):
            if user32.GetClassNameW(hwnd, cls_buf, 256) > 0 and cls_buf.value == class_name:
                tlen = user32.GetWindowTextW(hwnd, title_buf, 512)
                title = title_buf.value[:tlen] if tlen > 0 else ""
                results.append((hwnd, title))
            return True

        user32.EnumWindows(WNDENUMPROC(_cb), 0)
    except Exception:
        pass
    return results


def _win32_open_folder_foreground(target):
    """Opens a folder via ShellExecuteW(SW_SHOWNORMAL) and restores/focuses the Explorer window so it never stays minimized."""
    import ctypes

    target = os.path.abspath(os.path.normpath(target))
    os.makedirs(target, exist_ok=True)
    folder_name = os.path.basename(target.rstrip("\\/")).lower()

    before = _win32_enum_windows_by_class("CabinetWClass")
    before_hwnds = {h for h, _ in before}

    try:
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
    except Exception:
        pass

    SW_SHOWNORMAL = 1
    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, SW_SHOWNORMAL)
    if rc <= 32:
        os.startfile(target)

    # Wait briefly for Explorer to create or activate the folder window, then restore & focus it
    deadline = time.time() + 0.75
    matched_existing = None
    while time.time() < deadline:
        time.sleep(0.03)
        current = _win32_enum_windows_by_class("CabinetWClass")
        for hwnd, title in current:
            if hwnd not in before_hwnds:
                _win32_force_foreground(hwnd)
                return
        if folder_name and matched_existing is None:
            for hwnd, title in current:
                t_low = title.lower()
                if t_low == folder_name or t_low.startswith(folder_name + " - ") or t_low.endswith("\\" + folder_name):
                    matched_existing = hwnd
                    break
        if matched_existing is not None and (deadline - time.time()) < 0.50:
            _win32_force_foreground(matched_existing)
            return

    if matched_existing is not None:
        _win32_force_foreground(matched_existing)


def _win32_open_file_foreground(target):
    import ctypes

    target = os.path.abspath(os.path.normpath(target))
    try:
        ctypes.windll.user32.AllowSetForegroundWindow(0xFFFFFFFF)
    except Exception:
        pass
    SW_SHOWNORMAL = 1
    rc = ctypes.windll.shell32.ShellExecuteW(None, "open", target, None, None, SW_SHOWNORMAL)
    if rc <= 32:
        ext = os.path.splitext(target)[1].lower()
        if ext in (".log", ".txt"):
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = SW_SHOWNORMAL
            subprocess.Popen(["notepad.exe", target], startupinfo=si)
        else:
            os.startfile(target)


def execute_command(cmd_obj):
    action = (cmd_obj.get("action") or "").strip().lower()

    if action == "open_folder":
        target = os.path.normpath((cmd_obj.get("path") or "").strip())
        if not target:
            return
        os.makedirs(target, exist_ok=True)
        if sys.platform == "win32":
            _win32_open_folder_foreground(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", target])
        else:
            subprocess.Popen(["xdg-open", target])

    elif action == "open_file":
        target = os.path.normpath((cmd_obj.get("path") or "").strip())
        if not target or not os.path.exists(target):
            return
        if sys.platform == "win32":
            _win32_open_file_foreground(target)
        elif sys.platform == "darwin":
            subprocess.Popen(["open", "-t", target])
        else:
            subprocess.Popen(["xdg-open", target])

    elif action == "run_bat":
        target = os.path.normpath((cmd_obj.get("path") or "").strip())
        if not target or not os.path.exists(target):
            return
        work_dir = os.path.dirname(target) or None
        if sys.platform == "win32":
            si = subprocess.STARTUPINFO()
            si.dwFlags |= subprocess.STARTF_USESHOWWINDOW
            si.wShowWindow = 1  # SW_SHOWNORMAL (never inherit SW_HIDE/minimized)
            creation_flags = getattr(subprocess, "CREATE_NEW_CONSOLE", 0x00000010)
            subprocess.Popen(["cmd.exe", "/c", target], cwd=work_dir, startupinfo=si, creationflags=creation_flags)
        else:
            subprocess.Popen(["sh", target], cwd=work_dir)

    elif action == "run_worker":
        py_exe = os.path.normpath((cmd_obj.get("python_exe") or sys.executable).strip())
        script_path = os.path.normpath((cmd_obj.get("script_path") or "").strip())
        worker_queue = os.path.normpath((cmd_obj.get("queue_dir") or "").strip())
        if not script_path or not os.path.exists(script_path) or not worker_queue:
            return
        if not os.path.exists(py_exe):
            py_exe = sys.executable
        kwargs = {"close_fds": True}
        if sys.platform == "win32":
            create_no_window = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)
            detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
            kwargs["creationflags"] = create_no_window | detached
        subprocess.Popen([py_exe, script_path, worker_queue], **kwargs)


def cleanup_stale_files(folder):
    now = time.time()
    try:
        with os.scandir(folder) as it:
            for entry in it:
                if entry.name.endswith((".tmp", ".processing")):
                    try:
                        if (now - entry.stat().st_mtime) > 30:
                            os.remove(entry.path)
                    except OSError:
                        pass
    except OSError:
        pass


def main():
    if len(sys.argv) < 2:
        sys.exit(1)

    helper_dir = sys.argv[1]
    os.makedirs(helper_dir, exist_ok=True)
    cleanup_stale_files(helper_dir)

    hb_path = os.path.join(helper_dir, "helper_heartbeat.txt")
    ver_path = os.path.join(helper_dir, "helper_version.txt")
    pid_path = os.path.join(helper_dir, "helper_pid.txt")
    stop_path = os.path.join(helper_dir, "helper_stop.flag")

    my_pid = str(os.getpid())

    if os.path.exists(stop_path):
        try:
            os.remove(stop_path)
        except OSError:
            pass

    atomic_write(ver_path, HELPER_VERSION)
    atomic_write(pid_path, my_pid)
    stop_event = threading.Event()

    def heartbeat_loop():
        while not stop_event.is_set():
            atomic_write(hb_path, str(int(time.time())))
            stop_event.wait(2.5)

    hb_thread = threading.Thread(target=heartbeat_loop, daemon=True)
    hb_thread.start()

    last_active = time.time()

    try:
        while True:
            if os.path.exists(stop_path):
                try:
                    os.remove(stop_path)
                except OSError:
                    pass
                break

            try:
                with open(pid_path, "r", encoding="utf-8") as pf:
                    if pf.read().strip() != my_pid:
                        break
            except OSError:
                pass

            cmds = []
            try:
                with os.scandir(helper_dir) as it:
                    for entry in it:
                        if entry.name.startswith("cmd_") and entry.name.endswith(".json"):
                            cmds.append(entry.path)
            except OSError:
                pass

            if cmds:
                cmds.sort()
                for full_cf in cmds:
                    proc_cf = full_cf + ".processing"
                    try:
                        os.replace(full_cf, proc_cf)
                    except OSError:
                        continue
                    try:
                        with open(proc_cf, "r", encoding="utf-8") as fh:
                            cmd_obj = json.load(fh)
                        # Execute on a short daemon thread so foreground-window focus wait never stalls queued actions
                        threading.Thread(target=execute_command, args=(cmd_obj,), daemon=True).start()
                    except Exception:
                        pass
                    finally:
                        try:
                            os.remove(proc_cf)
                        except OSError:
                            pass
                last_active = time.time()
            else:
                if (time.time() - last_active) > IDLE_TIMEOUT_SECONDS:
                    break
                time.sleep(0.08)
    finally:
        stop_event.set()
        try:
            with open(pid_path, "r", encoding="utf-8") as pf:
                is_owner = (pf.read().strip() == my_pid)
        except OSError:
            is_owner = True
        if is_owner:
            for p in (hb_path, ver_path, pid_path):
                if os.path.exists(p):
                    try:
                        os.remove(p)
                    except OSError:
                        pass


if __name__ == "__main__":
    main()
