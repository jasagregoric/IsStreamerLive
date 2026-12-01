"""IsStreamerLive - get notified when your favourite Twitch streamers go live."""
import configparser
import datetime
import os
import queue
import threading
import traceback
import webbrowser
import tkinter as tk
from tkinter import ttk, messagebox

import requests
from dotenv import load_dotenv
from PIL import Image, ImageDraw, ImageFont, ImageTk

from addUser import adduser
from getData import get_data
from logos import ensure_logo, logo_path

load_dotenv()

CONFIG_FILE = 'streamers.ini'
POLL_SECONDS = 10

# ---- Look & feel -----------------------------------------------------------
FONT = 'Segoe UI'
BG = '#0f0f12'
SURFACE = '#18181d'
SURFACE_2 = '#232329'
BORDER = '#2e2e36'
SELECTED = '#2b2540'
TEXT = '#ececf1'
SUBTLE = '#a1a1ad'
FAINT = '#6b6b76'
ACCENT = '#8b5cf6'
ACCENT_HOVER = '#7c3aed'
ACCENT_DIM = '#4c2f8a'
ACCENT_SOFT = '#c4b5fd'
LIVE = '#f43f5e'
DANGER = '#f87171'

POPUP_W, POPUP_H = 380, 96


# ---- Helpers ---------------------------------------------------------------
def twitch_url(name):
    return f'https://www.twitch.tv/{name.lower()}'


def shorten(text, length):
    text = (text or '').strip()
    return text if len(text) <= length else text[:length - 1].rstrip() + '…'


