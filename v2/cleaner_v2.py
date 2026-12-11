import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import sys
import threading
import winreg
from PIL import Image, ImageDraw
import pystray
import webview

# ================= 基本信息与版权配置 =================
APP_NAME = "此电脑清理助手"
APP_VERSION = "v2.0.0"
APP_USER_MODEL_ID = "OSCIStudio.MyComputerCleaner.Standard"
COPYRIGHT_TEXT = "© 2026 OSCI Studio 版权所有"
TASK_NAME = "MyComputerCleaner_AutoStart"
MUTEX_NAME = "Global\\MyComputerCleaner_SingleInstance_Mutex"
CONFIG_FILE = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "config.json")

DEFAULT_KEYWORDS = [
    # 网盘与云存储类
    "夸克网盘", "百度网盘", "百度云", "阿里云盘",
    "WPS网盘", "WPS云盘", "迅雷云盘", "123云盘",
    "天翼云盘", "微云", "移动云盘", "华为云空间",
    # 系统清理/管家/捆绑软件类
    "C盘瘦身", "垃圾清理", "360", "鲁大师",
    "驱动精灵", "电脑管家", "安全卫士",
    # 影音/下载/其他常见占位图标
    "迅雷", "爱奇艺", "酷我音乐", "腾讯视频",
    "优酷", "手机助手"
]

DEFAULT_CONFIG = {
    "check_interval_seconds": 30,
    "start_minimized": False,
    "autostart": False,
    "screen_off_hotkey": True,
    "keywords": DEFAULT_KEYWORDS
}

NAMESPACE_PATHS = [
    (winreg.HKEY_CURRENT_USER, r"Software\Microsoft\Windows\CurrentVersion\Explorer\MyComputer\NameSpace"),
    (winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows\CurrentVersion\Explorer\MyComputer\NameSpace"),
]

WINDIR = os.environ.get("WINDIR", r"C:\Windows")
CACHE_TARGETS = {
    "user_temp": {
        "name": "用户临时文件 (Temp)",
        "desc": "日常软件运行产生的临时缓存，可放心清理",
        "path": os.environ.get("TEMP", ""),
        "safe_batch": True
    },
    "win_temp": {
        "name": "系统临时文件 (Windows\\Temp)",
        "desc": "系统服务与安装包残留，占用中的文件会自动跳过",
        "path": os.path.join(WINDIR, "Temp"),
        "safe_batch": True
    },
    "wu_cache": {
        "name": "Windows 更新缓存",
        "desc": "已下载的系统更新包（检测到系统正在更新时自动跳过）",
        "path": os.path.join(WINDIR, "SoftwareDistribution", "Download"),
        "safe_batch": True
    },
    "recycle_bin": {
        "name": "系统回收站",
        "desc": "已删除文件暂存区（不参与一键全清，需手动点击清理）",
        "path": "shell:RecycleBinFolder",
        "safe_batch": False
    }
}

stop_event = threading.Event()


# ================= 权限与系统标识 =================
def is_admin():
    try:
        return ctypes.windll.shell32.IsUserAnAdmin()
    except Exception:
        return False


def run_as_admin():
    script = os.path.abspath(sys.argv[0])
    params = " ".join([f'"{arg}"' for arg in sys.argv[1:]])
    if getattr(sys, "frozen", False):
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, params, None, 1)
    else:
        ctypes.windll.shell32.ShellExecuteW(None, "runas", sys.executable, f'"{script}" {params}', None, 1)
    sys.exit(0)


def set_app_user_model_id():
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_USER_MODEL_ID)
    except Exception:
        pass


def hide_window_title_icon(window_title):
    """隐藏原生窗口左上角小图标，保留标题栏与阴影"""
    try:
        hwnd = ctypes.windll.user32.FindWindowW(None, window_title)
        if hwnd:
            GWL_EXSTYLE = -20
            WS_EX_DLGMODALFRAME = 0x00000001
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_DLGMODALFRAME)
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
    except Exception:
        pass


# ================= 配置持久化 =================
def load_config():
    config = DEFAULT_CONFIG.copy()
    config["keywords"] = list(DEFAULT_KEYWORDS)
    if os.path.exists(CONFIG_FILE):
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                saved = json.load(f)
                if isinstance(saved, dict):
                    config.update(saved)
        except Exception:
            pass
    config["autostart"] = is_autostart_enabled()
    save_config(config)
    return config


def save_config(data):
    try:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=4)
    except Exception:
        pass


# ================= 开机自启（任务计划程序） =================
def is_autostart_enabled():
    result = subprocess.run(
        ["schtasks", "/Query", "/TN", TASK_NAME],
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        creationflags=subprocess.CREATE_NO_WINDOW
    )
    return result.returncode == 0


