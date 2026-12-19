import csv
import json
import os
import queue
import shutil
import sys
import threading
import time
import traceback
from collections import OrderedDict
import tkinter as tk
from tkinter import filedialog, messagebox, ttk

from pypdf import PdfReader, PdfWriter


# ====== 拖拽支持 ======
try:
    from tkinterdnd2 import DND_FILES, TkinterDnD

    root = TkinterDnD.Tk()
    DND_AVAILABLE = True
except Exception:
    root = tk.Tk()
    DND_AVAILABLE = False


root.title("PDF Tools")
root.geometry("1100x900")
root.minsize(1100, 900)
root.configure(bg="#eef2f7")
VERSION = "v4.0.0"


def ui(func):
    root.after(0, func)


LOG_FLUSH_MS = 40
PROGRESS_UPDATE_INTERVAL = 0.08
PREVIEW_THUMB_WIDTH = 150
PREVIEW_THUMB_MAX_HEIGHT = 210
PREVIEW_TILE_WIDTH = 172
PREVIEW_TILE_HEIGHT = 250
PREVIEW_TILE_X_STEP = 188
PREVIEW_TILE_Y_STEP = 266
PREVIEW_REDRAW_DELAY_MS = 16
log_lock = threading.Lock()
pending_logs = []
log_flush_scheduled = False
last_progress_update = 0.0


def resource_path(relative_path):
    try:
        base_path = sys._MEIPASS
    except Exception:
        base_path = os.path.abspath(".")

    return os.path.join(base_path, relative_path)


icon_path = resource_path("icon.ico")


def set_window_icon(window):
    try:
        if os.path.exists(icon_path):
            window.iconbitmap(icon_path)
            if window is root:
                window.iconbitmap(default=icon_path)
    except Exception:
        pass


set_window_icon(root)


# ====== 样式 ======
style = ttk.Style()
style.theme_use("default")

style.configure(
    "Vertical.TScrollbar",
    background="#2b2b2b",
    troughcolor="#1a1a1a",
    bordercolor="#1a1a1a",
)
style.map("Vertical.TScrollbar", background=[("active", "#444")])

style.configure(
    "Horizontal.TScrollbar",
    background="#2b2b2b",
    troughcolor="#1a1a1a",
    bordercolor="#1a1a1a",
)
style.map("Horizontal.TScrollbar", background=[("active", "#444")])

style.configure(
    "green.Horizontal.TProgressbar",
    troughcolor="#e8edf3",
    background="#45b36b",
    lightcolor="#45b36b",
    darkcolor="#45b36b",
)
style.configure(
    "blue.Horizontal.TProgressbar",
    troughcolor="#e8edf3",
    background="#4f8edb",
    lightcolor="#4f8edb",
    darkcolor="#4f8edb",
)
style.configure(
    "red.Horizontal.TProgressbar",
    troughcolor="#e8edf3",
    background="#d95f59",
    lightcolor="#d95f59",
    darkcolor="#d95f59",
)


# ====== 变量 ======
input_pdf = tk.StringVar()
output_dir = tk.StringVar(value=os.path.join(os.getcwd(), "output"))
output_csv = tk.BooleanVar(value=False)
preview_on_drop = tk.BooleanVar(value=False)
settings_path = os.path.join(os.path.dirname(os.path.abspath(sys.argv[0])), "pdf_tools_settings.json")
try:
    with open(settings_path, encoding="utf-8") as settings_file:
        saved_settings = json.load(settings_file)
except (OSError, ValueError):
    saved_settings = {}
if not isinstance(saved_settings, dict):
    saved_settings = {}
hide_log = tk.BooleanVar(value=saved_settings.get("hide_log") is True)
preferred_hide_log = hide_log.get()
output_csv.set(saved_settings.get("output_csv") is True)
preview_on_drop.set(saved_settings.get("preview_on_drop") is True)
multi_files = []
is_processing = False
visual_split_ranges = []
visual_split_path = ""


# ====== 颜色 ======
CARD = "#ffffff"
PRIMARY = "#4a90e2"
PRIMARY_HOVER = "#357ABD"
TEXT = "#2f3640"
MUTED = "#667085"
LOG_BG = "#111111"
FONT_TITLE = ("微软雅黑", 12, "bold")
FONT_TEXT = ("微软雅黑", 11)
FONT_SMALL = ("微软雅黑", 10)
FONT_BUTTON = ("微软雅黑", 11)
FONT_RUN = ("微软雅黑", 13, "bold")
FONT_LOG_TITLE = ("微软雅黑", 12, "bold")
FONT_LOG = ("Consolas", 11)


# ====== 主布局 ======
GAP = 12
CARD_Y_PAD = 7
TOP_HEADER_HEIGHT = 70
LOG_BOTTOM_OFFSET = 22

main = tk.Frame(root, bg="#eef2f7")
main.pack(fill="both", expand=True, padx=GAP, pady=GAP)
main.rowconfigure(0, weight=1)
main.columnconfigure(0, weight=1, uniform="main")
main.columnconfigure(1, weight=1, uniform="main")

left = tk.Frame(main, bg="#eef2f7")
right = tk.Frame(main, bg=LOG_BG)

