import ctypes
from ctypes import wintypes
import json
import os
import shutil
import subprocess
import sys
import threading
import tkinter as tk
from tkinter import ttk
import winreg
from PIL import Image, ImageDraw
import pystray

# ================= 基本信息与版权配置 =================
APP_NAME = "此电脑清理助手"
APP_EDITION = "Lite"
APP_VERSION = "v2.0.0"
APP_USER_MODEL_ID = "OSCIStudio.MyComputerCleaner.Lite"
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
CACHE_TARGETS = [
    {
        "key": "user_temp",
        "name": "用户临时文件 (Temp)",
        "desc": "日常软件运行产生的临时缓存，可放心清理",
        "path": os.environ.get("TEMP", ""),
        "safe_batch": True
    },
    {
        "key": "win_temp",
        "name": "系统临时文件 (Windows\\Temp)",
        "desc": "系统服务与安装包残留，占用中的文件自动跳过",
        "path": os.path.join(WINDIR, "Temp"),
        "safe_batch": True
    },
    {
        "key": "wu_cache",
        "name": "Windows 更新缓存",
        "desc": "已下载的系统更新包（检测到系统正在更新时自动跳过）",
        "path": os.path.join(WINDIR, "SoftwareDistribution", "Download"),
        "safe_batch": True
    },
    {
        "key": "recycle_bin",
        "name": "系统回收站",
        "desc": "已删除文件暂存区（不参与一键全清，需手动清理）",
        "path": "shell:RecycleBinFolder",
        "safe_batch": False
    }
]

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


def enable_high_dpi():
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(1)
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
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
    draw.ellipse((4, 4, 60, 60), fill=(37, 99, 235, 255))
    draw.rounded_rectangle((18, 28, 46, 36), radius=4, fill=(255, 255, 255, 255))
    return image