def set_autostart(enable: bool):
    if enable:
        if getattr(sys, "frozen", False):
            cmd = f'"{sys.executable}" --silent'
        else:
            cmd = f'"{sys.executable}" "{os.path.abspath(sys.argv[0])}" --silent'
        result = subprocess.run(
            ["schtasks", "/Create", "/TN", TASK_NAME, "/TR", cmd, "/SC", "ONLOGON", "/RL", "HIGHEST", "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return result.returncode == 0
    else:
        result = subprocess.run(
            ["schtasks", "/Delete", "/TN", TASK_NAME, "/F"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            creationflags=subprocess.CREATE_NO_WINDOW
        )
        return result.returncode == 0


# ================= 核心清理逻辑（图标 + 体积检测 + 缓存清理） =================
def get_clsid_name(clsid, subkey):
    try:
        name, _ = winreg.QueryValueEx(subkey, "")
        if name and str(name).strip():
            return str(name).strip()
    except FileNotFoundError:
        pass

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}") as clsid_key:
            for value_name in ("", "LocalizedString"):
                try:
                    name, _ = winreg.QueryValueEx(clsid_key, value_name)
                    if name and str(name).strip():
                        return str(name).strip()
                except FileNotFoundError:
                    continue
    except OSError:
        pass
    return ""


def refresh_explorer():
    ctypes.windll.shell32.SHChangeNotify(0x08000000, 0x0000, None, None)


def clean_namespace(keywords=None):
    if keywords is None:
        keywords = load_config().get("keywords", [])
    kw_list = [k.lower() for k in keywords if k.strip()]
    removed_count = 0

    for root_key, sub_path in NAMESPACE_PATHS:
        try:
            with winreg.OpenKey(root_key, sub_path, 0, winreg.KEY_READ | winreg.KEY_WRITE) as key:
                clsids = []
                i = 0
                while True:
                    try:
                        clsids.append(winreg.EnumKey(key, i))
                        i += 1
                    except OSError:
                        break

                for clsid in clsids:
                    try:
                        with winreg.OpenKey(key, clsid) as subkey:
                            name = get_clsid_name(clsid, subkey)
                        if name and any(kw in name.lower() for kw in kw_list):
                            winreg.DeleteKey(key, clsid)
                            removed_count += 1
                    except OSError:
                        continue
        except OSError:
            continue

    if removed_count > 0:
        refresh_explorer()
    return removed_count


def format_size(num_bytes):
    if num_bytes <= 0:
        return "0 B"
    for unit in ("B", "KB", "MB", "GB"):
        if num_bytes < 1024.0:
            return f"{num_bytes:.1f} {unit}" if unit != "B" else f"{int(num_bytes)} B"
        num_bytes /= 1024.0
    return f"{num_bytes:.1f} TB"


def get_dir_size(path):
    total = 0
    if not path or not os.path.isdir(path):
        return 0
    try:
        with os.scandir(path) as it:
            for entry in it:
                try:
                    if entry.is_file(follow_symlinks=False):
                        total += entry.stat(follow_symlinks=False).st_size
                    elif entry.is_dir(follow_symlinks=False):
                        total += get_dir_size(entry.path)
                except OSError:
                    continue
    except OSError:
        pass
    return total


class SHQUERYRBINFO(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.DWORD),
        ("i64Size", ctypes.c_int64),
        ("i64NumItems", ctypes.c_int64),
    ]


def get_recycle_bin_size():
    try:
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(SHQUERYRBINFO)
        res = ctypes.windll.shell32.SHQueryRecycleBinW(None, ctypes.byref(info))
        if res == 0:
            return max(0, info.i64Size)
    except Exception:
        pass
    return 0


def has_pending_windows_update():
    pending_keys = [
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\WindowsUpdate\Auto Update\RebootRequired",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\RebootPending",
        r"SOFTWARE\Microsoft\Windows\CurrentVersion\Component Based Servicing\PackagesPending",
    ]
    for path in pending_keys:
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, path):
                return True, "系统有已安排的更新等待重启安装"
        except FileNotFoundError:
            continue
        except OSError:
            pass

    res_proc = subprocess.run(
        ["tasklist", "/FI", "IMAGENAME eq TrustedInstaller.exe", "/NH"],
        capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW
    )
    if "TrustedInstaller.exe" in res_proc.stdout:
        return True, "系统正在后台安装更新"

    res_srv = subprocess.run(
        ["sc", "query", "wuauserv"],
        capture_output=True, text=True, creationflags=subprocess.CREATE_NO_WINDOW
    )
    if "RUNNING" in res_srv.stdout:
        return True, "Windows 更新服务正在运行"

    return False, ""


def clean_folder_contents(path):
    freed_bytes = 0
    deleted_items = 0
    if not path or not os.path.isdir(path):
        return 0, 0

    try:
        entries = list(os.scandir(path))
    except OSError:
        return 0, 0

    for entry in entries:
        try:
            if entry.is_file(follow_symlinks=False) or entry.is_symlink():
                size = entry.stat(follow_symlinks=False).st_size
                os.unlink(entry.path)
                freed_bytes += size
                deleted_items += 1
            elif entry.is_dir(follow_symlinks=False):
                size = get_dir_size(entry.path)
                shutil.rmtree(entry.path, ignore_errors=False)
                freed_bytes += size
                deleted_items += 1
        except OSError:
            continue
    return deleted_items, freed_bytes


def empty_recycle_bin():
    try:
        ctypes.windll.shell32.SHEmptyRecycleBinW(None, None, 7)
        return True
    except Exception:
        return False