left.grid(row=0, column=0, sticky="nsew", padx=(0, GAP // 2), pady=0)
right.grid(
    row=0,
    column=1,
    sticky="nsew",
    padx=(GAP // 2, 0),
    pady=(CARD_Y_PAD, LOG_BOTTOM_OFFSET),
)


log_width_to_restore = None


def save_ui_settings():
    try:
        with open(settings_path, "w", encoding="utf-8") as settings_file:
            json.dump({
                "hide_log": preferred_hide_log,
                "output_csv": output_csv.get(),
                "preview_on_drop": preview_on_drop.get(),
            }, settings_file)
    except OSError as exc:
        log(f"[WARN]无法保存界面设置:{exc}", "warn")


def update_log_visibility(save=True):
    global log_width_to_restore, preferred_hide_log
    if save:
        preferred_hide_log = hide_log.get()
    root.update_idletasks()
    width = root.winfo_width()
    height = root.winfo_height()
    center_x = root.winfo_x() + width // 2

    def resize_centered(target_width):
        x = max(0, center_x - target_width // 2)
        root.geometry(f"{target_width}x{height}+{x}+{root.winfo_y()}")

    if hide_log.get():
        if log_width_to_restore is None:
            log_width_to_restore = width - left.winfo_width() - 2 * GAP
        target_width = left.winfo_width() + 2 * GAP
        right.grid_remove()
        left.grid_configure(padx=0)
        main.columnconfigure(0, weight=1, uniform="")
        main.columnconfigure(1, weight=0, uniform="")
        root.minsize(550, 900)
        resize_centered(target_width)
    else:
        left.grid_configure(padx=(0, GAP // 2))
        main.columnconfigure(0, weight=1, uniform="main")
        main.columnconfigure(1, weight=1, uniform="main")
        right.grid()
        if log_width_to_restore is not None:
            target_width = width + log_width_to_restore
            log_width_to_restore = None
            root.minsize(1100, 900)
            resize_centered(target_width)
    if save:
        save_ui_settings()


# ====== 工具函数 ======
def log(msg, level="info"):
    global log_flush_scheduled
    now = time.strftime("%H:%M:%S")

    if isinstance(msg, str):
        msg = msg.replace("\\", "/")

    with log_lock:
        pending_logs.append((now, msg, level))
        should_schedule = not log_flush_scheduled
        log_flush_scheduled = True

    if should_schedule:
        ui(lambda: root.after(LOG_FLUSH_MS, flush_logs))


def flush_logs():
    global log_flush_scheduled

    with log_lock:
        items = pending_logs[:]
        pending_logs.clear()
        log_flush_scheduled = False

    if not items:
        return

    if hide_log.get() and any(level == "error" for _, _, level in items):
        hide_log.set(False)
        update_log_visibility(save=False)

    for now, msg, level in items:
        text_log.insert("end", f"[{now}]{msg}\n", level)
    text_log.see("end")

    with log_lock:
        has_more = bool(pending_logs)
        if has_more:
            log_flush_scheduled = True

    if has_more:
        root.after(LOG_FLUSH_MS, flush_logs)


def log_block(title):
    log("==========" + title + "==========")


def init_log_tags():
    colors = {
        "info": "#cccccc",
        "ok": "#00ffcc",
        "warn": "#ffcc00",
        "error": "#ff4d4f",
    }
    for tag, color in colors.items():
        text_log.tag_config(tag, foreground=color)


def set_progress(
    style_name=None,
    mode=None,
    value=None,
    text=None,
    start=False,
    stop=False,
    force=False,
):
    global last_progress_update

    now = time.monotonic()
    has_state_change = style_name is not None or mode is not None or start or stop
    if not force and not has_state_change and value is not None:
        if now - last_progress_update < PROGRESS_UPDATE_INTERVAL and value < 100:
            return
    last_progress_update = now

    def update():
        if stop:
            progress.stop()
        if style_name or mode:
            kwargs = {}
            if style_name:
                kwargs["style"] = style_name
            if mode:
                kwargs["mode"] = mode
            progress.config(**kwargs)
        if value is not None:
            progress["value"] = value
        if text is not None:
            progress_label.config(text=text)
        if start:
            progress.start(10)

    ui(update)


def reset_processing():
    global is_processing
    is_processing = False

    def update():
        btn_run.config(state=tk.NORMAL)

    ui(update)


def parse_input(text):
    raw = text.replace("，", ",")
    out = []
    for part in raw.split(","):
        for line in part.splitlines():
            value = line.strip()
            if value:
                out.append(value)
    return out


def format_page_ranges(ranges):
    return ",".join(f"{start}-{end}" if start != end else str(start) for start, end in ranges)


def pair_checked_pages(checked_pages):
    ranges = []
    pages = sorted(set(checked_pages))
    for index in range(0, len(pages), 2):
        start = pages[index]
        end = pages[index + 1] if index + 1 < len(pages) else start
        if end < start:
            start, end = end, start
        ranges.append((start, end))
    return ranges


def set_visual_split(path, ranges):
    global visual_split_path, visual_split_ranges
    visual_split_path = path
    visual_split_ranges = ranges[:]
    text_rules.delete("1.0", "end")
    text_rules.insert("1.0", format_page_ranges(ranges))
    log(f"[INFO]已设置预览拆分:{format_page_ranges(ranges)}")


def clear_visual_split():
    global visual_split_path, visual_split_ranges
    visual_split_path = ""
    visual_split_ranges = []


def compose_names(name_inputs):
    first_text, second_text = name_inputs
    first_names = parse_input(first_text)
    second_names = parse_input(second_text)

    if not second_names:
        return first_names, None

    if len(first_names) < len(second_names) or len(first_names) - len(second_names) > 1:
        return [], "第二组有数据时，两组数量必须按左、右交替匹配"

    names = []
    for index, first_name in enumerate(first_names):
        names.append(first_name)
        if index < len(second_names):
            names.append(second_names[index])
    return names, None


def validate_names(names, expected_count, error=None):
    if error:
        log(f"[ERROR]{error}", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return False

    if len(names) != expected_count:
        log("[ERROR]名称数量不一致", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return False

    if len(names) != len(set(names)):
        log("[ERROR]存在重复名称", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return False

    return True


def clear_folder_contents(folder):
    for name in os.listdir(folder):
        path = os.path.join(folder, name)
        if os.path.isdir(path) and not os.path.islink(path):
            shutil.rmtree(path)
        else:
            os.remove(path)


def output_dir_has_contents(outdir):
    if not outdir or not os.path.isdir(outdir) or not os.listdir(outdir):
        return False

    folder_path = os.path.abspath(outdir)
    cwd_path = os.path.abspath(os.getcwd())
    if folder_path == cwd_path:
        log("[WARN]输出路径为当前程序目录，已跳过清空提示", "warn")
        return False

    return True


def ask_clear_output_dir(outdir):
    def ask():
        return messagebox.askyesnocancel(
            "输出文件夹不为空",
            "输出文件夹不为空，是否清空后继续？\n\n"
            "选择“是”：清空文件夹后继续。\n"
            "选择“否”：不清空，直接继续。\n"
            "选择“取消”：停止本次处理。",
        )

    if threading.current_thread() is threading.main_thread():
        return ask()

    result = {"answer": False}
    done = threading.Event()

    def run_ask():
        try:
            result["answer"] = ask()
        finally:
            done.set()

    ui(run_ask)
    done.wait()
    return result["answer"]


def prepare_output_dir(outdir):
    if not output_dir_has_contents(outdir):
        return True

    answer = ask_clear_output_dir(outdir)
    if answer is None:
        log("[INFO]用户取消操作，本次处理已停止")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="已取消",
            stop=True,
            force=True,
        )
        return False
    if not answer:
        log("[INFO]未清空输出文件夹，继续处理")
        return True

    try:
        clear_folder_contents(outdir)
        log(f"[INFO]已清空输出文件夹:{outdir}")
        return True
    except Exception as exc:
        messagebox.showerror("清空失败", f"无法清空输出文件夹：\n{exc}")
        log(f"[ERROR]清空输出文件夹失败:{exc}", "error")
        return False


def unique_output_path(outdir, file_name):
    base, ext = os.path.splitext(file_name)
    path = os.path.join(outdir, file_name)
    if not os.path.exists(path):
        return path, file_name

    index = 1
    while True:
        candidate_name = f"{base}_{index}{ext}"
        candidate_path = os.path.join(outdir, candidate_name)
        if not os.path.exists(candidate_path):
            return candidate_path, candidate_name
        index += 1


def build_splits(rule, total):
    if not rule:
        raise ValueError("拆分规则不能为空")

    parts = parse_input(rule.replace("、", ",").replace("，", ","))
    loop = parts[-1] in ("*", "＊") if parts else False
    if loop:
        parts = parts[:-1]

    splits = [int(item) for item in parts]
    if not splits or any(num <= 0 for num in splits):
        raise ValueError("拆分规则必须全部为大于 0 的数字")

    if loop:
        loop_splits = []
        split_total = 0
        loop_total = sum(splits)
        if total % loop_total:
            remainder = total % loop_total
            warning = f"拆分规则无法完整循环，最后一轮剩余 {remainder} 页"
            ui(lambda: messagebox.showwarning("循环未完成", warning))
            log(
                f"[WARN]{warning}",
                "warn",
            )
        while split_total < total:
            for size in splits:
                loop_splits.append(size)
                split_total += size
                if split_total >= total:
                    break
        return loop_splits

    if len(splits) == 1:
        size = splits[0]
        count = total // size
        if total % size:
            count += 1
        return [size] * count

    split_total = sum(splits)
    if split_total < total:
        rest = total - split_total
        log(f"[WARN]拆分规则少于总页数，剩余 {rest} 页不会自动追加", "warn")
    elif split_total > total:
        log(f"[WARN]拆分规则总页数 {split_total} 超过 PDF 总页数 {total}，校验会提示不一致", "warn")

    return splits


# ====== 卡片 ======
def card(title, parent=left):
    frame = tk.Frame(parent, bg=CARD, highlightthickness=1, highlightbackground="#dcdfe6")
    frame.pack(fill="x", padx=8, pady=CARD_Y_PAD)

    tk.Label(
        frame,
        text=title,
        bg=CARD,
        font=("微软雅黑", 11, "bold"),
        fg=TEXT,
    ).pack(anchor="w", padx=14, pady=(10, 4))

    return frame


def styled_entry(parent, var=None):
    entry = tk.Entry(
        parent,
        textvariable=var,
        font=("微软雅黑", 10),
        relief="flat",
        highlightthickness=1,
        highlightbackground="#c0c4cc",
        highlightcolor=PRIMARY,
    )
    entry.pack(fill="x", padx=14, pady=6, ipady=7)
    return entry


def styled_text(parent, h=6):
    text = tk.Text(
        parent,
        height=h,
        font=("Consolas", 10),
        relief="flat",
        highlightthickness=1,
        highlightbackground="#c0c4cc",
        highlightcolor=PRIMARY,
    )
    text.pack(fill="both", padx=14, pady=(6, 12))
    return text


def styled_name_texts(parent, h=5):
    frame = tk.Frame(parent, bg=CARD)
    frame.pack(fill="both", padx=14, pady=(6, 12))
    frame.columnconfigure(0, weight=1, uniform="names")
    frame.columnconfigure(1, weight=1, uniform="names")

    left_text = tk.Text(
        frame,
        height=h,
        font=("Consolas", 10),
        relief="flat",
        highlightthickness=1,
        highlightbackground="#c0c4cc",
        highlightcolor=PRIMARY,
    )
    right_text = tk.Text(
        frame,
        height=h,
        font=("Consolas", 10),
        relief="flat",
        highlightthickness=1,
        highlightbackground="#c0c4cc",
        highlightcolor=PRIMARY,
    )
    left_text.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
    right_text.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
    return left_text, right_text


def action_button(parent, text, command):
    btn = tk.Button(
        parent,
        text=text,
        width=12,
        bg=PRIMARY,
        fg="white",
        relief="flat",
        activebackground=PRIMARY_HOVER,
        activeforeground="white",
        cursor="hand2",
        command=command,
    )
    btn.pack(anchor="e", padx=14, pady=(2, 12), ipadx=18, ipady=5)
    hover(btn)
    return btn


class Tooltip:
    MAX_WRAP_LENGTH = 380
    EDGE_PADDING = 8
    POINTER_OFFSET = 16

    def __init__(self, widget, text):
        self.widget = widget
        self.text = text
        self.tip = None
        self.hide_job = None
        widget.bind("<Enter>", self.show)
        widget.bind("<Leave>", self.schedule_hide)
        widget.bind("<Motion>", self.move)

    def show(self, event=None):
        self.cancel_hide()
        if self.tip:
            return

        self.tip = tk.Toplevel(self.widget)
        self.tip.wm_overrideredirect(True)
        self.tip.configure(bg="#d0d5dd")
        self.tip.bind("<Enter>", self.cancel_hide)
        self.tip.bind("<Leave>", self.schedule_hide)

        wrap_length = max(260, min(self.MAX_WRAP_LENGTH, root.winfo_width() - 120))

        label = tk.Label(
            self.tip,
            text=self.text,
            justify="left",
            bg="#ffffff",
            fg=TEXT,
            font=("微软雅黑", 9),
            relief="flat",
            padx=12,
            pady=10,
            wraplength=wrap_length,
        )
        label.pack(padx=1, pady=1)

        self.move(event)

    def move(self, event=None):
        if not self.tip:
            return

        self.tip.update_idletasks()
        root_x = root.winfo_rootx()
        root_y = root.winfo_rooty()
        root_width = root.winfo_width()
        root_height = root.winfo_height()
        max_width = max(1, root_width - self.EDGE_PADDING * 2)
        max_height = max(1, root_height - self.EDGE_PADDING * 2)
        tip_width = min(self.tip.winfo_reqwidth(), max_width)
        tip_height = min(self.tip.winfo_reqheight(), max_height)

        x = self.widget.winfo_pointerx() + self.POINTER_OFFSET
        y = self.widget.winfo_pointery() + self.POINTER_OFFSET
        x = min(x, root_x + root_width - tip_width - self.EDGE_PADDING)
        y = min(y, root_y + root_height - tip_height - self.EDGE_PADDING)
        x = max(root_x + self.EDGE_PADDING, x)
        y = max(root_y + self.EDGE_PADDING, y)
        self.tip.wm_geometry(f"{tip_width}x{tip_height}+{x}+{y}")

    def hide(self, event=None):
        self.hide_job = None
        if self.tip:
            self.tip.destroy()
            self.tip = None

    def schedule_hide(self, event=None):
        self.cancel_hide()
        self.hide_job = self.widget.after(250, self.hide)

    def cancel_hide(self, event=None):
        if self.hide_job:
            self.widget.after_cancel(self.hide_job)
            self.hide_job = None


def hover(btn):
    btn.bind("<Enter>", lambda event: btn.config(bg=PRIMARY_HOVER))
    btn.bind("<Leave>", lambda event: btn.config(bg=PRIMARY))


def render_pdf_page_data(doc, page_index, width=150, max_height=None):
    import fitz

    page = doc.load_page(page_index)
    scale = width / page.rect.width
    if max_height:
        scale = min(scale, max_height / page.rect.height)
    matrix = fitz.Matrix(scale, scale)
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    return pix.tobytes("ppm")


def render_pdf_thumbnail(path, page_index, width=150, max_height=None):
    try:
        import fitz

        with fitz.open(path) as doc:
            data = render_pdf_page_data(doc, page_index, width, max_height)
        return tk.PhotoImage(data=data, format="PPM")
    except Exception:
        return None


def make_placeholder_thumbnail(parent, page_num, width=150, height=210):
    canvas = tk.Canvas(
        parent,
        width=width,
        height=height,
        bg="#f8fafc",
        highlightthickness=1,
        highlightbackground="#d0d5dd",
    )
    canvas.create_text(
        width // 2,
        height // 2,
        text=f"第 {page_num} 页",
        fill=MUTED,
        font=("微软雅黑", 13, "bold"),
    )
    return canvas


def show_page_zoom(path, page_index, page_num):
    zoom = tk.Toplevel(root)
    set_window_icon(zoom)
    zoom.title(f"第 {page_num} 页")
    zoom.configure(bg="#111827")
    try:
        zoom.state("zoomed")
    except Exception:
        zoom.geometry(
            f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0"
        )

    frame = tk.Frame(zoom, bg="#111827")
    frame.pack(fill="both", expand=True)
    canvas = tk.Canvas(frame, bg="#111827", highlightthickness=0)
    scroll_y = ttk.Scrollbar(frame, orient="vertical", command=canvas.yview)
    scroll_x = ttk.Scrollbar(frame, orient="horizontal", command=canvas.xview)
    canvas.configure(yscrollcommand=scroll_y.set, xscrollcommand=scroll_x.set)
    scroll_y.pack(side="right", fill="y")
    scroll_x.pack(side="bottom", fill="x")
    canvas.pack(side="left", fill="both", expand=True)

    zoom_state = {"factor": 1.0, "fit_width": 900, "fit_height": 900}

    def fit_size():
        zoom.update_idletasks()
        zoom_state["fit_width"] = max(400, canvas.winfo_width() - 40)
        zoom_state["fit_height"] = max(400, canvas.winfo_height() - 40)

    def draw_page():
        fit_size()
        target_width = int(zoom_state["fit_width"] * zoom_state["factor"])
        target_height = int(zoom_state["fit_height"] * zoom_state["factor"])
        canvas.delete("all")
        image = render_pdf_thumbnail(
            path,
            page_index,
            width=target_width,
            max_height=target_height,
        )
        if image:
            canvas_width = max(canvas.winfo_width(), image.width() + 40)
            canvas_height = max(canvas.winfo_height(), image.height() + 40)
            x = max(20, (canvas_width - image.width()) // 2)
            y = max(20, (canvas_height - image.height()) // 2)
            canvas.create_image(x, y, image=image, anchor="nw")
            canvas.configure(scrollregion=(0, 0, canvas_width, canvas_height))
            zoom.preview_image = image
        else:
            canvas.create_text(
                420,
                260,
                text=f"第 {page_num} 页\n当前环境未安装 PyMuPDF，无法渲染放大预览。",
                fill="white",
                font=("微软雅黑", 18, "bold"),
                justify="center",
            )
            canvas.configure(scrollregion=(0, 0, 840, 520))

    def zoom_in():
        zoom_state["factor"] = min(4.0, zoom_state["factor"] * 1.2)
        draw_page()

    def zoom_out():
        zoom_state["factor"] = max(0.25, zoom_state["factor"] / 1.2)
        draw_page()

    def zoom_fit():
        zoom_state["factor"] = 1.0
        draw_page()

    zoom.bind("<Escape>", lambda event: zoom.destroy())
    zoom.bind("<Control-plus>", lambda event: zoom_in())
    zoom.bind("<Control-equal>", lambda event: zoom_in())
    zoom.bind("<Control-minus>", lambda event: zoom_out())

    def on_zoom_mousewheel(event):
        if event.state & 0x0004:
            if event.delta > 0:
                zoom_in()
            else:
                zoom_out()
            return "break"
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        return "break"

    canvas.bind("<MouseWheel>", on_zoom_mousewheel)
    zoom.after(80, draw_page)


def show_pdf_preview_legacy(path):
    try:
        reader = PdfReader(path)
        total_pages = len(reader.pages)
    except Exception as exc:
        messagebox.showerror("预览失败", f"无法读取 PDF：\n{exc}")
        log(f"[ERROR]预览读取失败:{exc}", "error")
        return

    if total_pages <= 0:
        messagebox.showwarning("预览失败", "PDF 没有可预览页面。")
        return

    window = tk.Toplevel(root)
    set_window_icon(window)
    window.title("PDF 可视化拆分预览")
    window.minsize(760, 560)
    window.configure(bg="#eef2f7")
    try:
        window.state("zoomed")
    except Exception:
        window.geometry(
            f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0"
        )

    header = tk.Frame(window, bg="#eef2f7")
    header.pack(fill="x", padx=14, pady=(12, 8))

    tk.Label(
        header,
        text="勾选页面作为拆分段的起止页：第1个勾选=起始页，第2个勾选=终止页，依次成对。",
        bg="#eef2f7",
        fg=TEXT,
        font=("微软雅黑", 10),
        anchor="w",
    ).pack(fill="x")

    range_var = tk.StringVar(value="未选择拆分范围")
    tk.Label(
        header,
        textvariable=range_var,
        bg="#eef2f7",
        fg=PRIMARY,
        font=("微软雅黑", 10, "bold"),
        anchor="w",
    ).pack(fill="x", pady=(5, 0))

    body = tk.Frame(window, bg="#eef2f7")
    body.pack(fill="both", expand=True, padx=0, pady=(0, 8))
    canvas = tk.Canvas(body, bg="#eef2f7", highlightthickness=0)
    scroll_y = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scroll_y.set)
    scroll_y.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)

    grid = tk.Frame(canvas, bg="#eef2f7")
    canvas_window = canvas.create_window((0, 0), window=grid, anchor="nw")
    page_vars = []
    thumbnails = []
    tiles = []
    columns = {"value": 4}

    def selected_pages():
        return [index + 1 for index, var in enumerate(page_vars) if var.get()]

    def refresh_ranges():
        ranges = pair_checked_pages(selected_pages())
        text = format_page_ranges(ranges) if ranges else "未选择拆分范围"
        if len(selected_pages()) % 2:
            text += "  （最后一个勾选页会作为单页拆分）"
        range_var.set(f"当前范围：{text}")

    def layout_tiles():
        width = max(canvas.winfo_width(), 760)
        tile_step = 188
        side_gap = 32
        usable_width = max(tile_step, width - (side_gap * 2))
        next_columns = max(1, usable_width // tile_step)
        grid_width = next_columns * tile_step
        columns["value"] = next_columns
        canvas.coords(canvas_window, max(0, (canvas.winfo_width() - grid_width) // 2), 0)
        for index, tile in enumerate(tiles):
            tile.grid_configure(
                row=index // columns["value"],
                column=index % columns["value"],
            )

    for index in range(total_pages):
        page_num = index + 1
        tile = tk.Frame(grid, bg=CARD, highlightthickness=1, highlightbackground="#d0d5dd")
        tiles.append(tile)
        tile.grid(row=index // columns["value"], column=index % columns["value"], padx=8, pady=8, sticky="n")

        preview = render_pdf_thumbnail(path, index)
        if preview:
            thumbnails.append(preview)
            image_label = tk.Label(tile, image=preview, bg=CARD)
            image_label.pack(padx=8, pady=(8, 4))
            image_label.bind(
                "<Button-1>",
                lambda event, page_index=index, num=page_num: show_page_zoom(path, page_index, num),
            )
            image_label.config(cursor="hand2")
        else:
            placeholder = make_placeholder_thumbnail(tile, page_num)
            placeholder.pack(padx=8, pady=(8, 4))
            placeholder.bind(
                "<Button-1>",
                lambda event, page_index=index, num=page_num: show_page_zoom(path, page_index, num),
            )

        var = tk.BooleanVar(value=False)
        page_vars.append(var)
        check = tk.Checkbutton(
            tile,
            variable=var,
            command=refresh_ranges,
            bg=CARD,
            activebackground=CARD,
            selectcolor=CARD,
        )
        check.place(x=6, y=6)

        tk.Label(
            tile,
            text=f"第 {page_num} 页",
            bg=CARD,
            fg=TEXT,
            font=("微软雅黑", 9),
        ).pack(pady=(0, 8))

    window.preview_images = thumbnails

    def update_scroll_region(event=None):
        layout_tiles()
        canvas.configure(scrollregion=canvas.bbox("all"))

    def on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    grid.bind("<Configure>", update_scroll_region)
    canvas.bind("<Configure>", update_scroll_region)
    window.bind("<MouseWheel>", on_mousewheel)

    buttons = tk.Frame(window, bg="#eef2f7")
    buttons.pack(fill="x", padx=14, pady=(0, 12))

    def clear_selection():
        for var in page_vars:
            var.set(False)
        refresh_ranges()

    def use_selection():
        ranges = pair_checked_pages(selected_pages())
        if not ranges:
            messagebox.showwarning("未选择页面", "请至少勾选一个页面作为拆分范围。")
            return
        set_visual_split(path, ranges)
        window.destroy()

    tk.Button(
        buttons,
        text="清空选择",
        bg="#98a2b3",
        fg="white",
        relief="flat",
        command=clear_selection,
    ).pack(side="left", ipadx=16, ipady=5)
    tk.Button(
        buttons,
        text="取消",
        bg="#98a2b3",
        fg="white",
        relief="flat",
        command=window.destroy,
    ).pack(side="right", padx=(8, 0), ipadx=16, ipady=5)
    tk.Button(
        buttons,
        text="使用选择",
        bg=PRIMARY,
        fg="white",
        activebackground=PRIMARY_HOVER,
        activeforeground="white",
        relief="flat",
        command=use_selection,
    ).pack(side="right", ipadx=18, ipady=5)

    refresh_ranges()


# ====== 文件 ======
def show_pdf_preview(path):
    try:
        reader = PdfReader(path)
        total_pages = len(reader.pages)
    except Exception as exc:
        messagebox.showerror("预览失败", f"无法读取 PDF：\n{exc}")
        log(f"[ERROR]预览读取失败:{exc}", "error")
        return

    if total_pages <= 0:
        messagebox.showwarning("预览失败", "PDF 没有可预览页面。")
        return

    window = tk.Toplevel(root)
    set_window_icon(window)
    window.title("PDF 可视化拆分预览")
    window.minsize(760, 560)
    window.configure(bg="#eef2f7")
    try:
        window.state("zoomed")
    except Exception:
        window.geometry(
            f"{root.winfo_screenwidth()}x{root.winfo_screenheight()}+0+0"
        )

    header = tk.Frame(window, bg="#eef2f7")
    header.pack(fill="x", padx=14, pady=(12, 8))

    tk.Label(
        header,
        text="勾选页面作为拆分段的起止页：第1个勾选为起始页，第2个勾选为终止页，依次成对。",
        bg="#eef2f7",
        fg=TEXT,
        font=("Microsoft YaHei", 10),
        anchor="w",
    ).pack(fill="x")

    range_var = tk.StringVar(value="未选择拆分范围")
    tk.Label(
        header,
        textvariable=range_var,
        bg="#eef2f7",
        fg=PRIMARY,
        font=("Microsoft YaHei", 10, "bold"),
        anchor="w",
    ).pack(fill="x", pady=(5, 0))

    body = tk.Frame(window, bg="#eef2f7")
    body.pack(fill="both", expand=True, padx=0, pady=(0, 8))
    canvas = tk.Canvas(body, bg="#eef2f7", highlightthickness=0)
    scroll_y = ttk.Scrollbar(body, orient="vertical", command=canvas.yview)
    canvas.configure(yscrollcommand=scroll_y.set)
    scroll_y.pack(side="right", fill="y")
    canvas.pack(side="left", fill="both", expand=True)

    selected = set()
    thumb_cache = OrderedDict()
    render_queue = queue.Queue()
    priority_request_queue = queue.Queue()
    failed_pages = set()
    priority_pages = set()
    stop_render = threading.Event()
    layout = {"columns": 1, "grid_width": PREVIEW_TILE_X_STEP, "x0": 0, "height": 0}
    redraw_scheduled = {"value": False}

    def selected_pages():
        return sorted(selected)

    def refresh_ranges():
        pages = selected_pages()
        ranges = pair_checked_pages(pages)
        text = format_page_ranges(ranges) if ranges else "未选择拆分范围"
        if len(pages) % 2:
            text += "  （最后一个勾选页会作为单页拆分）"
        range_var.set(f"当前范围：{text}")

    def update_layout():
        width = max(canvas.winfo_width(), 760)
        usable_width = max(PREVIEW_TILE_X_STEP, width - 64)
        columns = max(1, usable_width // PREVIEW_TILE_X_STEP)
        rows = (total_pages + columns - 1) // columns
        grid_width = columns * PREVIEW_TILE_X_STEP
        layout.update(
            {
                "columns": columns,
                "grid_width": grid_width,
                "x0": max(0, (canvas.winfo_width() - grid_width) // 2),
                "height": rows * PREVIEW_TILE_Y_STEP,
            }
        )
        canvas.configure(scrollregion=(0, 0, max(width, grid_width), layout["height"]))

    def page_rect(index):
        row = index // layout["columns"]
        column = index % layout["columns"]
        x = layout["x0"] + column * PREVIEW_TILE_X_STEP + 8
        y = row * PREVIEW_TILE_Y_STEP + 8
        return x, y, x + PREVIEW_TILE_WIDTH, y + PREVIEW_TILE_HEIGHT

    def visible_indexes(buffer_rows=2):
        update_layout()
        top = canvas.canvasy(0)
        bottom = canvas.canvasy(canvas.winfo_height())
        first_row = max(0, int(top // PREVIEW_TILE_Y_STEP) - buffer_rows)
        last_row = min(
            (total_pages - 1) // layout["columns"],
            int(bottom // PREVIEW_TILE_Y_STEP) + buffer_rows,
        )
        start = first_row * layout["columns"]
        end = min(total_pages, (last_row + 1) * layout["columns"])
        return range(start, end)

    def queue_thumbnail(index):
        if index in thumb_cache or index in failed_pages:
            return

        if index in priority_pages:
            return

        priority_pages.add(index)
        priority_request_queue.put(index)

    def worker_loop():
        try:
            import fitz

            doc = fitz.open(path)
        except Exception:
            return

        try:
            while not stop_render.is_set():
                try:
                    index = priority_request_queue.get(timeout=0.2)
                except queue.Empty:
                    continue
                if index in thumb_cache or index in failed_pages:
                    priority_pages.discard(index)
                    continue
                try:
                    data = render_pdf_page_data(
                        doc,
                        index,
                        width=PREVIEW_THUMB_WIDTH,
                        max_height=PREVIEW_THUMB_MAX_HEIGHT,
                    )
                except Exception:
                    data = None
                if not stop_render.is_set():
                    render_queue.put((index, data))
        finally:
            doc.close()

    def draw_checkbox(x, y, checked):
        size = 14

        canvas.create_rectangle(
            x,
            y,
            x + size,
            y + size,
            fill=PRIMARY if checked else CARD,
            outline=PRIMARY if checked else "#98a2b3",
         )

    def draw_placeholder(x, y, page_num):
        canvas.create_rectangle(
            x,
            y,
            x + PREVIEW_THUMB_WIDTH,
            y + PREVIEW_THUMB_MAX_HEIGHT,
            fill="#f8fafc",
            outline="#d0d5dd",
        )
        canvas.create_text(
            x + PREVIEW_THUMB_WIDTH // 2,
            y + PREVIEW_THUMB_MAX_HEIGHT // 2,
            text=f"第 {page_num} 页",
            fill=MUTED,
            font=("Microsoft YaHei", 13, "bold"),
        )

    def redraw():
        canvas.delete("all")
        for index in visible_indexes():
            page_num = index + 1
            x1, y1, x2, y2 = page_rect(index)
            canvas.create_rectangle(x1, y1, x2, y2, fill=CARD, outline="#d0d5dd")

            img_x = x1 + 11
            img_y = y1 + 8
            image = thumb_cache.get(index)
            if image:
                thumb_cache.move_to_end(index)
                canvas.create_image(img_x, img_y, image=image, anchor="nw")
            else:
                draw_placeholder(img_x, img_y, page_num)
                queue_thumbnail(index)

            draw_checkbox(x1 + 6, y1 + 6, page_num in selected)
            canvas.create_text(
                x1 + PREVIEW_TILE_WIDTH // 2,
                y2 - 17,
                text=f"第 {page_num} 页",
                fill=TEXT,
                font=("Microsoft YaHei", 9),
            )

    def schedule_redraw(delay=PREVIEW_REDRAW_DELAY_MS):
        if redraw_scheduled["value"] or stop_render.is_set():
            return
        redraw_scheduled["value"] = True

        def run_redraw():
            redraw_scheduled["value"] = False
            if not stop_render.is_set() and window.winfo_exists():
                redraw()

        window.after(delay, run_redraw)

    def pump_render_queue():
        changed = False
        while True:
            try:
                index, data = render_queue.get_nowait()
            except queue.Empty:
                break
            priority_pages.discard(index)
            if data:
                try:
                    thumb_cache[index] = tk.PhotoImage(data=data, format="PPM")
                    thumb_cache.move_to_end(index)
                    changed = True
                except Exception:
                    failed_pages.add(index)
            else:
                failed_pages.add(index)
        if changed:
            schedule_redraw()
        if window.winfo_exists() and not stop_render.is_set():
            window.after(60, pump_render_queue)

    def on_canvas_configure(event=None):
        schedule_redraw()

    def on_mousewheel(event):
        canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")
        schedule_redraw()
        return "break"

    def on_scrollbar(*args):
        canvas.yview(*args)
        schedule_redraw()

    def on_click(event):
        x = canvas.canvasx(event.x)
        y = canvas.canvasy(event.y)
        column = int((x - layout["x0"]) // PREVIEW_TILE_X_STEP)
        row = int(y // PREVIEW_TILE_Y_STEP)
        if column < 0 or column >= layout["columns"] or row < 0:
            return

        index = row * layout["columns"] + column
        if index < 0 or index >= total_pages:
            return

        x1, y1, x2, y2 = page_rect(index)
        if not (x1 <= x <= x2 and y1 <= y <= y2):
            return

        page_num = index + 1
        if x1 + 6 <= x <= x1 + 24 and y1 + 6 <= y <= y1 + 24:
            if page_num in selected:
                selected.remove(page_num)
            else:
                selected.add(page_num)
            refresh_ranges()
            schedule_redraw(0)
            return

        if (
            x1 + 11 <= x <= x1 + 11 + PREVIEW_THUMB_WIDTH
            and y1 + 8 <= y <= y1 + 8 + PREVIEW_THUMB_MAX_HEIGHT
        ):
            show_page_zoom(path, index, page_num)

    def on_close():
        stop_render.set()
        window.destroy()

    canvas.bind("<Configure>", on_canvas_configure)
    canvas.bind("<Button-1>", on_click)
    scroll_y.config(command=on_scrollbar)
    window.bind("<MouseWheel>", on_mousewheel)
    window.protocol("WM_DELETE_WINDOW", on_close)
    window.preview_images = thumb_cache

    buttons = tk.Frame(window, bg="#eef2f7")
    buttons.pack(fill="x", padx=14, pady=(0, 12))

    def clear_selection():
        selected.clear()
        refresh_ranges()
        schedule_redraw(0)

    def use_selection():
        ranges = pair_checked_pages(selected_pages())
        if not ranges:
            messagebox.showwarning("未选择页面", "请至少勾选一个页面作为拆分范围。")
            return
        set_visual_split(path, ranges)
        on_close()

    tk.Button(
        buttons,
        text="清空选择",
        bg="#98a2b3",
        fg="white",
        relief="flat",
        command=clear_selection,
    ).pack(side="left", ipadx=16, ipady=5)
    tk.Button(
        buttons,
        text="取消",
        bg="#98a2b3",
        fg="white",
        relief="flat",
        command=on_close,
    ).pack(side="right", padx=(8, 0), ipadx=16, ipady=5)
    tk.Button(
        buttons,
        text="使用选择",
        bg=PRIMARY,
        fg="white",
        activebackground=PRIMARY_HOVER,
        activeforeground="white",
        relief="flat",
        command=use_selection,
    ).pack(side="right", ipadx=18, ipady=5)

    def start_preview_loading():
        window.update_idletasks()
        redraw()
        threading.Thread(target=worker_loop, daemon=True).start()
        pump_render_queue()

    refresh_ranges()
    window.after_idle(start_preview_loading)


def select_file():
    global multi_files
    files = filedialog.askopenfilenames(
        filetypes=[("PDF 文件", "*.pdf"), ("所有文件", "*.*")]
    )
    if files:
        clear_visual_split()
        multi_files = list(files)
        input_pdf.set(files[0])
        log(f"[INFO]已选择{len(files)}个文件")
        for file_path in files:
            log(f"[FILE]{file_path}")


def select_folder():
    folder = filedialog.askdirectory()
    if folder:
        output_dir.set(folder)
        log(f"[INFO]输出目录:{folder}")


def drop(event):
    global multi_files
    try:
        files = root.tk.splitlist(event.data)
    except Exception:
        files = [event.data.strip("{}").strip('"')]

    clear_visual_split()
    multi_files = list(files)

    if files:
        input_pdf.set(files[0])
        log(f"[INFO]拖入{len(files)}个文件")
        for file_path in files:
            log(f"[FILE]{file_path}")

        if (
            preview_on_drop.get()
            and len(files) == 1
            and files[0].lower().endswith(".pdf")
        ):
            show_pdf_preview(files[0])


# ====== 主逻辑 ======
def process_worker(path, outdir, rule, name_inputs, selected_files, save_csv, visual_ranges):
    start_time = time.time()
    try:
        log_block("开始处理")
        set_progress(
            style_name="blue.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="处理中...",
            stop=True,
            force=True,
        )

        if not path:
            log("[ERROR]未选择PDF文件", "error")
            set_progress(
                style_name="red.Horizontal.TProgressbar",
                mode="determinate",
                value=0,
                text="失败",
                stop=True,
                force=True,
            )
            return

        if len(selected_files) > 1:
            rename_multi_files(selected_files, name_inputs)
            return

        if visual_ranges:
            split_pdf_ranges(path, outdir, visual_ranges, name_inputs, save_csv, start_time)
            return

        split_pdf(path, outdir, rule, name_inputs, save_csv, start_time)
    except Exception:
        err = traceback.format_exc()
        log("[ERROR]处理失败\n" + err, "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
    finally:
        reset_processing()


def rename_multi_files(selected_files, name_inputs):
    log_block("多文件重命名")
    names, name_error = compose_names(name_inputs)

    if not validate_names(names, len(selected_files), name_error):
        return

    has_error = False
    total_files = len(selected_files)
    for index, (old_path, new_name) in enumerate(zip(selected_files, names), start=1):
        ext = os.path.splitext(old_path)[1]
        new_path = os.path.join(os.path.dirname(old_path), f"{new_name}{ext}")

        if os.path.exists(new_path):
            log(f"[WARN]已存在:{new_path}", "warn")
            has_error = True
        else:
            try:
                os.rename(old_path, new_path)
                log(f"[OK]{old_path}->{new_path}", "ok")
            except Exception as exc:
                log(f"[ERROR]重命名失败:{old_path} {exc}", "error")
                has_error = True

        percent = (index / total_files) * 100
        set_progress(value=percent, text=f"{percent:.1f}%")

    set_progress(
        style_name=(
            "red.Horizontal.TProgressbar"
            if has_error
            else "green.Horizontal.TProgressbar"
        ),
        mode="determinate",
        value=100,
        text="失败" if has_error else "完成",
        stop=True,
        force=True,
    )
    log_block("完成")


def split_pdf(path, outdir, rule, name_inputs, save_csv, start_time):
    log(f"[INFO]输入文件:{path}")

    if not outdir:
        outdir = os.getcwd()
        log(f"[INFO]输出目录未指定，默认使用当前目录:{outdir}")
    else:
        try:
            if not os.path.exists(outdir):
                os.makedirs(outdir)
                log(f"[INFO]已创建输出目录:{outdir}")
            elif not os.path.isdir(outdir):
                log(f"[ERROR]指定路径不是有效目录:{outdir}", "error")
                set_progress(
                    style_name="red.Horizontal.TProgressbar",
                    mode="determinate",
                    value=0,
                    text="失败",
                    stop=True,
                    force=True,
                )
                return
        except Exception as exc:
            log(f"[ERROR]无法创建或访问输出目录:{exc}", "error")
            set_progress(
                style_name="red.Horizontal.TProgressbar",
                mode="determinate",
                value=0,
                text="失败",
                stop=True,
                force=True,
            )
            return

    log(f"[INFO]输出目录:{outdir}")

    try:
        reader = PdfReader(path)
        total = len(reader.pages)
        log(f"[INFO]总页数:{total}")
    except Exception as exc:
        log(f"[ERROR]读取失败:{exc}", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return

    try:
        splits = build_splits(rule, total)
        log(f"[INFO]拆分规则:{splits}")
    except Exception as exc:
        log(f"[ERROR]拆分规则格式错误:{exc}", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return

    if not prepare_output_dir(outdir):
        return

    set_progress(
        style_name="blue.Horizontal.TProgressbar",
        mode="determinate",
        value=0,
        stop=True,
        force=True,
    )

    start_page = 0
    output_files = []

    for index, num in enumerate(splits):
        file_name = f"{index + 1:02d}_output.pdf"

        if start_page >= total:
            log(f"[ERROR]第{index + 1}段期望:{num}页，但 PDF 已无剩余页", "error")
            output_files.append(
                {
                    "path": "",
                    "name": file_name,
                    "expected": num,
                    "actual": 0,
                    "generated": False,
                }
            )
            continue

        end_page = min(start_page + num, total)
        actual_pages = end_page - start_page
        log(f"[STEP]第{index + 1}段:期望{num}页|实际{actual_pages}页(起始{start_page + 1})")

        writer = PdfWriter()
        for page_index in range(start_page, end_page):
            writer.add_page(reader.pages[page_index])

        full_path, file_name = unique_output_path(outdir, file_name)

        try:
            with open(full_path, "wb") as file:
                writer.write(file)
            log(f"[OK]生成:{full_path}", "ok")
        except Exception as exc:
            log(f"[ERROR]写入失败:{file_name} {exc}", "error")
            set_progress(
                style_name="red.Horizontal.TProgressbar",
                mode="determinate",
                value=0,
                text="失败",
                force=True,
            )
            return

        output_files.append(
            {
                "path": full_path,
                "name": file_name,
                "expected": num,
                "actual": actual_pages,
                "generated": True,
            }
        )
        start_page = end_page

        percent = min((start_page / total) * 100, 100)
        set_progress(value=percent, text=f"{percent:.1f}%")

    set_progress(value=100, text="100%", force=True)

    generated_files = [item for item in output_files if item["generated"]]
    if not generated_files:
        log("[ERROR]未生成文件", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            force=True,
        )
        return

    check_results = check_outputs(output_files)
    if save_csv:
        write_csv(outdir, check_results)
    else:
        log("[INFO]未输出CSV")
    rename_ok = rename_outputs(outdir, generated_files, name_inputs)

    duration = time.time() - start_time
    errors = sum(1 for item in check_results if item["结果"] != "正确")
    if errors or not rename_ok:
        progress_text = "页数不一致" if errors else "失败"
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=100,
            text=progress_text,
            force=True,
        )
        if errors:
            ui(lambda: messagebox.showwarning("页数不一致", f"发现 {errors} 个文件页数与手动输入不一致，请查看运行日志。"))
    else:
        set_progress(
            style_name="green.Horizontal.TProgressbar",
            mode="determinate",
            value=100,
            text="完成",
            force=True,
        )

    log_block("完成")
    log(f"[INFO]输出:{len(generated_files)}")
    log(f"[INFO]错误:{errors}")
    log(f"[INFO]耗时:{duration:.2f}s")


def split_pdf_ranges(path, outdir, ranges, name_inputs, save_csv, start_time):
    log(f"[INFO]输入文件:{path}")
    log(f"[INFO]预览拆分范围:{format_page_ranges(ranges)}")

    if not outdir:
        outdir = os.getcwd()
        log(f"[INFO]输出目录未指定，默认使用当前目录:{outdir}")
    else:
        try:
            if not os.path.exists(outdir):
                os.makedirs(outdir)
                log(f"[INFO]已创建输出目录:{outdir}")
            elif not os.path.isdir(outdir):
                log(f"[ERROR]指定路径不是有效目录:{outdir}", "error")
                set_progress(
                    style_name="red.Horizontal.TProgressbar",
                    mode="determinate",
                    value=0,
                    text="失败",
                    stop=True,
                    force=True,
                )
                return
        except Exception as exc:
            log(f"[ERROR]无法创建或访问输出目录:{exc}", "error")
            set_progress(
                style_name="red.Horizontal.TProgressbar",
                mode="determinate",
                value=0,
                text="失败",
                stop=True,
                force=True,
            )
            return

    log(f"[INFO]输出目录:{outdir}")

    try:
        reader = PdfReader(path)
        total = len(reader.pages)
        log(f"[INFO]总页数:{total}")
    except Exception as exc:
        log(f"[ERROR]读取失败:{exc}", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return

    normalized_ranges = []
    for start, end in ranges:
        if start < 1 or end < 1 or start > total:
            log(f"[ERROR]拆分范围超出页数:{start}-{end}", "error")
            set_progress(
                style_name="red.Horizontal.TProgressbar",
                mode="determinate",
                value=0,
                text="失败",
                stop=True,
                force=True,
            )
            return
        end = min(end, total)
        if end < start:
            start, end = end, start
        normalized_ranges.append((start, end))

    if not normalized_ranges:
        log("[ERROR]未选择拆分范围", "error")
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=0,
            text="失败",
            stop=True,
            force=True,
        )
        return

    if not prepare_output_dir(outdir):
        return

    set_progress(
        style_name="blue.Horizontal.TProgressbar",
        mode="determinate",
        value=0,
        stop=True,
        force=True,
    )

    output_files = []
    total_pages_to_write = sum(end - start + 1 for start, end in normalized_ranges)
    written_pages = 0

    for index, (start, end) in enumerate(normalized_ranges, start=1):
        expected_pages = end - start + 1
        file_name = f"{index:02d}_pages_{start}-{end}.pdf"
        log(f"[STEP]第{index}段:起始页{start}|终止页{end}|共{expected_pages}页")

        writer = PdfWriter()
        for page_num in range(start, end + 1):
            writer.add_page(reader.pages[page_num - 1])

        full_path, file_name = unique_output_path(outdir, file_name)

        try:
            with open(full_path, "wb") as file:
                writer.write(file)
            log(f"[OK]生成:{full_path}", "ok")
        except Exception as exc:
            log(f"[ERROR]写入失败:{file_name} {exc}", "error")
            set_progress(
                style_name="red.Horizontal.TProgressbar",
                mode="determinate",
                value=0,
                text="失败",
                force=True,
            )
            return

        output_files.append(
            {
                "path": full_path,
                "name": file_name,
                "expected": expected_pages,
                "actual": expected_pages,
                "generated": True,
            }
        )

        written_pages += expected_pages
        percent = min((written_pages / total_pages_to_write) * 100, 100)
        set_progress(value=percent, text=f"{percent:.1f}%")

    set_progress(value=100, text="100%", force=True)

    check_results = check_outputs(output_files)
    if save_csv:
        write_csv(outdir, check_results)
    else:
        log("[INFO]未输出CSV")
    rename_ok = rename_outputs(outdir, output_files, name_inputs)

    duration = time.time() - start_time
    errors = sum(1 for item in check_results if item["结果"] != "正确")
    if errors or not rename_ok:
        progress_text = "页数不一致" if errors else "失败"
        set_progress(
            style_name="red.Horizontal.TProgressbar",
            mode="determinate",
            value=100,
            text=progress_text,
            force=True,
        )
        if errors:
            ui(lambda: messagebox.showwarning("页数不一致", f"发现 {errors} 个文件页数与选择范围不一致，请查看运行日志。"))
    else:
        set_progress(
            style_name="green.Horizontal.TProgressbar",
            mode="determinate",
            value=100,
            text="完成",
            force=True,
        )

    log_block("完成")
    log(f"[INFO]输出:{len(output_files)}")
    log(f"[INFO]错误:{errors}")
    log(f"[INFO]耗时:{duration:.2f}s")


def check_outputs(output_files):
    log_block("校验")
    result = []
    errors = 0

    for item in output_files:
        file_path = item["path"]
        file_name = item["name"]
        expected_pages = item["expected"]

        if item["generated"]:
            try:
                reader = PdfReader(file_path)
                actual_pages = len(reader.pages)
            except Exception:
                actual_pages = "失败"
        else:
            actual_pages = item["actual"]

        ok = actual_pages == expected_pages
        log(f"[CHECK]{file_name}|期望:{expected_pages}|实际:{actual_pages}")
        if not ok:
            errors += 1
            log(f"[ERROR]页数不一致:{file_name}", "error")

        result.append(
            {
                "文件名": file_name,
                "期望页数": expected_pages,
                "实际页数": actual_pages,
                "结果": "正确" if ok else "错误",
            }
        )

    if errors == 0:
        log(f"[OK]全部正确:{len(result)}个", "ok")
    else:
        log(f"[WARN]存在问题:{errors}个", "warn")

    return result


def write_csv(outdir, result):
    try:
        if result:
            csv_path = os.path.join(outdir, "拆分结果.csv")
            with open(csv_path, "w", newline="", encoding="utf-8-sig") as file:
                writer = csv.DictWriter(file, fieldnames=result[0].keys())
                writer.writeheader()
                writer.writerows(result)
            log(f"[INFO]CSV路径:{csv_path}")
    except Exception as exc:
        log(f"[ERROR]CSV写入失败:{exc}", "error")


def rename_outputs(outdir, output_files, name_inputs):
    names, name_error = compose_names(name_inputs)
    if not names:
        if name_error:
            validate_names(names, len(output_files), name_error)
            return False
        log("[INFO]未执行重命名")
        return True

    log_block("重命名")

    if not validate_names(names, len(output_files), name_error):
        return False

    has_error = False
    for item, new_name in zip(output_files, names):
        old_path = item["path"]
        new_path = os.path.join(outdir, f"{new_name}.pdf")

        if os.path.exists(new_path):
            log(f"[WARN]已存在:{new_path}", "warn")
            has_error = True
            continue

        try:
            os.rename(old_path, new_path)
            log(f"[OK]{old_path}->{new_path}", "ok")
        except Exception as exc:
            log(f"[ERROR]重命名失败:{old_path} {exc}", "error")
            has_error = True

    return not has_error


def start_process():
    global is_processing, log_flush_scheduled

    if is_processing:
        log("[WARN]正在处理中，请稍候...", "warn")
        return

    is_processing = True
    btn_run.config(state=tk.DISABLED)
    with log_lock:
        pending_logs.clear()
        log_flush_scheduled = False
    text_log.delete("1.0", "end")
    progress.stop()
    progress.config(style="blue.Horizontal.TProgressbar", mode="determinate")
    progress["value"] = 0
    progress_label.config(text="处理中...")

    path = input_pdf.get().strip()
    outdir = output_dir.get().strip()
    rule = text_rules.get("1.0", "end").strip()
    name_inputs = (
        text_names_left.get("1.0", "end").strip(),
        text_names_right.get("1.0", "end").strip(),
    )
    save_csv = output_csv.get()
    selected_files = list(multi_files)
    if selected_files and path != selected_files[0]:
        selected_files = [path]
    active_visual_ranges = (
        visual_split_ranges[:]
        if visual_split_path and os.path.abspath(path) == os.path.abspath(visual_split_path)
        else []
    )

    threading.Thread(
        target=process_worker,
        args=(path, outdir, rule, name_inputs, selected_files, save_csv, active_visual_ranges),
        daemon=True,
    ).start()


# ====== UI ======
c_tip = card("使用说明")
c_tip.config(height=TOP_HEADER_HEIGHT)
c_tip.pack_propagate(False)
usage_hint = tk.Label(
    c_tip,
    text="点击查看使用说明",
    bg=CARD,
    fg=MUTED,
    justify="left",
    font=("微软雅黑", 9),
    cursor="hand2",
)

usage_hint.pack(anchor="w", padx=14, pady=(0, 10))

usage_file_path = resource_path("usage_guide.txt")


def open_usage_file(event=None):
    if not os.path.exists(usage_file_path):
        messagebox.showerror("打开失败", f"未找到使用说明文件：\n{usage_file_path}")
        return
    try:
        os.startfile(usage_file_path)
    except Exception as exc:
        messagebox.showerror("打开失败", f"无法打开使用说明文件：\n{exc}")


usage_hint.bind("<Button-1>", open_usage_file)

c1 = card("PDF文件")
e = styled_entry(c1, input_pdf)
if DND_AVAILABLE:
    e.drop_target_register(DND_FILES)
    e.dnd_bind("<<Drop>>", drop)

btn_file = action_button(c1, "选择文件", select_file)

c_out = card("输出路径")
styled_entry(c_out, output_dir)
btn_folder = action_button(c_out, "选择文件夹", select_folder)
output_options = tk.Frame(c_out, bg=CARD)
output_options.pack(fill="x", padx=14, pady=(0, 12))
tk.Checkbutton(
    output_options,
    text="输出 CSV 校验表",
    variable=output_csv,
    command=save_ui_settings,
    bg=CARD,
    fg=TEXT,
    activebackground=CARD,
    activeforeground=TEXT,
    selectcolor=CARD,
    font=("微软雅黑", 10),
    anchor="w",
).pack(side="left")
tk.Checkbutton(
    output_options,
    text="拖入单文件时预览拆分",
    variable=preview_on_drop,
    command=save_ui_settings,
    bg=CARD,
    fg=TEXT,
    activebackground=CARD,
    activeforeground=TEXT,
    selectcolor=CARD,
    font=("微软雅黑", 10),
    anchor="w",
).pack(side="left", padx=(18, 0))
tk.Checkbutton(
    output_options,
    text="隐藏日志窗口",
    variable=hide_log,
    command=update_log_visibility,
    bg=CARD,
    fg=TEXT,
    activebackground=CARD,
    activeforeground=TEXT,
    selectcolor=CARD,
    font=("微软雅黑", 10),
    anchor="w",
).pack(side="left", padx=(18, 0))

c2 = card("拆分规则")
text_rules = styled_text(c2, 5)

c3 = card("文件命名")
text_names_left, text_names_right = styled_name_texts(c3, 5)

bottom_bar = tk.Frame(left, bg="#eef2f7")
bottom_bar.pack(side="bottom", fill="x", padx=8, pady=(GAP, 0))

btn_run = tk.Button(
    bottom_bar,
    text="开始处理",
    height=2,
    bg=PRIMARY,
    fg="white",
    activebackground=PRIMARY_HOVER,
    activeforeground="white",
    relief="flat",
    cursor="hand2",
    font=("微软雅黑", 12, "bold"),
    command=start_process,
)
btn_run.pack(fill="x", pady=(0, 8))
hover(btn_run)

progress = ttk.Progressbar(bottom_bar, style="green.Horizontal.TProgressbar")
progress.pack(fill="x")
progress_label = tk.Label(
    bottom_bar,
    text="0%",
    bg="#eef2f7",
    fg=MUTED,
    font=("微软雅黑", 9),
    anchor="center",
)
progress_label.pack(fill="x", pady=(2, 0))

frame_log = tk.Frame(right, bg=LOG_BG)
frame_log.pack(side="top", fill="both", expand=True, padx=(0, 0), pady=(0, 0))
frame_log.rowconfigure(2, weight=1)
frame_log.columnconfigure(0, weight=1)

log_title = tk.Label(
    frame_log,
    text="运行日志",
    bg=LOG_BG,
    fg="white",
    font=("微软雅黑", 11, "bold"),
    anchor="w",
)
log_title.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 6))

log_separator = tk.Frame(frame_log, bg="#5a5a5a", height=1)
log_separator.grid(row=1, column=0, columnspan=2, sticky="ew")

scroll_y = ttk.Scrollbar(frame_log)
scroll_y.grid(row=2, column=1, rowspan=2, sticky="ns")

scroll_x = ttk.Scrollbar(frame_log, orient="horizontal")
scroll_x.grid(row=3, column=0, sticky="ew")

text_log = tk.Text(
    frame_log,
    bg=LOG_BG,
    fg="#eee",
    insertbackground="white",
    font=("Consolas", 10),
    yscrollcommand=scroll_y.set,
    xscrollcommand=scroll_x.set,
    wrap="none",
    borderwidth=0,
    highlightthickness=0,
)
text_log.grid(row=2, column=0, sticky="nsew", padx=(8, 0))

scroll_y.config(command=text_log.yview)
scroll_x.config(command=text_log.xview)
init_log_tags()
update_log_visibility(save=False)
log(f"[INFO]程序已启动 {VERSION}")


def global_exception_hook(exc_type, exc_value, exc_traceback):
    err = "".join(traceback.format_exception(exc_type, exc_value, exc_traceback))
    try:
        log("[ERROR]崩溃\n" + err, "error")
    except Exception:
        print(err)


sys.excepthook = global_exception_hook
root.report_callback_exception = global_exception_hook

if not DND_AVAILABLE:
    log("[WARN]未安装tkinterdnd2", "warn")

root.mainloop()