def format_uptime(started_at):
    if not started_at:
        return ''
    start = datetime.datetime.strptime(started_at, '%Y-%m-%dT%H:%M:%SZ').replace(tzinfo=datetime.timezone.utc)
    minutes = max(int((datetime.datetime.now(datetime.timezone.utc) - start).total_seconds() // 60), 0)
    hours, minutes = divmod(minutes, 60)
    return f'{hours}h {minutes:02d}m' if hours else f'{minutes}m'


def fetch_streams(names):
    """Return {login: stream} for every streamer in `names` that is live right now."""
    api_key, client_id = os.getenv('api_key'), os.getenv('client_id')
    if not api_key or not client_id:
        raise RuntimeError('api_key / client_id missing in .env')
    headers = {'Authorization': 'Bearer ' + api_key, 'Client-Id': client_id}
    streams = {}
    for i in range(0, len(names), 100):  # Twitch allows up to 100 logins per request
        response = requests.get('https://api.twitch.tv/helix/streams',
                                params=[('user_login', n.lower()) for n in names[i:i + 100]],
                                headers=headers, timeout=10)
        if response.status_code == 401:
            raise RuntimeError('Twitch token is invalid or expired - update api_key in .env')
        response.raise_for_status()
        for stream in response.json().get('data', []):
            streams[stream['user_login'].lower()] = stream
    return streams


def round_image(img, size):
    big = size * 4  # draw large, then downscale for smooth edges
    img = img.convert('RGBA').resize((big, big), Image.LANCZOS)
    mask = Image.new('L', (big, big), 0)
    ImageDraw.Draw(mask).ellipse((0, 0, big - 1, big - 1), fill=255)
    img.putalpha(mask)
    return img.resize((size, size), Image.LANCZOS)


def placeholder_image(name, size):
    big = size * 4
    img = Image.new('RGBA', (big, big), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.ellipse((0, 0, big - 1, big - 1), fill=SURFACE_2)
    try:
        font = ImageFont.truetype('segoeuib.ttf', big // 2)
        draw.text((big / 2, big / 2), (name[:1] or '?').upper(), fill=ACCENT_SOFT, font=font, anchor='mm')
    except Exception:
        pass
    return img.resize((size, size), Image.LANCZOS)


def dark_title_bar(window):
    """Ask Windows 10/11 to draw a dark title bar (silently ignored elsewhere)."""
    try:
        import ctypes
        window.update_idletasks()
        hwnd = ctypes.windll.user32.GetParent(window.winfo_id())
        value = ctypes.c_int(1)
        ctypes.windll.dwmapi.DwmSetWindowAttribute(hwnd, 20, ctypes.byref(value), ctypes.sizeof(value))
    except Exception:
        pass


def make_button(parent, text, command, kind='secondary'):
    bg, hover, fg = {
        'primary': (ACCENT, ACCENT_HOVER, '#ffffff'),
        'secondary': (SURFACE_2, BORDER, TEXT),
        'danger': (SURFACE_2, '#3b1f24', DANGER),
    }[kind]
    button = tk.Button(parent, text=text, command=command, bg=bg, fg=fg,
                       activebackground=hover, activeforeground=fg, disabledforeground='#55555e',
                       relief='flat', bd=0, highlightthickness=0, padx=16, pady=7, cursor='hand2',
                       font=(FONT, 10, 'bold' if kind == 'primary' else 'normal'))
    button.bind('<Enter>', lambda e: button.config(bg=hover) if str(button['state']) != 'disabled' else None)
    button.bind('<Leave>', lambda e: button.config(bg=bg))
    return button


class PlaceholderEntry(tk.Entry):
    def __init__(self, master, placeholder, **kwargs):
        super().__init__(master, **kwargs)
        self.placeholder = placeholder
        self.showing_placeholder = False
        self.bind('<FocusIn>', self._hide_placeholder)
        self.bind('<FocusOut>', self._show_placeholder)
        self._show_placeholder()

    def _show_placeholder(self, _event=None):
        if not self.get():
            self.showing_placeholder = True
            self.insert(0, self.placeholder)
            self.config(fg=FAINT)

    def _hide_placeholder(self, _event=None):
        if self.showing_placeholder:
            self.delete(0, tk.END)
            self.config(fg=TEXT)
            self.showing_placeholder = False

    def value(self):
        return '' if self.showing_placeholder else self.get().strip()

    def clear(self):
        self.delete(0, tk.END)
        self.showing_placeholder = False
        if self.focus_get() is not self:
            self._show_placeholder()


# ---- Application -----------------------------------------------------------
class App:
    def __init__(self, root):
        self.root = root
        self.ui_queue = queue.Queue()   # callables to run on the Tk thread
        self.wake = threading.Event()   # set to trigger an immediate status check
        self.avatars = {}
        self.popups = {}
        self.notified = set()
        self.streams = {}
        self.last_checked = None
        self.error = None
        self._flash_job = None

        self.load_config()
        self.setup_style()
        self.build_ui()
        self.refresh_table()
        self.pump()

        threading.Thread(target=self.poll_loop, daemon=True).start()
        self.run_bg(self.download_missing_logos, self.on_logos_downloaded)

    # -- config --------------------------------------------------------------
    def load_config(self):
        self.config = configparser.ConfigParser()
        self.config.read(CONFIG_FILE)
        names = self.config['DEFAULT'].get('names', '')
        self.names = [n.strip() for n in names.split(',') if n.strip()]
        muted = self.config['DEFAULT'].get('muted', '')
        self.muted = {m.strip() for m in muted.split(',') if m.strip() in self.names}

    def save_config(self):
        self.config['DEFAULT']['names'] = ','.join(self.names)
        self.config['DEFAULT']['muted'] = ','.join(n for n in self.names if n in self.muted)
        with open(CONFIG_FILE, 'w') as configfile:
            self.config.write(configfile)

    # -- threading -----------------------------------------------------------
    def run_bg(self, fn, done=None):
        """Run fn() in a worker thread, then done(result) on the Tk thread."""
        def worker():
            try:
                result = fn()
            except Exception as e:
                result = e
            if done:
                self.ui_queue.put(lambda: done(result))
        threading.Thread(target=worker, daemon=True).start()

    def pump(self):
        while True:
            try:
                job = self.ui_queue.get_nowait()
            except queue.Empty:
                break
            try:
                job()
            except Exception:
                traceback.print_exc()
        self.root.after(100, self.pump)

    def poll_loop(self):
        while True:
            try:
                streams = fetch_streams(list(self.names))
                self.ui_queue.put(lambda s=streams: self.on_streams(s))
            except Exception as e:
                self.ui_queue.put(lambda e=e: self.on_poll_error(e))
            self.wake.wait(POLL_SECONDS)
            self.wake.clear()

    def on_streams(self, streams):
        self.streams = streams
        self.last_checked = datetime.datetime.now()
        self.error = None
        for name in self.names:
            stream = streams.get(name.lower())
            if stream and name not in self.notified:
                self.notified.add(name)
                if name not in self.muted:
                    self.show_popup(name, stream)
            elif not stream and name in self.notified:
                self.notified.discard(name)
                self.close_popup(name)
        self.refresh_table()
        self.update_status()

    def on_poll_error(self, error):
        self.error = str(error)
        self.update_status()

    def download_missing_logos(self):
        missing = [n for n in list(self.names) if not os.path.exists(logo_path(n))]
        return [n for n in missing if ensure_logo(n)]

    def on_logos_downloaded(self, downloaded):
        if isinstance(downloaded, list) and downloaded:
            for name in downloaded:
                self.drop_avatar(name)
            self.refresh_table()

    # -- avatars -------------------------------------------------------------
    def avatar(self, name, size, live=False):
        key = (name.lower(), size, live)
        if key not in self.avatars:
            inner = size - 6 if live else size
            path = logo_path(name)
            try:
                img = round_image(Image.open(path), inner) if os.path.exists(path) else placeholder_image(name, inner)
            except Exception:
                img = placeholder_image(name, inner)
            if live:  # red ring around the picture
                ring = round_image(Image.new('RGBA', (size, size), LIVE), size)
                ring.alpha_composite(round_image(Image.new('RGBA', (size, size), SURFACE), size - 2), (1, 1))
                ring.alpha_composite(img, (3, 3))
                img = ring
            self.avatars[key] = ImageTk.PhotoImage(img)
        return self.avatars[key]

    def drop_avatar(self, name):
        for key in [k for k in self.avatars if k[0] == name.lower()]:
            del self.avatars[key]

    # -- UI ------------------------------------------------------------------
    def setup_style(self):
        style = ttk.Style(self.root)
        style.theme_use('clam')
        flat = dict(bordercolor=SURFACE, lightcolor=SURFACE, darkcolor=SURFACE)
        style.configure('Treeview', background=SURFACE, fieldbackground=SURFACE, foreground=TEXT,
                        borderwidth=0, rowheight=46, font=(FONT, 11), **flat)
        style.map('Treeview', background=[('selected', SELECTED)], foreground=[('selected', TEXT)])
        style.configure('Treeview.Heading', background=SURFACE, foreground=FAINT, relief='flat',
                        font=(FONT, 9, 'bold'), padding=(10, 8), **flat)
        style.map('Treeview.Heading', background=[('active', SURFACE)], foreground=[('active', SUBTLE)])
        style.layout('Treeview', [('Treeview.treearea', {'sticky': 'nswe'})])
        # No tree indicator / dotted focus ring on rows
        style.layout('Treeview.Item', [('Treeitem.padding', {'sticky': 'nswe', 'children': [
            ('Treeitem.image', {'side': 'left', 'sticky': ''}),
            ('Treeitem.text', {'side': 'left', 'sticky': ''}),
        ]})])
        style.configure('Dark.Vertical.TScrollbar', background=SURFACE_2, troughcolor=SURFACE,
                        bordercolor=SURFACE, lightcolor=SURFACE_2, darkcolor=SURFACE_2, gripcount=0)
        style.map('Dark.Vertical.TScrollbar', background=[('active', BORDER)])
        style.layout('Dark.Vertical.TScrollbar', [('Vertical.Scrollbar.trough', {'sticky': 'ns', 'children': [
            ('Vertical.Scrollbar.thumb', {'expand': '1', 'sticky': 'nswe'})]})])

    def build_ui(self):
        root = self.root
        root.title('IsStreamerLive')
        root.geometry('880x560')
        root.minsize(700, 420)
        root.configure(bg=BG)
        icon = Image.new('RGBA', (64, 64), (0, 0, 0, 0))
        draw = ImageDraw.Draw(icon)
        draw.ellipse((4, 4, 60, 60), fill=ACCENT)
        draw.ellipse((22, 22, 42, 42), fill='#ffffff')
        self._icon = ImageTk.PhotoImage(icon)
        root.iconphoto(True, self._icon)
        dark_title_bar(root)

        # Header: title + add streamer
        header = tk.Frame(root, bg=BG)
        header.pack(fill='x', padx=24, pady=(20, 14))
        titles = tk.Frame(header, bg=BG)
        titles.pack(side='left')
        tk.Label(titles, text='IsStreamerLive', font=(FONT, 20, 'bold'), fg=TEXT, bg=BG).pack(anchor='w')
        self.summary = tk.Label(titles, font=(FONT, 10), fg=SUBTLE, bg=BG)
        self.summary.pack(anchor='w')

        add = tk.Frame(header, bg=BG)
        add.pack(side='right')
        box = tk.Frame(add, bg=SURFACE_2, highlightthickness=1, highlightbackground=BORDER)
        box.pack(side='left', padx=(0, 8))
        self.entry = PlaceholderEntry(box, 'Twitch username', bg=SURFACE_2, fg=TEXT, insertbackground=TEXT,
                                      relief='flat', bd=0, font=(FONT, 11), width=24)
        self.entry.pack(padx=10, pady=7)
        self.entry.bind('<FocusIn>', lambda e: box.config(highlightbackground=ACCENT), add='+')
        self.entry.bind('<FocusOut>', lambda e: box.config(highlightbackground=BORDER), add='+')
        self.entry.bind('<Return>', lambda e: self.add_streamer())
        self.add_button = make_button(add, 'Add streamer', self.add_streamer, 'primary')
        self.add_button.pack(side='left')

        # Footer: actions + status (packed before the list so it never gets squeezed out)
        footer = tk.Frame(root, bg=BG)
        footer.pack(side='bottom', fill='x', padx=24, pady=14)
        self.btn_watch = make_button(footer, 'Watch', self.watch_selected)
        self.btn_info = make_button(footer, 'Info', self.info_selected)
        self.btn_mute = make_button(footer, 'Mute', self.toggle_mute_selected)
        self.btn_delete = make_button(footer, 'Remove', self.delete_selected, 'danger')
        for button in (self.btn_watch, self.btn_info, self.btn_mute, self.btn_delete):
            button.pack(side='left', padx=(0, 8))
        self.status = tk.Label(footer, text='Checking…', fg=FAINT, bg=BG, font=(FONT, 9))
        self.status.pack(side='right')

        # Streamer list
        card = tk.Frame(root, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER)
        card.pack(fill='both', expand=True, padx=24)
        self.tree = ttk.Treeview(card, columns=('status', 'game', 'viewers', 'uptime'),
                                 show='tree headings', selectmode='browse')
        self.tree.heading('#0', text='STREAMER', anchor='w')
        self.tree.heading('status', text='STATUS', anchor='w')
        self.tree.heading('game', text='GAME', anchor='w')
        self.tree.heading('viewers', text='VIEWERS', anchor='e')
        self.tree.heading('uptime', text='UPTIME', anchor='e')
        self.tree.column('#0', width=230, minwidth=180, anchor='w')
        self.tree.column('status', width=130, minwidth=100, anchor='w', stretch=False)
        self.tree.column('game', width=220, minwidth=120, anchor='w')
        self.tree.column('viewers', width=90, minwidth=70, anchor='e', stretch=False)
        self.tree.column('uptime', width=100, minwidth=70, anchor='e', stretch=False)
        self.tree.tag_configure('live', foreground=TEXT)
        self.tree.tag_configure('offline', foreground=SUBTLE)
        self.tree.tag_configure('muted', foreground=FAINT)

        scrollbar = ttk.Scrollbar(card, orient='vertical', command=self.tree.yview,
                                  style='Dark.Vertical.TScrollbar')

        def autohide_scroll(first, last):
            scrollbar.set(first, last)
            if float(first) <= 0.0 and float(last) >= 1.0:
                scrollbar.place_forget()
            else:
                scrollbar.place(relx=1.0, x=-2, y=2, relheight=1.0, height=-4, anchor='ne')

        self.tree.configure(yscrollcommand=autohide_scroll)
        self.tree.pack(side='left', fill='both', expand=True, padx=(8, 12), pady=6)

        self.empty_label = tk.Label(card, text='No streamers yet\nAdd a Twitch username above to start tracking.',
                                    fg=SUBTLE, bg=SURFACE, font=(FONT, 11), justify='center')

        self.menu = tk.Menu(root, tearoff=0, bg=SURFACE_2, fg=TEXT, activebackground=ACCENT,
                            activeforeground='#ffffff', bd=0, font=(FONT, 10))

        self.tree.bind('<<TreeviewSelect>>', lambda e: self.update_buttons())
        self.tree.bind('<Double-1>', lambda e: self.info_selected() if self.tree.identify_row(e.y) else None)
        self.tree.bind('<Return>', lambda e: self.info_selected())
        self.tree.bind('<Delete>', lambda e: self.delete_selected())
        self.tree.bind('<Button-3>', self.on_right_click)

    def selected(self):
        selection = self.tree.selection()
        return selection[0] if selection else None

    def refresh_table(self):
        def sort_key(name):
            stream = self.streams.get(name.lower())
            return (0, -stream['viewer_count'], '') if stream else (1, 0, name.lower())

        ordered = sorted(self.names, key=sort_key)
        existing = set(self.tree.get_children())
        for index, name in enumerate(ordered):
            stream = self.streams.get(name.lower())
            muted = name in self.muted
            status = ('●  LIVE' if stream else 'Offline') + ('  · muted' if muted else '')
            values = (
                status,
                shorten(stream.get('game_name'), 34) if stream else '',
                f"{stream['viewer_count']:,}" if stream else '',
                format_uptime(stream.get('started_at')) if stream else '',
            )
            tag = 'muted' if muted else ('live' if stream else 'offline')
            options = dict(text='   ' + name, image=self.avatar(name, 34, live=bool(stream)),
                           values=values, tags=(tag,))
            if name in existing:
                self.tree.item(name, **options)
                self.tree.move(name, '', index)
            else:
                self.tree.insert('', index, iid=name, **options)
        for iid in existing - set(ordered):
            self.tree.delete(iid)

        if self.names:
            self.empty_label.place_forget()
        else:
            self.empty_label.place(relx=0.5, rely=0.5, anchor='center')

        live = sum(1 for n in self.names if n.lower() in self.streams)
        count = len(self.names)
        self.summary.config(text=f"{count} streamer{'s' if count != 1 else ''} · {live} live now")
        self.update_buttons()

    def update_buttons(self):
        name = self.selected()
        state = 'normal' if name else 'disabled'
        for button in (self.btn_watch, self.btn_info, self.btn_mute, self.btn_delete):
            button.config(state=state)
        self.btn_mute.config(text='Unmute' if name in self.muted else 'Mute')

    def update_status(self):
        if self.error:
            self.status.config(text='⚠  ' + shorten(self.error, 70), fg=DANGER)
        elif self.last_checked:
            self.status.config(text=f'Updated {self.last_checked:%H:%M:%S}  ·  checks every {POLL_SECONDS}s', fg=FAINT)

    def flash(self, message, color=SUBTLE):
        if self._flash_job:
            self.root.after_cancel(self._flash_job)
        self.status.config(text=message, fg=color)
        self._flash_job = self.root.after(4000, self._end_flash)

    def _end_flash(self):
        self._flash_job = None
        self.update_status()

    def on_right_click(self, event):
        name = self.tree.identify_row(event.y)
        if not name:
            return
        self.tree.selection_set(name)
        self.tree.focus(name)
        self.menu.delete(0, tk.END)
        self.menu.add_command(label='Watch on Twitch', command=self.watch_selected)
        self.menu.add_command(label='Info', command=self.info_selected)
        self.menu.add_command(label='Unmute' if name in self.muted else 'Mute', command=self.toggle_mute_selected)
        self.menu.add_separator()
        self.menu.add_command(label='Remove', command=self.delete_selected, foreground=DANGER)
        self.menu.tk_popup(event.x_root, event.y_root)

    # -- actions -------------------------------------------------------------
    def add_streamer(self):
        name = self.entry.value().lower()
        if not name:
            self.entry.focus_set()
            return
        if name in (n.lower() for n in self.names):
            self.flash(f'{name} is already on your list')
            return
        self.add_button.config(state='disabled', text='Adding…')

        def work():
            result = adduser(name)
            if result == 0:
                ensure_logo(name)
            return result

        self.run_bg(work, lambda result: self.on_added(name, result))

    def on_added(self, name, result):
        self.add_button.config(state='normal', text='Add streamer')
        if result == 2:
            self.flash(f'{name} is already on your list')
            return
        if result != 0:
            messagebox.showerror('Streamer not found',
                                 f'Could not find a Twitch user called "{name}".', parent=self.root)
            return
        self.names.append(name)
        self.drop_avatar(name)
        self.entry.clear()
        self.refresh_table()
        self.tree.selection_set(name)
        self.tree.see(name)
        self.flash(f'Added {name}', ACCENT_SOFT)
        self.wake.set()

    def delete_selected(self):
        name = self.selected()
        if not name:
            return
        if not messagebox.askyesno('Remove streamer', f'Remove "{name}" from your list?', parent=self.root):
            return
        self.names.remove(name)
        self.muted.discard(name)
        self.notified.discard(name)
        self.close_popup(name)
        try:
            os.remove(logo_path(name))
        except OSError:
            pass
        self.save_config()
        self.refresh_table()
        self.drop_avatar(name)
        self.flash(f'Removed {name}')

    def toggle_mute_selected(self):
        name = self.selected()
        if not name:
            return
        if name in self.muted:
            self.muted.discard(name)
            message = f'{name} unmuted - you will get alerts again'
        else:
            self.muted.add(name)
            self.close_popup(name)
            message = f'{name} muted - no more alerts'
        self.save_config()
        self.refresh_table()
        self.flash(message)

    def watch_selected(self):
        name = self.selected()
        if name:
            webbrowser.open(twitch_url(name))

    def info_selected(self):
        name = self.selected()
        if name:
            self.show_info(name)

    # -- live notification popups ---------------------------------------------
    def show_popup(self, name, stream):
        win = tk.Toplevel(self.root)
        win.overrideredirect(True)
        win.attributes('-topmost', True)
        win.configure(bg=ACCENT)

        card = tk.Frame(win, bg=SURFACE)
        card.pack(fill='both', expand=True, padx=2, pady=2)
        picture = tk.Label(card, image=self.avatar(name, 56), bg=SURFACE)
        picture.pack(side='left', padx=(16, 12))
        body = tk.Frame(card, bg=SURFACE)
        body.pack(side='left', fill='both', expand=True, pady=14)
        top = tk.Frame(body, bg=SURFACE)
        top.pack(anchor='w')
        tk.Label(top, text='● LIVE', fg=LIVE, bg=SURFACE, font=(FONT, 9, 'bold')).pack(side='left')
        tk.Label(top, text=stream.get('user_name') or name, fg=TEXT, bg=SURFACE,
                 font=(FONT, 13, 'bold')).pack(side='left', padx=(8, 0))
        tk.Label(body, text=shorten(stream.get('game_name') or 'Just went live', 40), fg=ACCENT_SOFT,
                 bg=SURFACE, font=(FONT, 10, 'bold')).pack(anchor='w')
        tk.Label(body, text=shorten(stream.get('title'), 46), fg=SUBTLE, bg=SURFACE,
                 font=(FONT, 9)).pack(anchor='w')

        close = tk.Label(card, text='✕', fg=FAINT, bg=SURFACE, font=(FONT, 11), cursor='hand2')
        close.place(relx=1.0, x=-10, y=6, anchor='ne')
        close.bind('<Enter>', lambda e: close.config(fg=TEXT))
        close.bind('<Leave>', lambda e: close.config(fg=FAINT))
        close.bind('<Button-1>', lambda e: self.close_popup(name))

        def watch(_event):
            webbrowser.open(twitch_url(name))
            self.close_popup(name)

        for widget in (card, picture, body, top, *top.winfo_children(), *body.winfo_children()):
            widget.bind('<Button-1>', watch)
            widget.config(cursor='hand2')

        def pulse(on=True):
            if win.winfo_exists():
                win.configure(bg=ACCENT if on else ACCENT_DIM)
                win.after(700, pulse, not on)

        pulse()
        self.popups[name] = win
        self.restack_popups()

    def close_popup(self, name):
        win = self.popups.pop(name, None)
        if win is not None and win.winfo_exists():
            win.destroy()
        self.restack_popups()

    def restack_popups(self):
        screen_width = self.root.winfo_screenwidth()
        y = 24
        for win in self.popups.values():
            win.geometry(f'{POPUP_W}x{POPUP_H}+{screen_width - POPUP_W - 24}+{y}')
            y += POPUP_H + 12

    # -- info window -----------------------------------------------------------
    def show_info(self, name):
        stream = self.streams.get(name.lower())
        win = tk.Toplevel(self.root, bg=BG)
        win.withdraw()  # position it before showing
        win.title(f'{name} - IsStreamerLive')
        win.resizable(False, False)
        win.transient(self.root)
        win.bind('<Escape>', lambda e: win.destroy())

        head = tk.Frame(win, bg=BG)
        head.pack(fill='x', padx=24, pady=(22, 16))
        tk.Label(head, image=self.avatar(name, 80, live=bool(stream)), bg=BG).pack(side='left')
        text = tk.Frame(head, bg=BG)
        text.pack(side='left', padx=16)
        tk.Label(text, text=(stream or {}).get('user_name') or name, font=(FONT, 18, 'bold'),
                 fg=TEXT, bg=BG).pack(anchor='w')
        tk.Label(text, text='●  LIVE' if stream else 'Offline', fg=LIVE if stream else SUBTLE, bg=BG,
                 font=(FONT, 10, 'bold')).pack(anchor='w')
        if name in self.muted:
            tk.Label(text, text='Alerts muted', fg=FAINT, bg=BG, font=(FONT, 9)).pack(anchor='w')

        footer = tk.Frame(win, bg=BG)
        footer.pack(side='bottom', fill='x', padx=24, pady=16)
        make_button(footer, 'Close', win.destroy).pack(side='right')
        make_button(footer, 'Watch on Twitch', lambda: webbrowser.open(twitch_url(name)),
                    'primary').pack(side='right', padx=(0, 8))

        card = tk.Frame(win, bg=SURFACE, highlightthickness=1, highlightbackground=BORDER, width=452)
        card.pack(fill='both', expand=True, padx=24)
        card.grid_columnconfigure(1, weight=1, minsize=340)
        fields = {}
        keys = ('Game', 'Title', 'Viewers', 'Uptime', 'Tags')
        for row, key in enumerate(keys):
            pady = (14 if row == 0 else 6, 14 if row == len(keys) - 1 else 0)
            tk.Label(card, text=key.upper(), fg=FAINT, bg=SURFACE, font=(FONT, 8, 'bold')).grid(
                row=row, column=0, sticky='nw', padx=(16, 14), pady=(pady[0] + 2, 0))
            value = tk.Label(card, text='…', fg=TEXT, bg=SURFACE, font=(FONT, 10), wraplength=330,
                             justify='left', anchor='w')
            value.grid(row=row, column=1, sticky='nw', padx=(0, 16), pady=pady)
            fields[key] = value

        def fill(**values):
            if win.winfo_exists():
                for key, value in values.items():
                    fields[key].config(text=value or '-')

        if stream:
            fill(Game=stream.get('game_name'), Title=stream.get('title'),
                 Viewers=f"{stream['viewer_count']:,}", Uptime=format_uptime(stream.get('started_at')),
                 Tags=', '.join(stream.get('tags') or []))
        else:
            def on_data(data):
                entry = data[0] if isinstance(data, list) and data else {}
                fill(Game=entry.get('game_name'), Title=entry.get('title'), Viewers='-',
                     Uptime='Offline', Tags=', '.join(entry.get('tags') or []))
            self.run_bg(lambda: get_data(name), on_data)

        # Center over the main window, then show
        win.update_idletasks()
        w, h = win.winfo_reqwidth(), win.winfo_reqheight()
        x = self.root.winfo_rootx() + (self.root.winfo_width() - w) // 2
        y = self.root.winfo_rooty() + (self.root.winfo_height() - h) // 3
        win.geometry(f'+{max(x, 0)}+{max(y, 0)}')
        win.deiconify()
        dark_title_bar(win)
        win.focus_set()


def main():
    root = tk.Tk()
    App(root)
    root.mainloop()


if __name__ == '__main__':
    main()