# ================= 快捷键息屏（原生 Win32 API） =================
MOD_ALT = 0x0001
MOD_CONTROL = 0x0002
MOD_SHIFT = 0x0004
MOD_NOREPEAT = 0x4000
VK_OEM_PLUS = 0xBB  # 主键盘 "+=" 键
WM_HOTKEY = 0x0312
WM_SYSCOMMAND = 0x0112
SC_MONITORPOWER = 0xF170
HOTKEY_SCREEN_OFF_ID = 0x534F  # "SO"


def turn_off_screen():
    """延迟 0.35s 避开按键抬起唤醒，随后通过前台窗口或桌面句柄发送关闭显示器电源信号"""
    def _do_off():
        if stop_event.wait(0.35):
            return
        try:
            hwnd = ctypes.windll.user32.GetForegroundWindow()
            if not hwnd:
                hwnd = ctypes.windll.user32.GetDesktopWindow()
            ctypes.windll.user32.SendMessageW(hwnd, WM_SYSCOMMAND, SC_MONITORPOWER, 2)
        except Exception:
            pass

    threading.Thread(target=_do_off, daemon=True).start()


def hotkey_listener_worker(get_enabled_func, on_conflict_callback=None):
    """在独立消息循环线程中监听 Ctrl + Shift + Alt + '+=' 全局热键"""
    user32 = ctypes.windll.user32
    modifiers = MOD_CONTROL | MOD_SHIFT | MOD_ALT | MOD_NOREPEAT
    registered = bool(user32.RegisterHotKey(None, HOTKEY_SCREEN_OFF_ID, modifiers, VK_OEM_PLUS))
    if not registered and on_conflict_callback:
        on_conflict_callback()

    msg = wintypes.MSG()
    while not stop_event.is_set():
        while user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 1):
            if msg.message == WM_HOTKEY and msg.wParam == HOTKEY_SCREEN_OFF_ID:
                if get_enabled_func():
                    turn_off_screen()
        stop_event.wait(0.05)

    if registered:
        user32.UnregisterHotKey(None, HOTKEY_SCREEN_OFF_ID)


# ================= 托盘图标绘制 =================
def create_tray_image():
    image = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    draw.ellipse((4, 4, 60, 60), fill=(59, 130, 246, 255))
    draw.rounded_rectangle((18, 28, 46, 36), radius=4, fill=(255, 255, 255, 255))
    return image