# ================= 原生轻量级 Tkinter 主界面 =================
class LiteCleanerApp:
    def __init__(self, root: tk.Tk, start_hidden: bool):
        self.root = root
        self.config = load_config()
        self.tray_icon = None
        self.is_cache_busy = False
        self.toast_after_id = None
        self.size_labels = {}

        self.root.title(f"{APP_NAME} {APP_EDITION} {APP_VERSION}")
        self.root.geometry("470x550")
        self.root.resizable(False, False)
        self.root.configure(bg="#f1f5f9")
        self.root.protocol("WM_DELETE_WINDOW", self.hide_window)

        self.setup_styles()
        self.build_ui()
        self.hide_title_icon()
        self.refresh_keyword_list()

        # 启动先清理一次图标
        initial_count = clean_namespace(self.config.get("keywords", []))
        self.set_header_status(f"● 守护中 · 启动已清理 {initial_count} 项")

        # 异步检测缓存占用
        self.refresh_cache_sizes_async(notify=False)

        # 启动后台守护、全局快捷键监听与托盘
        threading.Thread(target=self.background_worker, daemon=True).start()
        threading.Thread(
            target=hotkey_listener_worker,
            args=(lambda: self.config.get("screen_off_hotkey", True), self.on_hotkey_conflict),
            daemon=True
        ).start()
        self.start_tray()

        if start_hidden:
            self.root.withdraw()

    def hide_title_icon(self):
        """隐藏原生窗口左上角小图标，保留标题栏与阴影"""
        try:
            self.root.update_idletasks()
            hwnd = ctypes.windll.user32.GetParent(self.root.winfo_id())
            GWL_EXSTYLE = -20
            WS_EX_DLGMODALFRAME = 0x00000001
            style = ctypes.windll.user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            ctypes.windll.user32.SetWindowLongW(hwnd, GWL_EXSTYLE, style | WS_EX_DLGMODALFRAME)
            ctypes.windll.user32.SetWindowPos(hwnd, 0, 0, 0, 0, 0, 0x0001 | 0x0002 | 0x0004 | 0x0020)
        except Exception:
            pass

    def setup_styles(self):
        style = ttk.Style(self.root)
        for theme in ("vista", "xpnative", "clam"):
            if theme in style.theme_names():
                style.theme_use(theme)
                break

        default_font = ("Microsoft YaHei UI", 9)
        self.root.option_add("*Font", default_font)

        style.configure("TFrame", background="#f1f5f9")
        style.configure("Card.TFrame", background="#ffffff")
        style.configure("TLabel", background="#f1f5f9", foreground="#0f172a")
        style.configure("Card.TLabel", background="#ffffff", foreground="#0f172a")
        style.configure("Muted.TLabel", background="#ffffff", foreground="#64748b", font=("Microsoft YaHei UI", 8))
        style.configure("TCheckbutton", background="#ffffff", foreground="#0f172a")

        style.configure("TNotebook", background="#f1f5f9", borderwidth=0)
        style.configure("TNotebook.Tab", padding=(14, 6), font=("Microsoft YaHei UI", 9, "bold"))

    def build_ui(self):
        header = tk.Frame(self.root, bg="#2563eb", padx=16, pady=14)
        header.pack(fill=tk.X, padx=14, pady=(14, 10))

        left_box = tk.Frame(header, bg="#2563eb")
        left_box.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

        tk.Label(
            left_box,
            text=f"{APP_NAME} ({APP_EDITION})",
            bg="#2563eb",
            fg="#ffffff",
            font=("Microsoft YaHei UI", 12, "bold"),
            anchor="w"
        ).pack(fill=tk.X)

        self.status_var = tk.StringVar(value="● 后台守护运行中...")
        tk.Label(
            left_box,
            textvariable=self.status_var,
            bg="#2563eb",
            fg="#dbeafe",
            font=("Microsoft YaHei UI", 9),
            anchor="w"
        ).pack(fill=tk.X, pady=(4, 0))

        clean_btn = tk.Button(
            header,
            text="立即清理图标",
            bg="#3b82f6",
            fg="#ffffff",
            activebackground="#1d4ed8",
            activeforeground="#ffffff",
            relief=tk.FLAT,
            bd=0,
            padx=12,
            pady=7,
            cursor="hand2",
            font=("Microsoft YaHei UI", 9, "bold"),
            command=self.on_clean_icons_now
        )
        clean_btn.pack(side=tk.RIGHT)

        self.notebook = ttk.Notebook(self.root)
        self.notebook.pack(fill=tk.BOTH, expand=True, padx=14, pady=(0, 6))
        self.notebook.bind("<<NotebookTabChanged>>", self.on_tab_changed)

        self.build_icons_tab()
        self.build_cache_tab()
        self.build_settings_tab()

        self.footer_var = tk.StringVar(value=f"{COPYRIGHT_TEXT} | {APP_VERSION}")
        self.footer_label = tk.Label(
            self.root,
            textvariable=self.footer_var,
            bg="#f1f5f9",
            fg="#64748b",
            font=("Microsoft YaHei UI", 8),
            pady=6
        )
        self.footer_label.pack(fill=tk.X, padx=14, pady=(0, 6))

    # --- Tab 1: 图标拦截 ---
    def build_icons_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=14)
        self.notebook.add(tab, text=" 图标拦截 ")

        top_row = ttk.Frame(tab, style="Card.TFrame")
        top_row.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(top_row, text="拦截关键词列表（匹配名称自动清理）", style="Card.TLabel", font=("Microsoft YaHei UI", 9, "bold")).pack(side=tk.LEFT)
        ttk.Button(top_row, text="恢复默认词库", command=self.on_reset_keywords).pack(side=tk.RIGHT)

        input_row = ttk.Frame(tab, style="Card.TFrame")
        input_row.pack(fill=tk.X, pady=(0, 8))

        self.kw_entry = ttk.Entry(input_row)
        self.kw_entry.pack(side=tk.LEFT, fill=tk.X, expand=True, padx=(0, 6))
        self.kw_entry.bind("<Return>", lambda e: self.on_add_keyword())

        ttk.Button(input_row, text="添加", width=7, command=self.on_add_keyword).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(input_row, text="删除选中", width=9, command=self.on_remove_keyword).pack(side=tk.LEFT)

        list_wrap = ttk.Frame(tab, style="Card.TFrame")
        list_wrap.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(list_wrap)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        self.kw_listbox = tk.Listbox(
            list_wrap,
            yscrollcommand=scrollbar.set,
            selectmode=tk.EXTENDED,
            bd=1,
            relief=tk.SOLID,
            highlightthickness=0,
            activestyle="none",
            font=("Microsoft YaHei UI", 9)
        )
        self.kw_listbox.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
        scrollbar.config(command=self.kw_listbox.yview)

    # --- Tab 2: 缓存清理 ---
    def build_cache_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=14)
        self.notebook.add(tab, text=" 缓存清理 ")

        top_row = ttk.Frame(tab, style="Card.TFrame")
        top_row.pack(fill=tk.X, pady=(0, 8))

        ttk.Label(top_row, text="系统缓存空间检测", style="Card.TLabel", font=("Microsoft YaHei UI", 9, "bold")).pack(side=tk.LEFT)

        btn_box = ttk.Frame(top_row, style="Card.TFrame")
        btn_box.pack(side=tk.RIGHT)
        ttk.Button(btn_box, text="刷新体积", width=9, command=lambda: self.refresh_cache_sizes_async(notify=True)).pack(side=tk.LEFT, padx=(0, 6))
        ttk.Button(btn_box, text="一键清理安全缓存", command=self.on_clean_safe_caches).pack(side=tk.LEFT)

        for idx, item in enumerate(CACHE_TARGETS):
            key = item["key"]
            row = tk.Frame(tab, bg="#f8fafc", bd=1, relief=tk.SOLID, padx=10, pady=8)
            row.pack(fill=tk.X, pady=(0, 8 if idx < len(CACHE_TARGETS) - 1 else 0))

            info_col = tk.Frame(row, bg="#f8fafc")
            info_col.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)

            title_line = tk.Frame(info_col, bg="#f8fafc")
            title_line.pack(fill=tk.X)

            tk.Label(
                title_line,
                text=item["name"],
                bg="#f8fafc",
                fg="#0f172a",
                font=("Microsoft YaHei UI", 9, "bold")
            ).pack(side=tk.LEFT)

            size_lbl = tk.Label(
                title_line,
                text="检测中...",
                bg="#e2e8f0",
                fg="#334155",
                font=("Microsoft YaHei UI", 8, "bold"),
                padx=6,
                pady=1
            )
            size_lbl.pack(side=tk.LEFT, padx=(8, 0))
            self.size_labels[key] = size_lbl

            tk.Label(
                info_col,
                text=item["desc"],
                bg="#f8fafc",
                fg="#64748b",
                font=("Microsoft YaHei UI", 8),
                anchor="w"
            ).pack(fill=tk.X, pady=(3, 0))

            act_col = tk.Frame(row, bg="#f8fafc")
            act_col.pack(side=tk.RIGHT, padx=(8, 0))

            ttk.Button(act_col, text="打开", width=6, command=lambda k=key: self.on_open_cache(k)).pack(side=tk.LEFT, padx=(0, 4))
            ttk.Button(act_col, text="清理", width=6, command=lambda k=key: self.on_clean_cache(k)).pack(side=tk.LEFT)

    # --- Tab 3: 系统设置 ---
    def build_settings_tab(self):
        tab = ttk.Frame(self.notebook, style="Card.TFrame", padding=14)
        self.notebook.add(tab, text=" 系统设置 ")

        ttk.Label(tab, text="守护与启动设置（修改后自动保存）", style="Card.TLabel", font=("Microsoft YaHei UI", 9, "bold")).pack(anchor=tk.W, pady=(0, 10))

        self.autostart_var = tk.BooleanVar(value=self.config.get("autostart", False))
        ttk.Checkbutton(
            tab,
            text="开机自动静默启动（随系统登录自动在托盘运行）",
            variable=self.autostart_var,
            command=self.on_toggle_autostart
        ).pack(anchor=tk.W, pady=(0, 10))

        self.minimized_var = tk.BooleanVar(value=self.config.get("start_minimized", False))
        ttk.Checkbutton(
            tab,
            text="启动后最小化到后台（手动打开时不弹出主界面）",
            variable=self.minimized_var,
            command=self.on_toggle_minimized
        ).pack(anchor=tk.W, pady=(0, 10))

        self.screen_hotkey_var = tk.BooleanVar(value=self.config.get("screen_off_hotkey", True))
        ttk.Checkbutton(
            tab,
            text="启用全局快捷键息屏（Ctrl + Shift + Alt + '+=' 立即关闭屏幕）",
            variable=self.screen_hotkey_var,
            command=self.on_toggle_screen_hotkey
        ).pack(anchor=tk.W, pady=(0, 12))

        interval_row = ttk.Frame(tab, style="Card.TFrame")
        interval_row.pack(fill=tk.X, pady=(0, 16))

        ttk.Label(interval_row, text="后台检测间隔（秒，最低 5 秒）：", style="Card.TLabel").pack(side=tk.LEFT)
        self.interval_var = tk.IntVar(value=self.config.get("check_interval_seconds", 30))
        spin = ttk.Spinbox(
            interval_row,
            from_=5,
            to=3600,
            width=8,
            textvariable=self.interval_var,
            command=self.on_interval_change
        )
        spin.pack(side=tk.LEFT, padx=(6, 0))
        spin.bind("<FocusOut>", lambda e: self.on_interval_change())
        spin.bind("<Return>", lambda e: self.on_interval_change())

        ttk.Separator(tab, orient=tk.HORIZONTAL).pack(fill=tk.X, pady=(4, 12))

        ttk.Label(tab, text="使用说明", style="Card.TLabel", font=("Microsoft YaHei UI", 9, "bold")).pack(anchor=tk.W, pady=(0, 6))
        ttk.Label(
            tab,
            text="1. 点击右上角关闭按钮会最小化到右下角托盘继续守护。\n2. 按下 Ctrl + Shift + Alt + '+=' 可立即关闭显示器电源（移动鼠标唤醒）。\n3. 如需彻底退出程序，请右键托盘图标选择“完全退出”。",
            style="Muted.TLabel",
            justify=tk.LEFT
        ).pack(anchor=tk.W)

    # ================= 状态提示与交互逻辑 =================
    def set_header_status(self, text):
        self.root.after(0, lambda: self.status_var.set(text))

    def show_toast(self, msg, is_error=False):
        def _update():
            if self.toast_after_id:
                self.root.after_cancel(self.toast_after_id)
            self.footer_var.set(msg)
            self.footer_label.configure(
                bg="#fee2e2" if is_error else "#dbeafe",
                fg="#b91c1c" if is_error else "#1d4ed8",
                font=("Microsoft YaHei UI", 8, "bold")
            )
            self.toast_after_id = self.root.after(3000, self.reset_footer)

        self.root.after(0, _update)

    def reset_footer(self):
        self.footer_var.set(f"{COPYRIGHT_TEXT} | {APP_VERSION}")
        self.footer_label.configure(bg="#f1f5f9", fg="#64748b", font=("Microsoft YaHei UI", 8))
        self.toast_after_id = None

    def on_tab_changed(self, event):
        if self.notebook.index(self.notebook.select()) == 1:
            self.refresh_cache_sizes_async(notify=False)

    # --- 图标拦截操作 ---
    def refresh_keyword_list(self):
        self.kw_listbox.delete(0, tk.END)
        for kw in self.config.get("keywords", []):
            self.kw_listbox.insert(tk.END, f"  {kw}")

    def on_clean_icons_now(self):
        count = clean_namespace(self.config.get("keywords", []))
        self.set_header_status(f"● 手动清理完成 · 清理 {count} 项")
        self.show_toast(f"本次清理了 {count} 个多余图标")

    def on_add_keyword(self):
        kw = self.kw_entry.get().strip()
        if not kw:
            return
        if kw in self.config["keywords"]:
            self.show_toast(f"“{kw}”已在拦截列表中", is_error=True)
            return
        self.config["keywords"].append(kw)
        save_config(self.config)
        self.kw_entry.delete(0, tk.END)
        self.refresh_keyword_list()
        count = clean_namespace(self.config["keywords"])
        self.set_header_status(f"● 已添加“{kw}” · 清理 {count} 项")
        self.show_toast(f"已添加“{kw}”并保存")

    def on_remove_keyword(self):
        selected = self.kw_listbox.curselection()
        if not selected:
            self.show_toast("请先在列表中选择要删除的关键词", is_error=True)
            return
        removed = []
        for idx in reversed(selected):
            kw = self.kw_listbox.get(idx).strip()
            if kw in self.config["keywords"]:
                self.config["keywords"].remove(kw)
                removed.append(kw)
        save_config(self.config)
        self.refresh_keyword_list()
        self.show_toast(f"已移除 {len(removed)} 个关键词")

    def on_reset_keywords(self):
        self.config["keywords"] = list(DEFAULT_KEYWORDS)
        save_config(self.config)
        self.refresh_keyword_list()
        count = clean_namespace(self.config["keywords"])
        self.set_header_status(f"● 已恢复默认词库 · 清理 {count} 项")
        self.show_toast("已恢复默认拦截词库并完成扫描")

    # --- 缓存清理操作 ---
    def refresh_cache_sizes_async(self, notify=False):
        for lbl in self.size_labels.values():
            lbl.configure(text="检测中...", bg="#e2e8f0", fg="#334155")

        def _worker():
            sizes = {}
            for item in CACHE_TARGETS:
                key = item["key"]
                b = get_recycle_bin_size() if key == "recycle_bin" else get_dir_size(item["path"])
                sizes[key] = (b, format_size(b))

            def _apply():
                for key, (b, text) in sizes.items():
                    lbl = self.size_labels.get(key)
                    if lbl:
                        if b > 500 * 1024 * 1024:
                            lbl.configure(text=text, bg="#fef3c7", fg="#b45309")
                        else:
                            lbl.configure(text=text, bg="#e2e8f0", fg="#334155")
                if notify:
                    self.show_toast("空间占用检测已更新")

            self.root.after(0, _apply)

        threading.Thread(target=_worker, daemon=True).start()

    def on_open_cache(self, key):
        target = next((t for t in CACHE_TARGETS if t["key"] == key), None)
        if not target:
            return
        path = target["path"]
        try:
            if path.startswith("shell:"):
                subprocess.Popen(["explorer", path])
            elif path and os.path.exists(path):
                os.startfile(path)
            else:
                self.show_toast("目录不存在或无权访问", is_error=True)
        except Exception:
            self.show_toast("打开目录失败", is_error=True)

    def on_clean_cache(self, key):
        if self.is_cache_busy:
            self.show_toast("正在执行清理任务，请稍候...", is_error=True)
            return
        target = next((t for t in CACHE_TARGETS if t["key"] == key), None)
        if not target:
            return

        self.is_cache_busy = True
        self.show_toast(f"正在清理 {target['name']}...")

        def _worker():
            try:
                if key == "wu_cache":
                    is_busy, reason = has_pending_windows_update()
                    if is_busy:
                        self.show_toast(f"已跳过：{reason}", is_error=True)
                        return
                if key == "recycle_bin":
                    empty_recycle_bin()
                    self.show_toast("回收站已清空")
                else:
                    deleted, freed = clean_folder_contents(target["path"])
                    self.show_toast(f"已清理 {deleted} 项，释放 {format_size(freed)}")
            finally:
                self.is_cache_busy = False
                self.refresh_cache_sizes_async(notify=False)

        threading.Thread(target=_worker, daemon=True).start()

    def on_clean_safe_caches(self):
        if self.is_cache_busy:
            self.show_toast("正在执行清理任务，请稍候...", is_error=True)
            return

        self.is_cache_busy = True
        self.show_toast("正在清理安全缓存，请稍候...")

        def _worker():
            try:
                total_deleted = 0
                total_freed = 0
                skipped_wu = False

                for target in CACHE_TARGETS:
                    if not target.get("safe_batch"):
                        continue
                    if target["key"] == "wu_cache":
                        is_busy, _ = has_pending_windows_update()
                        if is_busy:
                            skipped_wu = True
                            continue
                    d, f = clean_folder_contents(target["path"])
                    total_deleted += d
                    total_freed += f

                msg = f"安全清理完成：清理 {total_deleted} 项，释放 {format_size(total_freed)}"
                if skipped_wu:
                    msg += "（更新中已跳过更新缓存）"
                self.show_toast(msg)
            finally:
                self.is_cache_busy = False
                self.refresh_cache_sizes_async(notify=False)

        threading.Thread(target=_worker, daemon=True).start()

    # --- 系统设置操作 ---
    def on_toggle_autostart(self):
        target = self.autostart_var.get()
        if set_autostart(target):
            self.config["autostart"] = target
            save_config(self.config)
            self.show_toast("已开启开机自启" if target else "已关闭开机自启")
        else:
            self.autostart_var.set(not target)
            self.show_toast("设置失败，请确认已以管理员身份运行", is_error=True)

    def on_toggle_minimized(self):
        val = self.minimized_var.get()
        self.config["start_minimized"] = val
        save_config(self.config)
        self.show_toast("已开启启动后最小化到后台" if val else "已关闭启动后最小化")

    def on_toggle_screen_hotkey(self):
        val = self.screen_hotkey_var.get()
        self.config["screen_off_hotkey"] = val
        save_config(self.config)
        self.show_toast("已开启快捷键息屏 (Ctrl+Shift+Alt+=)" if val else "已关闭快捷键息屏")

    def on_hotkey_conflict(self):
        self.root.after(800, lambda: self.show_toast("快捷键 Ctrl+Shift+Alt+= 已被其他程序占用", is_error=True))

    def on_interval_change(self):
        try:
            val = max(5, min(3600, int(self.interval_var.get())))
        except (ValueError, tk.TclError):
            val = 30
        self.interval_var.set(val)
        self.config["check_interval_seconds"] = val
        save_config(self.config)
        self.show_toast(f"检测间隔已保存为 {val} 秒")

    # --- 后台守护与托盘 ---
    def background_worker(self):
        while not stop_event.is_set():
            interval = max(5, self.config.get("check_interval_seconds", 30))
            if stop_event.wait(interval):
                break
            count = clean_namespace(self.config.get("keywords", []))
            if count > 0:
                self.set_header_status(f"● 后台自动拦截并清理了 {count} 项")

    def tray_clean_now(self, icon=None, item=None):
        count = clean_namespace(self.config.get("keywords", []))
        self.set_header_status(f"● 手动清理完成 · 清理 {count} 项")
        if self.tray_icon:
            self.tray_icon.notify(f"本次清理了 {count} 个多余图标", f"{APP_NAME} {APP_EDITION}")

    def hide_window(self):
        self.root.withdraw()

    def show_window(self):
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.hide_title_icon()

    def quit_app(self):
        stop_event.set()
        if self.tray_icon:
            self.tray_icon.stop()
        self.root.destroy()

    def start_tray(self):
        menu = pystray.Menu(
            pystray.MenuItem("打开主界面", lambda icon, item: self.root.after(0, self.show_window), default=True),
            pystray.MenuItem("立即清理图标", lambda icon, item: self.root.after(0, self.tray_clean_now)),
            pystray.MenuItem("立即关闭屏幕", lambda icon, item: turn_off_screen()),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("完全退出", lambda icon, item: self.root.after(0, self.quit_app)),
        )
        self.tray_icon = pystray.Icon(APP_NAME, create_tray_image(), f"{APP_NAME} {APP_EDITION}", menu)
        threading.Thread(target=self.tray_icon.run, daemon=True).start()


# ================= 程序入口 =================
def main():
    if not is_admin():
        run_as_admin()

    set_app_user_model_id()

    mutex = ctypes.windll.kernel32.CreateMutexW(None, False, MUTEX_NAME)
    if ctypes.windll.kernel32.GetLastError() == 183:
        clean_namespace()
        sys.exit(0)

    enable_high_dpi()
    config = load_config()
    start_hidden = ("--silent" in sys.argv) or config.get("start_minimized", False)

    root = tk.Tk()
    LiteCleanerApp(root, start_hidden=start_hidden)
    root.mainloop()

    if mutex:
        ctypes.windll.kernel32.CloseHandle(mutex)


if __name__ == "__main__":
    main()