# ================= 内嵌 HTML/CSS/JS 界面 =================
HTML_TEMPLATE = """<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<style>
  :root {
    --bg: #f1f5f9;
    --card: #ffffff;
    --primary: #3b82f6;
    --primary-hover: #2563eb;
    --primary-soft: #eff6ff;
    --danger: #ef4444;
    --text: #0f172a;
    --muted: #64748b;
    --border: #e2e8f0;
    --radius: 14px;
  }

  * {
    box-sizing: border-box;
    margin: 0;
    padding: 0;
    user-select: none;
    font-family: "Microsoft YaHei UI", "Segoe UI", sans-serif;
  }

  body {
    background: var(--bg);
    color: var(--text);
    padding: 16px;
    height: 100vh;
    display: flex;
    flex-direction: column;
    overflow: hidden;
  }

  .header-card {
    background: linear-gradient(135deg, #2563eb 0%, #4f46e5 100%);
    color: #fff;
    border-radius: var(--radius);
    padding: 16px 18px;
    display: flex;
    justify-content: space-between;
    align-items: center;
    box-shadow: 0 10px 24px -8px rgba(37, 99, 235, 0.5);
    margin-bottom: 12px;
    flex-shrink: 0;
  }

  .status-info h1 {
    font-size: 16px;
    font-weight: 600;
    letter-spacing: 0.3px;
  }

  .status-line {
    display: flex;
    align-items: center;
    gap: 7px;
    margin-top: 5px;
    font-size: 12px;
    opacity: 0.92;
  }

  .pulse-dot {
    width: 8px;
    height: 8px;
    background: #4ade80;
    border-radius: 50%;
    animation: pulse 2s infinite;
  }

  .btn-clean-top {
    background: rgba(255, 255, 255, 0.18);
    backdrop-filter: blur(8px);
    color: #fff;
    border: 1px solid rgba(255, 255, 255, 0.32);
    padding: 8px 14px;
    border-radius: 10px;
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    transition: all 0.2s ease;
  }

  .btn-clean-top:hover { background: rgba(255, 255, 255, 0.3); transform: translateY(-1px); }
  .btn-clean-top:active { transform: scale(0.95); }

  .tabs {
    display: grid;
    grid-template-columns: repeat(3, 1fr);
    background: #e2e8f0;
    padding: 4px;
    border-radius: 12px;
    margin-bottom: 12px;
    flex-shrink: 0;
  }

  .tab-btn {
    border: none;
    background: transparent;
    padding: 7px 0;
    border-radius: 9px;
    font-size: 13px;
    font-weight: 600;
    color: var(--muted);
    cursor: pointer;
    transition: all 0.22s cubic-bezier(0.16, 1, 0.3, 1);
  }

  .tab-btn.active {
    background: #fff;
    color: var(--primary);
    box-shadow: 0 2px 6px rgba(15, 23, 42, 0.08);
  }

  .content-area {
    flex: 1;
    overflow-y: auto;
    padding-right: 2px;
  }

  .content-area::-webkit-scrollbar { width: 5px; }
  .content-area::-webkit-scrollbar-thumb { background: #cbd5e1; border-radius: 4px; }

  .tab-pane {
    display: none;
    animation: fadeSlide 0.28s cubic-bezier(0.16, 1, 0.3, 1);
  }

  .tab-pane.active {
    display: block;
  }

  .card {
    background: var(--card);
    border-radius: var(--radius);
    padding: 15px 16px;
    box-shadow: 0 2px 10px rgba(15, 23, 42, 0.04);
    border: 1px solid var(--border);
    margin-bottom: 12px;
  }

  .card-title {
    font-size: 13px;
    font-weight: 600;
    color: var(--text);
    margin-bottom: 11px;
    display: flex;
    justify-content: space-between;
    align-items: center;
  }

  .card-title .sub {
    font-size: 11px;
    font-weight: 400;
    color: var(--muted);
  }

  .title-actions {
    display: flex;
    gap: 4px;
    align-items: center;
  }

  .btn-text {
    background: transparent;
    border: none;
    color: var(--primary);
    font-size: 12px;
    font-weight: 600;
    cursor: pointer;
    padding: 3px 8px;
    border-radius: 6px;
    transition: background 0.2s;
  }

  .btn-text:hover { background: var(--primary-soft); }
  .btn-text.muted { color: var(--muted); font-weight: 500; }
  .btn-text.muted:hover { background: #f1f5f9; color: var(--text); }

  .input-row {
    display: flex;
    gap: 8px;
    margin-bottom: 12px;
  }

  .input-row input {
    flex: 1;
    padding: 8px 12px;
    border: 1.5px solid var(--border);
    border-radius: 9px;
    font-size: 13px;
    outline: none;
    user-select: text;
    transition: border-color 0.2s, box-shadow 0.2s;
  }

  .input-row input:focus {
    border-color: var(--primary);
    box-shadow: 0 0 0 3px rgba(59, 130, 246, 0.14);
  }

  .btn-primary {
    background: var(--primary);
    color: #fff;
    border: none;
    border-radius: 9px;
    padding: 0 15px;
    font-size: 13px;
    font-weight: 600;
    cursor: pointer;
    transition: background 0.2s, transform 0.15s;
  }

  .btn-primary:hover { background: var(--primary-hover); }
  .btn-primary:active { transform: scale(0.95); }

  .tags-container {
    display: flex;
    flex-wrap: wrap;
    gap: 7px;
  }

  .tag {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    background: var(--primary-soft);
    color: #1d4ed8;
    border: 1px solid #dbeafe;
    padding: 4px 9px;
    border-radius: 20px;
    font-size: 12px;
    font-weight: 500;
    animation: popIn 0.2s cubic-bezier(0.34, 1.56, 0.64, 1);
  }

  .tag-del {
    width: 15px;
    height: 15px;
    border-radius: 50%;
    border: none;
    background: rgba(59, 130, 246, 0.15);
    color: #1d4ed8;
    font-size: 12px;
    cursor: pointer;
    display: flex;
    align-items: center;
    justify-content: center;
    transition: all 0.2s;
  }

  .tag-del:hover { background: var(--danger); color: #fff; }

  .cache-item {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 11px 0;
    border-bottom: 1px solid #f1f5f9;
    gap: 10px;
  }

  .cache-item:last-child { border-bottom: none; padding-bottom: 2px; }

  .cache-info { flex: 1; min-width: 0; }
  .cache-head {
    display: flex;
    align-items: center;
    gap: 7px;
    flex-wrap: wrap;
  }
  .cache-name { font-size: 13px; font-weight: 600; color: var(--text); }
  .cache-desc { font-size: 11px; color: var(--muted); margin-top: 3px; line-height: 1.4; }

  .size-badge {
    font-size: 11px;
    font-weight: 600;
    padding: 1px 7px;
    border-radius: 10px;
    background: #f1f5f9;
    color: #475569;
    transition: all 0.25s;
  }

  .size-badge.heavy {
    background: #fef3c7;
    color: #b45309;
  }

  .cache-actions {
    display: flex;
    gap: 6px;
    flex-shrink: 0;
  }

  .btn-mini {
    border: 1px solid var(--border);
    background: #fff;
    color: var(--text);
    padding: 5px 10px;
    border-radius: 8px;
    font-size: 12px;
    cursor: pointer;
    transition: all 0.18s;
  }

  .btn-mini:hover { background: #f8fafc; border-color: #cbd5e1; }
  .btn-mini:active { transform: scale(0.95); }

  .btn-mini.clean {
    background: var(--primary-soft);
    color: var(--primary);
    border-color: #bfdbfe;
    font-weight: 600;
  }

  .btn-mini.clean:hover { background: #dbeafe; }

  .setting-row {
    display: flex;
    justify-content: space-between;
    align-items: center;
    padding: 10px 0;
    border-bottom: 1px solid #f1f5f9;
  }

  .setting-row:last-child { border-bottom: none; padding-bottom: 2px; }
  .setting-label { font-size: 13px; font-weight: 500; }
  .setting-desc { font-size: 11px; color: var(--muted); margin-top: 2px; }

  .switch {
    position: relative;
    width: 42px;
    height: 24px;
    flex-shrink: 0;
  }

  .switch input { opacity: 0; width: 0; height: 0; }

  .slider {
    position: absolute;
    cursor: pointer;
    inset: 0;
    background: #cbd5e1;
    border-radius: 24px;
    transition: 0.25s;
  }

  .slider:before {
    content: "";
    position: absolute;
    height: 18px;
    width: 18px;
    left: 3px;
    bottom: 3px;
    background: #fff;
    border-radius: 50%;
    box-shadow: 0 2px 4px rgba(0, 0, 0, 0.18);
    transition: 0.25s cubic-bezier(0.34, 1.56, 0.64, 1);
  }

  .switch input:checked + .slider { background: var(--primary); }
  .switch input:checked + .slider:before { transform: translateX(18px); }

  .interval-input {
    width: 72px;
    padding: 5px 8px;
    border: 1.5px solid var(--border);
    border-radius: 8px;
    text-align: center;
    font-size: 13px;
    outline: none;
    user-select: text;
  }

  .interval-input:focus { border-color: var(--primary); }

  .footer {
    text-align: center;
    font-size: 11px;
    color: var(--muted);
    padding-top: 8px;
    flex-shrink: 0;
  }

  .toast {
    position: fixed;
    bottom: 18px;
    left: 50%;
    transform: translateX(-50%) translateY(60px);
    background: rgba(15, 23, 42, 0.92);
    color: #fff;
    padding: 8px 16px;
    border-radius: 20px;
    font-size: 12px;
    opacity: 0;
    pointer-events: none;
    transition: all 0.28s cubic-bezier(0.16, 1, 0.3, 1);
    box-shadow: 0 8px 20px rgba(0, 0, 0, 0.2);
    z-index: 999;
    white-space: nowrap;
  }

  .toast.show { transform: translateX(-50%) translateY(0); opacity: 1; }

  @keyframes pulse {
    0% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0.7); }
    70% { box-shadow: 0 0 0 7px rgba(74, 222, 128, 0); }
    100% { box-shadow: 0 0 0 0 rgba(74, 222, 128, 0); }
  }
  @keyframes fadeSlide {
    from { opacity: 0; transform: translateY(6px); }
    to { opacity: 1; transform: translateY(0); }
  }
  @keyframes popIn {
    from { opacity: 0; transform: scale(0.85); }
    to { opacity: 1; transform: scale(1); }
  }
</style>
</head>
<body>

  <div class="header-card">
    <div class="status-info">
      <h1 id="appTitle">此电脑清理助手</h1>
      <div class="status-line">
        <span class="pulse-dot"></span>
        <span id="statusText">后台守护运行中...</span>
      </div>
    </div>
    <button class="btn-clean-top" onclick="cleanNow()">立即清理图标</button>
  </div>

  <div class="tabs">
    <button class="tab-btn active" onclick="switchTab('icons', this)">图标拦截</button>
    <button class="tab-btn" onclick="switchTab('cache', this)">缓存清理</button>
    <button class="tab-btn" onclick="switchTab('settings', this)">系统设置</button>
  </div>

  <div class="content-area">
    <!-- Tab 1: 图标拦截 -->
    <div id="pane-icons" class="tab-pane active">
      <div class="card">
        <div class="card-title">
          <span>拦截关键词列表</span>
          <button class="btn-text" onclick="resetKeywords()">恢复默认词库</button>
        </div>
        <div class="input-row">
          <input type="text" id="kwInput" placeholder="输入软件名（如：C盘瘦身、夸克网盘）" onkeydown="if(event.key==='Enter') addKeyword()">
          <button class="btn-primary" onclick="addKeyword()">添加</button>
        </div>
        <div class="tags-container" id="tagsContainer"></div>
      </div>
    </div>

    <!-- Tab 2: 缓存清理 -->
    <div id="pane-cache" class="tab-pane">
      <div class="card">
        <div class="card-title">
          <span>系统缓存空间检测</span>
          <div class="title-actions">
            <button class="btn-text muted" onclick="refreshCacheSizes(true)">刷新体积</button>
            <button class="btn-text" onclick="cleanSafeCaches()">一键清理安全缓存</button>
          </div>
        </div>
        <div id="cacheList"></div>
      </div>
    </div>

    <!-- Tab 3: 系统设置 -->
    <div id="pane-settings" class="tab-pane">
      <div class="card">
        <div class="card-title">
          <span>守护与启动设置</span>
          <span class="sub">所有修改自动保存</span>
        </div>

        <div class="setting-row">
          <div>
            <div class="setting-label">开机自动静默启动</div>
            <div class="setting-desc">随系统登录自动在右下角托盘运行</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="autostartToggle" onchange="toggleAutostart(this.checked)">
            <span class="slider"></span>
          </label>
        </div>

        <div class="setting-row">
          <div>
            <div class="setting-label">启动后最小化到后台</div>
            <div class="setting-desc">手动打开软件时不弹出主界面，直接常驻托盘</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="minimizedToggle" onchange="toggleMinimized(this.checked)">
            <span class="slider"></span>
          </label>
        </div>

        <div class="setting-row">
          <div>
            <div class="setting-label">全局快捷键一键息屏</div>
            <div class="setting-desc">按下 Ctrl + Shift + Alt + "+=" 立即关闭显示器电源（无信号）</div>
          </div>
          <label class="switch">
            <input type="checkbox" id="screenHotkeyToggle" onchange="toggleScreenHotkey(this.checked)">
            <span class="slider"></span>
          </label>
        </div>

        <div class="setting-row">
          <div>
            <div class="setting-label">后台检测间隔（秒）</div>
            <div class="setting-desc">每隔指定时间自动扫描一次（最低 5 秒）</div>
          </div>
          <input type="number" class="interval-input" id="intervalInput" min="5" max="3600" onchange="updateInterval(this.value)">
        </div>
      </div>

      <div class="card">
        <div class="card-title"><span>使用说明</span></div>
        <div class="setting-desc" style="line-height: 1.7;">
          1. 关闭窗口将最小化到右下角托盘继续守护，如需完全关闭请右键托盘图标选择“完全退出”。<br>
          2. 开启快捷键息屏后，任意界面按下 <b>Ctrl + Shift + Alt + "+="</b> 即可关闭屏幕（移动鼠标或按任意键唤醒）。
        </div>
      </div>
    </div>
  </div>

  <div class="footer" id="copyrightText"></div>
  <div class="toast" id="toast"></div>

<script>
  let toastTimer = null;

  function showToast(msg) {
    const el = document.getElementById('toast');
    el.textContent = msg;
    el.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove('show'), 2600);
  }

  function updateStatus(text) {
    document.getElementById('statusText').textContent = text;
  }

  function switchTab(name, btn) {
    document.querySelectorAll('.tab-btn').forEach(b => b.classList.remove('active'));
    document.querySelectorAll('.tab-pane').forEach(p => p.classList.remove('active'));
    btn.classList.add('active');
    document.getElementById('pane-' + name).classList.add('active');
    if (name === 'cache') {
      refreshCacheSizes(false);
    }
  }

  function renderTags(keywords) {
    const container = document.getElementById('tagsContainer');
    container.innerHTML = '';
    keywords.forEach(kw => {
      const tag = document.createElement('div');
      tag.className = 'tag';
      const span = document.createElement('span');
      span.textContent = kw;
      const btn = document.createElement('button');
      btn.className = 'tag-del';
      btn.innerHTML = '&times;';
      btn.onclick = () => removeKeyword(kw);
      tag.appendChild(span);
      tag.appendChild(btn);
      container.appendChild(tag);
    });
  }

  function renderCaches(caches) {
    const container = document.getElementById('cacheList');
    container.innerHTML = '';
    caches.forEach(item => {
      const row = document.createElement('div');
      row.className = 'cache-item';
      row.innerHTML = `
        <div class="cache-info">
          <div class="cache-head">
            <span class="cache-name">${item.name}</span>
            <span class="size-badge" id="size-${item.key}">检测中...</span>
          </div>
          <div class="cache-desc">${item.desc}</div>
        </div>
        <div class="cache-actions">
          <button class="btn-mini" onclick="openCache('${item.key}')">打开</button>
          <button class="btn-mini clean" onclick="cleanCache('${item.key}')">清理</button>
        </div>
      `;
      container.appendChild(row);
    });
  }

  async function refreshCacheSizes(notify) {
    document.querySelectorAll('.size-badge').forEach(el => {
      el.textContent = '检测中...';
      el.classList.remove('heavy');
    });
    const sizes = await window.pywebview.api.get_cache_sizes();
    for (const [key, info] of Object.entries(sizes)) {
      const el = document.getElementById('size-' + key);
      if (el) {
        el.textContent = info.text;
        if (info.bytes > 500 * 1024 * 1024) {
          el.classList.add('heavy');
        }
      }
    }
    if (notify) showToast('空间占用检测已更新');
  }

  async function initApp() {
    const state = await window.pywebview.api.get_initial_state();
    document.getElementById('appTitle').textContent = state.app_name;
    document.getElementById('copyrightText').textContent = `${state.copyright} | ${state.version}`;
    document.getElementById('autostartToggle').checked = state.config.autostart;
    document.getElementById('minimizedToggle').checked = state.config.start_minimized;
    document.getElementById('screenHotkeyToggle').checked = state.config.screen_off_hotkey !== false;
    document.getElementById('intervalInput').value = state.config.check_interval_seconds;
    updateStatus(state.status);
    renderTags(state.config.keywords);
    renderCaches(state.caches);
    refreshCacheSizes(false);
  }

  async function cleanNow() {
    const res = await window.pywebview.api.clean_now();
    updateStatus(res.status);
    showToast(`本次清理了 ${res.count} 个多余图标`);
  }

  async function addKeyword() {
    const input = document.getElementById('kwInput');
    const kw = input.value.trim();
    if (!kw) return;
    const res = await window.pywebview.api.add_keyword(kw);
    if (res.ok) {
      input.value = '';
      renderTags(res.keywords);
      updateStatus(res.status);
      showToast(`已添加“${kw}”并保存`);
    } else {
      showToast(res.msg);
    }
  }

  async function removeKeyword(kw) {
    const res = await window.pywebview.api.remove_keyword(kw);
    renderTags(res.keywords);
    showToast(`已移除“${kw}”`);
  }

  async function resetKeywords() {
    const res = await window.pywebview.api.reset_keywords();
    renderTags(res.keywords);
    updateStatus(res.status);
    showToast('已恢复默认拦截词库并完成扫描');
  }

  async function openCache(key) {
    const res = await window.pywebview.api.open_cache_dir(key);
    if (!res.ok) showToast(res.msg);
  }

  async function cleanCache(key) {
    showToast('正在处理，请稍候...');
    const res = await window.pywebview.api.clean_cache_dir(key);
    showToast(res.msg);
    refreshCacheSizes(false);
  }

  async function cleanSafeCaches() {
    showToast('正在清理安全缓存，请稍候...');
    const res = await window.pywebview.api.clean_safe_caches();
    showToast(res.msg);
    refreshCacheSizes(false);
  }

  async function toggleAutostart(enabled) {
    const res = await window.pywebview.api.set_autostart(enabled);
    if (!res.ok) {
      document.getElementById('autostartToggle').checked = !enabled;
      showToast('设置失败，请以管理员身份运行');
    } else {
      showToast(enabled ? '已开启开机自启' : '已关闭开机自启');
    }
  }

  async function toggleMinimized(enabled) {
    await window.pywebview.api.set_start_minimized(enabled);
    showToast(enabled ? '已开启启动后最小化到后台' : '已关闭启动后最小化');
  }

  async function toggleScreenHotkey(enabled) {
    await window.pywebview.api.set_screen_off_hotkey(enabled);
    showToast(enabled ? '已开启快捷键息屏 (Ctrl+Shift+Alt+=)' : '已关闭快捷键息屏');
  }

  async function updateInterval(val) {
    const res = await window.pywebview.api.set_interval(val);
    document.getElementById('intervalInput').value = res.interval;
    showToast(`检测间隔已保存为 ${res.interval} 秒`);
  }

  window.addEventListener('pywebviewready', initApp);
</script>
</body>
</html>
"""


# ================= 后台控制器（不直接暴露给 JS） =================
class AppController:
    def __init__(self):
        self.config = load_config()
        self.window = None
        self.tray_icon = None
        self.force_quit = False
        initial_count = clean_namespace(self.config.get("keywords", []))
        self.status_text = f"守护中 · 启动已清理 {initial_count} 项"

    def push_status(self, text):
        self.status_text = text
        if self.window:
            try:
                self.window.evaluate_js(f"updateStatus({json.dumps(text)})")
            except Exception:
                pass

    def background_worker(self):
        while not stop_event.is_set():
            interval = max(5, self.config.get("check_interval_seconds", 30))
            if stop_event.wait(interval):
                break
            count = clean_namespace(self.config.get("keywords", []))
            if count > 0:
                self.push_status(f"后台自动拦截并清理了 {count} 项")

    def on_closing(self):
        if not self.force_quit:
            self.window.hide()
            return False
        return True

    def show_window(self, icon=None, item=None):
        if self.window:
            self.window.show()
            hide_window_title_icon(f"{APP_NAME} {APP_VERSION}")

    def tray_clean_now(self, icon=None, item=None):
        count = clean_namespace(self.config.get("keywords", []))
        self.push_status(f"手动清理完成 · 清理 {count} 项")
        if self.tray_icon:
            self.tray_icon.notify(f"本次清理了 {count} 个多余图标", APP_NAME)

    def quit_app(self, icon=None, item=None):
        self.force_quit = True
        stop_event.set()
        if self.tray_icon:
            self.tray_icon.stop()
        if self.window:
            self.window.destroy()

    def start_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("打开主界面", self.show_window, default=True),
            pystray.MenuItem("立即清理图标", self.tray_clean_now),
            pystray.MenuItem("立即关闭屏幕", lambda icon, item: turn_off_screen()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("完全退出", self.quit_app),
        )
        self.tray_icon = pystray.Icon(APP_NAME, create_tray_image(), APP_NAME, menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()


# ================= 纯净的 JS 桥接层（内部引用用 _ 隐藏） =================
class JsApi:
    def __init__(self, controller: AppController):
        self._ctrl = controller

    def get_initial_state(self):
        caches = [
            {"key": k, "name": v["name"], "desc": v["desc"]}
            for k, v in CACHE_TARGETS.items()
        ]
        return {
            "app_name": APP_NAME,
            "version": APP_VERSION,
            "copyright": COPYRIGHT_TEXT,
            "status": self._ctrl.status_text,
            "config": self._ctrl.config,
            "caches": caches
        }

    def get_cache_sizes(self):
        result = {}
        for key, target in CACHE_TARGETS.items():
            if key == "recycle_bin":
                b = get_recycle_bin_size()
            else:
                b = get_dir_size(target["path"])
            result[key] = {"bytes": b, "text": format_size(b)}
        return result

    def clean_now(self):
        count = clean_namespace(self._ctrl.config.get("keywords", []))
        self._ctrl.status_text = f"手动清理完成 · 清理 {count} 项"
        return {"count": count, "status": self._ctrl.status_text}

    def add_keyword(self, kw):
        kw = str(kw).strip()
        if not kw:
            return {"ok": False, "msg": "关键词不能为空"}
        if kw in self._ctrl.config["keywords"]:
            return {"ok": False, "msg": f"“{kw}”已在拦截列表中"}
        self._ctrl.config["keywords"].append(kw)
        save_config(self._ctrl.config)
        count = clean_namespace(self._ctrl.config["keywords"])
        self._ctrl.status_text = f"已添加“{kw}” · 清理 {count} 项"
        return {"ok": True, "keywords": self._ctrl.config["keywords"], "status": self._ctrl.status_text}

    def remove_keyword(self, kw):
        if kw in self._ctrl.config["keywords"]:
            self._ctrl.config["keywords"].remove(kw)
            save_config(self._ctrl.config)
        return {"ok": True, "keywords": self._ctrl.config["keywords"]}

    def reset_keywords(self):
        self._ctrl.config["keywords"] = list(DEFAULT_KEYWORDS)
        save_config(self._ctrl.config)
        count = clean_namespace(self._ctrl.config["keywords"])
        self._ctrl.status_text = f"已恢复默认词库 · 清理 {count} 项"
        return {"ok": True, "keywords": self._ctrl.config["keywords"], "status": self._ctrl.status_text}

    def open_cache_dir(self, key):
        target = CACHE_TARGETS.get(key)
        if not target:
            return {"ok": False, "msg": "未找到该目录"}
        path = target["path"]
        try:
            if path.startswith("shell:"):
                subprocess.Popen(["explorer", path])
            elif path and os.path.exists(path):
                os.startfile(path)
            else:
                return {"ok": False, "msg": "目录不存在或无权访问"}
            return {"ok": True}
        except Exception:
            return {"ok": False, "msg": "打开目录失败"}

    def clean_cache_dir(self, key):
        target = CACHE_TARGETS.get(key)
        if not target:
            return {"ok": False, "msg": "未找到该项"}
        if key == "wu_cache":
            is_busy, reason = has_pending_windows_update()
            if is_busy:
                return {"ok": False, "msg": f"已跳过：{reason}"}
        if key == "recycle_bin":
            empty_recycle_bin()
            return {"ok": True, "msg": "回收站已清空"}
        deleted, freed = clean_folder_contents(target["path"])
        return {"ok": True, "msg": f"已清理 {deleted} 项，释放 {format_size(freed)}"}

    def clean_safe_caches(self):
        total_deleted = 0
        total_freed = 0
        skipped_wu = False

        for key, target in CACHE_TARGETS.items():
            if not target.get("safe_batch"):
                continue
            if key == "wu_cache":
                is_busy, _ = has_pending_windows_update()
                if is_busy:
                    skipped_wu = True
                    continue
            d, f = clean_folder_contents(target["path"])
            total_deleted += d
            total_freed += f

        msg = f"安全清理完成：共清理 {total_deleted} 项，释放 {format_size(total_freed)}"
        if skipped_wu:
            msg += "（更新进行中，已自动跳过更新缓存）"
        return {"ok": True, "msg": msg}

    def set_autostart(self, enabled):
        enabled = bool(enabled)
        ok = set_autostart(enabled)
        if ok:
            self._ctrl.config["autostart"] = enabled
            save_config(self._ctrl.config)
        return {"ok": ok}

    def set_start_minimized(self, enabled):
        self._ctrl.config["start_minimized"] = bool(enabled)
        save_config(self._ctrl.config)
        return {"ok": True}

    def set_screen_off_hotkey(self, enabled):
        self._ctrl.config["screen_off_hotkey"] = bool(enabled)
        save_config(self._ctrl.config)
        return {"ok": True}

    def set_interval(self, val):
        try:
            interval = max(5, min(3600, int(val)))
        except (ValueError, TypeError):
            interval = 30
        self._ctrl.config["check_interval_seconds"] = interval
        save_config(self._ctrl.config)
        return {"ok": True, "interval": interval}


# ================= 程序入口 =================
def main():
    if not is_admin():
        run_as_admin()

    set_app_user_model_id()

    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() == 183:
        clean_namespace()
        sys.exit(0)

    controller = AppController()
    js_api = JsApi(controller)
    start_hidden = ("--silent" in sys.argv) or controller.config.get("start_minimized", False)
    window_title = f"{APP_NAME} {APP_VERSION}"

    window = webview.create_window(
        title=window_title,
        html=HTML_TEMPLATE,
        js_api=js_api,
        width=480,
        height=600,
        resizable=False,
        hidden=start_hidden
    )
    controller.window = window
    window.events.closing += controller.on_closing
    window.events.shown += lambda: hide_window_title_icon(window_title)

    threading.Thread(target=controller.background_worker, daemon=True).start()
    threading.Thread(
        target=hotkey_listener_worker,
        args=(lambda: controller.config.get("screen_off_hotkey", True),),
        daemon=True
    ).start()
    controller.start_tray()

    webview.start(gui="edgechromium")

    if mutex:
        ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()