"""Janela do Boss Timer (overlay sobre o jogo). Visual no estilo do Leaf Overlay: painéis escuros, destaque roxo,
verde = nasceu, âmbar = quase, barra de progresso em cada timer. O fundo da janela é transparente e deixa o clique
passar para o jogo; só os painéis e botões pegam o mouse."""
import json
import queue
import threading
import time
import tkinter as tk

from bosstimer import app, core, items, room

KEY = "#010203"                      # cor "furada": transparente e não pega clique
PANEL, BORDER = "#0a0d16", "#38336a"
ACC, OK, WARN, MEU = "#8f7bff", "#5fd39a", "#ffc872", "#6fb6ff"
TXT, MUT = "#eef1f8", "#9aa4bd"
BTN, BTN_HOT = "#1f1e3b", "#322e5c"
FONT = ("Segoe UI", 9)
MONO = ("Consolas", 14, "bold")


_ICONS = {}


def icon(boss_id, size=28):
    """Rostinho do boss (data/icons/<id>.png) como imagem do Tk; vazio se não houver."""
    from PIL import Image, ImageTk
    key = (boss_id, size)
    if key not in _ICONS:
        f = core.ROOT / "data" / "icons" / f"{boss_id}.png"
        try:
            im = Image.open(f).convert("RGBA")
            if size != im.width:
                im = im.resize((size, size), Image.NEAREST if size > im.width else Image.LANCZOS)
        except Exception:
            im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        _ICONS[key] = ImageTk.PhotoImage(im)
    return _ICONS[key]


def item_icon(game_id, size=20):
    from PIL import Image, ImageTk
    key = ("item", game_id, size)
    if key not in _ICONS:
        try:
            im = Image.open(core.ROOT / "data" / "item_icons" / f"{game_id}.png").convert("RGBA")
            if size != im.width:
                im = im.resize((size, size), Image.LANCZOS)
        except Exception:
            im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        _ICONS[key] = ImageTk.PhotoImage(im)
    return _ICONS[key]


def mob_icon(npc_id, size=24):
    from PIL import Image, ImageTk
    key = ("mob", npc_id, size)
    if key not in _ICONS:
        try:
            im = Image.open(core.ROOT / "data" / "mob_icons" / f"{npc_id}.png").convert("RGBA")
            if size != im.width:
                im = im.resize((size, size), Image.LANCZOS)
        except Exception:
            im = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        _ICONS[key] = ImageTk.PhotoImage(im)
    return _ICONS[key]


def pct(v):
    """Mesma formatação do site (vírgula, menos casas quanto maior a chance)."""
    n = float(v or 0)
    digits = 0 if n >= 10 else 1 if n >= 1 else 2 if n >= 0.1 else 3
    return f"{n:.{digits}f}".replace(".", ",") + "%"


def hhmmss(sec):
    m, s = divmod(int(max(0, sec)), 60)
    h, m = divmod(m, 60)
    return f"{h}:{m:02d}:{s:02d}" if h else f"{m}:{s:02d}"


class Overlay:
    def __init__(self, cfg, bosses, maps):
        self.cfg, self.bosses = cfg, bosses
        self.timers = core.Timers(core.USER / "timers.json", me=cfg["client_id"])
        self.timers.respawn_by_id = {b["id"]: b["respawn_s"] for b in bosses}
        self.pub = room.Publisher(self.code, self.timers.wire)
        self.recv = room.Receiver(self.code, self.on_remote)
        self.index = items.ItemIndex()
        self.watch = items.ItemWatcher(self.index, lambda: self.cfg["window_title"])
        self.settings = None
        self.scanner = app.Scanner(cfg, bosses, maps, self.timers, lambda b: self.pub.kick.set())
        self.alerted = set()
        try:
            self.drops = json.loads((core.ROOT / "data" / "drops.json").read_text(encoding="utf-8"))
        except Exception:
            self.drops = {}
        self.tip, self.tip_boss = None, None
        self.row_sig, self.rows = None, {}
        self.open_panel = None

        r = self.root = tk.Tk()
        self.base_scaling = r.winfo_fpixels("1i") / 72
        self.sc = max(0.5, cfg["ui_scale"] / 100)
        r.tk.call("tk", "scaling", self.base_scaling * self.sc)
        r.title("Boss Timer")
        r.overrideredirect(True)
        r.attributes("-topmost", cfg["topmost"], "-alpha", cfg["opacity"] / 100, "-transparentcolor", KEY)
        r.configure(bg=KEY)
        r.geometry(cfg.get("pos", "+40+200"))
        self.box = tk.Frame(r, bg=KEY)
        self.box.pack(padx=5, pady=5)
        self.build_top()
        self.panels = {}
        self.build_opacity()
        self.build_group()
        self.build_list()
        self.live = self.panel_frame()
        self.live_lab = tk.Label(self.live, text="", bg=PANEL, fg=WARN, font=("Segoe UI", 9, "bold"), anchor="w")
        self.live_lab.pack(fill="x", padx=6, pady=(4, 2))
        self.live_bar = tk.Frame(self.live, bg="#2a2540", height=4)
        self.live_bar.pack(fill="x", padx=6, pady=(0, 5))
        self.live_fill = tk.Frame(self.live_bar, bg=ACC, height=4)
        self.live_fill.place(x=0, y=0, relheight=1, relwidth=0)
        self.live_frame_visible = False
        self.rows_frame = tk.Frame(self.box, bg=KEY)
        self.rows_frame.pack(fill="x")
        self.empty = tk.Label(self.box, text="", bg=PANEL, fg=MUT, font=("Segoe UI", 8), padx=8, pady=4,
                              highlightthickness=1, highlightbackground=BORDER)
        self.toast = tk.Label(self.box, text="", bg=PANEL, fg="#d9d2ff", font=("Segoe UI", 8), padx=8, pady=4,
                              highlightthickness=1, highlightbackground=BORDER, wraplength=300, justify="left")
        self._toast_job = None
        r.update_idletasks()
        if cfg.get("hide_from_capture"):
            core.hide_from_capture(core.user32.GetParent(r.winfo_id()) or r.winfo_id())
        self.pub.start()
        self.recv.start()
        self.watch.start()
        self.scanner.start()
        self.hidden = False
        self.cmds = queue.Queue()
        self.toggle_was_down = False
        self.tray = None
        self.start_tray()
        self.tick()
        self.poll_keys()
        if cfg.get("start_hidden"):
            self.root.after(300, self.hide_to_tray)
        else:
            self.root.after(800, lambda: self.say("O programa fica na bandeja do relógio. " + self.toggle_hint(), 6000))

    def px(self, n):
        return max(8, round(n * self.sc))

    # ---------- construção ----------
    def panel_frame(self, pack=True):
        f = tk.Frame(self.box, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        return f

    def btn(self, parent, text, cmd, fg=TXT, width=None, bold=False):
        b = tk.Button(parent, text=text, command=cmd, relief="flat", bd=0, bg=BTN, fg=fg, activebackground=BTN_HOT,
                      activeforeground=fg, cursor="hand2", padx=6, pady=1, width=width,
                      font=("Segoe UI", 9, "bold" if bold else "normal"), highlightthickness=1, highlightbackground=BORDER)
        b.bind("<Enter>", lambda e: b.config(bg=BTN_HOT))
        b.bind("<Leave>", lambda e: b.config(bg=BTN))
        return b

    def build_top(self):
        top = tk.Frame(self.box, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
        top.pack(fill="x", pady=(0, 4))
        grip = tk.Label(top, text="⋮⋮", bg=PANEL, fg=MUT, cursor="fleur", font=("Segoe UI", 9, "bold"))
        grip.pack(side="left", padx=(5, 2))
        grip.bind("<ButtonPress-1>", self._drag_start)
        grip.bind("<B1-Motion>", self._drag)
        grip.bind("<ButtonRelease-1>", self._drag_end)
        tk.Label(top, text="🍃", bg=PANEL, fg=TXT, font=("Segoe UI Emoji", 9)).pack(side="left")
        self.clock = tk.Label(top, text="--:--", bg=PANEL, fg="#d9d2ff", font=("Consolas", 10, "bold"))
        self.clock.pack(side="left", padx=4)
        self.group_btn = tk.Button(top, text="Grupo", command=lambda: self.toggle("group"), relief="flat", bd=0, bg=PANEL,
                                   fg=WARN, anchor="w", cursor="hand2", font=("Segoe UI", 9, "bold"), activebackground=BTN_HOT)
        self.group_btn.pack(side="left", fill="x", expand=True, padx=2)
        self.btn(top, "+ Chefe", lambda: self.toggle("list")).pack(side="left", padx=2, pady=3)
        self.btn(top, "⚙", self.open_settings).pack(side="left", padx=2)
        self.sound_btn = self.btn(top, "🔔", self.toggle_sound)
        self.sound_btn.pack(side="left", padx=2)
        self.btn(top, "◐", lambda: self.toggle("opac")).pack(side="left", padx=2)
        self.btn(top, "✕", self.hide_to_tray, fg="#ff9b9b").pack(side="left", padx=(2, 4))
        self.sound_btn.config(text="🔔" if self.cfg["sound"] else "🔕")

    def build_opacity(self):
        f = self.panel_frame()
        self.panels["opac"] = f
        tk.Label(f, text="Transparência", bg=PANEL, fg=MUT, font=FONT).pack(side="left", padx=6, pady=5)
        s = tk.Scale(f, from_=35, to=100, orient="horizontal", showvalue=False, length=150, bg=PANEL, fg=TXT,
                     troughcolor="#2a2540", highlightthickness=0, bd=0, activebackground=ACC, command=self.set_opacity)
        s.set(self.cfg["opacity"])
        s.pack(side="left", padx=6)

    def build_group(self):
        f = self.panel_frame()
        self.panels["group"] = f
        self.group_info = tk.Label(f, text="", bg=PANEL, fg=TXT, font=("Segoe UI", 9), justify="left", anchor="w", wraplength=290)
        self.group_info.pack(fill="x", padx=8, pady=(6, 4))
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", padx=6, pady=(0, 3))
        self.btn(row, "Copiar código", self.copy_code, bold=True).pack(side="left", padx=2)
        self.btn(row, "Copiar link", self.copy_link).pack(side="left", padx=2)
        self.btn(row, "Abrir no site", self.open_site).pack(side="left", padx=2)
        row2 = tk.Frame(f, bg=PANEL)
        row2.pack(fill="x", padx=6, pady=(0, 6))
        self.btn(row2, "Criar grupo", self.create_group, fg=OK).pack(side="left", padx=2)
        self.btn(row2, "Entrar com código/link", self.ask_room).pack(side="left", padx=2)
        self.btn(row2, "Sair", self.leave_group, fg="#ff9b9b").pack(side="left", padx=2)

    def build_list(self):
        f = self.panel_frame()
        self.panels["list"] = f
        self.search = tk.StringVar()
        e = tk.Entry(f, textvariable=self.search, bg="#161830", fg=TXT, insertbackground=TXT, relief="flat", font=FONT,
                     highlightthickness=1, highlightbackground=BORDER, highlightcolor=ACC)
        e.pack(fill="x", padx=6, pady=(6, 3))
        self.search.trace_add("write", lambda *_: self.fill_list())
        self.leg = tk.Label(f, text="", bg=PANEL, fg=MUT, font=("Segoe UI", 8), anchor="w")
        self.leg.pack(fill="x", padx=8)
        wrap = tk.Frame(f, bg=PANEL)
        wrap.pack(fill="x", padx=6, pady=3)
        self.canvas = tk.Canvas(wrap, bg=PANEL, height=self.px(270), width=self.px(330), highlightthickness=0, bd=0)
        sb = tk.Scrollbar(wrap, orient="vertical", command=self.canvas.yview)
        self.canvas.configure(yscrollcommand=sb.set)
        self.canvas.pack(side="left", fill="x", expand=True)
        sb.pack(side="right", fill="y")
        self.inner = tk.Frame(self.canvas, bg=PANEL)
        self.canvas.create_window((0, 0), window=self.inner, anchor="nw")
        self.inner.bind("<Configure>", lambda e: self.canvas.configure(scrollregion=self.canvas.bbox("all")))
        self.canvas.bind("<Enter>", lambda e: self.canvas.bind_all("<MouseWheel>", lambda ev: self.canvas.yview_scroll(-1 * (ev.delta // 120), "units")))
        self.canvas.bind("<Leave>", lambda e: self.canvas.unbind_all("<MouseWheel>"))
        row = tk.Frame(f, bg=PANEL)
        row.pack(fill="x", padx=6, pady=(0, 6))
        self.btn(row, "Avistado", lambda: self.add_boss(False)).pack(side="left", padx=2)
        self.btn(row, "Morreu agora", lambda: self.add_boss(True), fg=OK, bold=True).pack(side="left", padx=2)
        self.selected = None
        self.list_rows = {}
        self.list_items = []
        self.fill_list()

    # ---------- ações ----------
    def _drag_start(self, e):
        self._dx, self._dy = e.x_root - self.root.winfo_x(), e.y_root - self.root.winfo_y()

    def _drag(self, e):
        self.root.geometry(f"+{e.x_root - self._dx}+{e.y_root - self._dy}")

    def _drag_end(self, _):
        self.cfg["pos"] = f"+{self.root.winfo_x()}+{self.root.winfo_y()}"
        self.save_cfg()

    def save_cfg(self):
        app.CONFIG.write_text(json.dumps(self.cfg, indent=1), encoding="utf-8")

    def say(self, text, ms=3500):
        self.toast.config(text=text)
        self.toast.pack(fill="x", pady=(4, 0))
        if self._toast_job:
            self.root.after_cancel(self._toast_job)
        self._toast_job = self.root.after(ms, self.toast.pack_forget)

    def toggle(self, name):
        for n, f in self.panels.items():
            f.pack_forget()
        if self.open_panel == name:
            self.open_panel = None
            return
        self.open_panel = name
        self.panels[name].pack(fill="x", pady=(0, 4), after=self.box.winfo_children()[0])
        if name == "group":
            self.refresh_group()
        if name == "list":
            self.fill_list()

    def set_opacity(self, v):
        self.cfg["opacity"] = int(float(v))
        self.root.attributes("-alpha", self.cfg["opacity"] / 100)
        self.save_cfg()

    def toggle_sound(self):
        self.cfg["sound"] = not self.cfg["sound"]
        self.sound_btn.config(text="🔔" if self.cfg["sound"] else "🔕")
        self.save_cfg()
        if self.cfg["sound"]:
            threading.Thread(target=self.beep, daemon=True).start()

    def beep(self):
        if not self.cfg["sound"]:
            return
        try:
            import winsound
            for f in (880, 1175, 1568):
                winsound.Beep(f, 140)
        except Exception:
            pass

    def on_remote(self, entries):
        if self.timers.apply_remote(entries):
            self.row_sig = None

    # grupo
    def code(self):
        """Código do grupo atual; vazio se não há grupo ou se ele já expirou (24 h)."""
        return room.active(room.parse_room(self.cfg["room"]))

    def link(self):
        return f"{app.SITE}/#/boss-party/{self.code()}"

    def copy_text(self, text, ok):
        self.root.clipboard_clear()
        self.root.clipboard_append(text)
        self.root.update()
        self.say(ok)

    def copy_code(self):
        if self.code():
            self.copy_text(self.code(), "Código do grupo copiado. Mande para os amigos.")
        else:
            self.say("Ainda não há grupo. Use “Criar grupo”.")

    def copy_link(self):
        if self.code():
            self.copy_text(self.link(), "Link do grupo copiado.")
        else:
            self.say("Ainda não há grupo. Use “Criar grupo”.")

    def open_site(self):
        import webbrowser
        webbrowser.open(self.link() if self.code() else f"{app.SITE}/#/boss-party")

    def create_group(self):
        """Grupo novo e privado: código aleatório de 12 caracteres + hora de criação. Vale por 24 horas."""
        self.cfg["room"] = room.new_code()
        self.save_cfg()
        self.pub.kick.set()
        self.refresh_group()
        self.copy_text(self.cfg["room"], "Grupo criado (vale 24 h). Código copiado: mande para os amigos.")

    def ask_room(self):
        from tkinter import simpledialog
        v = simpledialog.askstring("Entrar no grupo", "Cole o código ou o link do grupo:", parent=self.root)
        if v:
            code = room.parse_room(v)
            if 8 <= len(code) <= 24 and code.isalnum() and not room.active(code):
                self.say("Este grupo expirou (os grupos duram 24 horas). Peça um código novo.")
            elif 8 <= len(code) <= 24 and code.isalnum():
                self.cfg["room"] = code
                self.save_cfg()
                self.pub.kick.set()
                self.refresh_group()
                self.say("Entrou no grupo.")
            else:
                self.say("Código inválido. Copie de novo o link ou código do grupo.")

    def leave_group(self):
        self.cfg["room"] = ""
        self.save_cfg()
        self.refresh_group()
        self.say("Saiu do grupo. A lista continua só no seu computador.")

    def refresh_group(self):
        if self.code():
            self.group_info.config(text=f"Grupo privado · código {self.code()}\nExpira em {room.left_text(room.expires_at(self.code()) - time.time())}. "
                                        f"Quem tem o código vê e edita a lista. Não publique em lugar aberto.")
        else:
            self.group_info.config(text="Sem grupo. Crie um (código novo) ou entre com o código/link de um amigo.\nNão precisa de conta.")

    # lista de chefes
    def pick(self, boss):
        self.selected = boss
        for bid, w in self.list_rows.items():
            sel = bid == boss["id"]
            for x in [w] + list(w.winfo_children()) + [c for ch in w.winfo_children() for c in ch.winfo_children()]:
                try:
                    x.config(bg=BTN_HOT if sel else PANEL)
                except tk.TclError:
                    pass

    def fill_list(self):
        term = self.search.get().strip().lower()
        for w in self.inner.winfo_children():
            w.destroy()
        self.list_rows = {}
        self.list_items = []
        self.selected = None
        for b in sorted(self.bosses, key=lambda b: b["name"].lower()):
            hay = (b["name"] + " " + " ".join(b["maps"])).lower()
            if term and term not in hay:
                continue
            self.list_items.append(b)
            row = tk.Frame(self.inner, bg=PANEL, cursor="hand2")
            row.boss_id = b["id"]
            row.pack(fill="x")
            img = tk.Label(row, image=icon(b["id"], self.px(32)), bg=PANEL)
            img.pack(side="left", padx=(4, 6), pady=1)
            txt = tk.Frame(row, bg=PANEL)
            txt.pack(side="left", fill="x", expand=True)
            tk.Label(txt, text=b["name"], bg=PANEL, fg=TXT, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
            tk.Label(txt, text=f"{', '.join(b['maps'][:2]) or 'qualquer mapa'}  ·  {b['respawn_s'] // 60} min", bg=PANEL, fg=MUT,
                     font=("Segoe UI", 8), anchor="w").pack(fill="x")
            for wdg in [row, img, txt] + list(txt.winfo_children()):
                wdg.bind("<Button-1>", lambda e, b=b: self.pick(b))
                wdg.bind("<Double-Button-1>", lambda e, b=b: (self.pick(b), self.add_boss(False)))
            self.list_rows[b["id"]] = row
        self.canvas.yview_moveto(0)
        self.leg.config(text=f"{len(self.list_items)} chefe(s). Clique para escolher; duplo clique = avistado.")

    def add_boss(self, died):
        b = self.selected
        if not b:
            self.say("Escolha um chefe na lista.")
            return
        sc = self.scanner
        mp = sc.map_name if sc.map_name and (not b["maps"] or sc.map_name in b["maps"]) else (b["maps"][0] if b["maps"] else (sc.map_name or "mapa desconhecido"))
        if died:
            self.timers.died(b, mp)
        else:
            self.timers.seen(b, mp)
        self.pub.kick.set()
        self.row_sig = None
        self.say(f"{b['name']}: {'contando' if died else 'avistado'} em {mp}.")

    # ---------- linhas dos timers ----------
    def _act(self, fn, key):
        fn(key)
        self.pub.kick.set()
        self.row_sig = None

    def build_rows(self, snap):
        for w in self.rows_frame.winfo_children():
            w.destroy()
        self.rows = {}
        for t in snap:
            k = t["key"]
            mine = t.get("src") == self.cfg["client_id"]
            card = tk.Frame(self.rows_frame, bg=PANEL, highlightthickness=1, highlightbackground=BORDER)
            card.boss_id = t["boss_id"]
            card.pack(fill="x", pady=2)
            side = tk.Frame(card, bg=MEU if mine else ACC, width=3)
            side.pack(side="left", fill="y")
            body = tk.Frame(card, bg=PANEL)
            body.pack(side="left", fill="x", expand=True)
            top = tk.Frame(body, bg=PANEL)
            top.pack(fill="x", padx=6, pady=(3, 0))
            tk.Label(top, image=icon(t["boss_id"], self.px(32)), bg=PANEL).pack(side="left", padx=(0, 6))
            names = tk.Frame(top, bg=PANEL)
            names.pack(side="left", fill="x", expand=True)
            tk.Label(names, text=t["name"], bg=PANEL, fg=TXT, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
            tk.Label(names, text=t["map"] or "mapa desconhecido", bg=PANEL, fg=MUT, font=("Segoe UI", 8), anchor="w").pack(fill="x")
            time_lab = tk.Label(top, text="", bg=PANEL, fg=TXT, font=MONO, width=7, anchor="e")
            time_lab.pack(side="left", padx=4)
            acts = tk.Frame(top, bg=PANEL)
            acts.pack(side="left")
            running = t["state"] == "running" and t["respawn_at"] > time.time()
            if running:
                self.btn(acts, "II", lambda k=k: self._act(self.timers.pause, k)).pack(side="left", padx=1)
            else:
                self.btn(acts, "▶", lambda k=k: self._act(self.timers.play, k), fg=OK).pack(side="left", padx=1)
            self.btn(acts, "✕", lambda k=k: self._act(self.timers.remove, k), fg="#ff9b9b").pack(side="left", padx=1)
            track = tk.Frame(body, bg="#2a2540", height=3)
            track.pack(fill="x", pady=(3, 0))
            fill = tk.Frame(track, bg=ACC, height=3)
            fill.place(x=0, y=0, relheight=1, relwidth=0)
            self.rows[k] = {"card": card, "time": time_lab, "fill": fill, "side": side, "mine": mine}

    def paint_rows(self, snap, now):
        for t in snap:
            w = self.rows.get(t["key"])
            if not w:
                continue
            base = MEU if w["mine"] else ACC
            if t["state"] == "seen":
                w["time"].config(text="avistado", fg=WARN, font=("Segoe UI", 9, "bold"))
                w["fill"].place(relwidth=0)
                w["card"].config(highlightbackground=BORDER)
            elif t["state"] == "paused":
                w["time"].config(text=hhmmss(t["remaining"]), fg=MUT, font=MONO)
                tot = t.get("respawn_s") or 1
                w["fill"].place(relwidth=max(0, min(1, 1 - t["remaining"] / tot))); w["fill"].config(bg=MUT)
                w["card"].config(highlightbackground=BORDER)
            else:
                left = t["respawn_at"] - now
                tot = t.get("respawn_s") or max(1, t["respawn_at"] - t["died_at"])
                if left <= 0:
                    on = int(now * 2) % 2 == 0
                    w["time"].config(text="NASCEU", fg=OK, font=("Segoe UI", 9, "bold"))
                    w["fill"].place(relwidth=1); w["fill"].config(bg=OK)
                    w["card"].config(highlightbackground=OK if on else BORDER)
                    k = (t["key"], t["respawn_at"])
                    if k not in self.alerted:
                        self.alerted.add(k)
                        threading.Thread(target=self.beep, daemon=True).start()
                else:
                    near = left <= self.cfg['near_seconds']
                    w["time"].config(text=hhmmss(left), fg=WARN if near else TXT, font=MONO)
                    w["fill"].place(relwidth=max(0, min(1, 1 - left / tot))); w["fill"].config(bg=WARN if near else base)
                    w["card"].config(highlightbackground="#a8844a" if near else BORDER)

    # ---------- teclas: drops do boss e info do item (Shift por padrão, configurável) ----------
    KEYS = {"shift": 0x10, "ctrl": 0x11, "alt": 0x12}

    def key_down(self, name):
        vk = self.KEYS.get(name)
        return bool(vk and core.user32.GetAsyncKeyState(vk) & 0x8000)

    def boss_under(self, x, y):
        try:
            w = self.root.winfo_containing(x, y)
        except (KeyError, tk.TclError):
            return None, False
        over = w is not None
        while w is not None:
            bid = getattr(w, "boss_id", None)
            if bid:
                return bid, True
            w = w.master
        return None, over

    TOGGLE_KEYS = {"insert": 0x2D, "home": 0x24, "end": 0x23, "pause": 0x13, "f8": 0x77, "f9": 0x78, "f10": 0x79, "f11": 0x7A, "f12": 0x7B}

    def toggle_hint(self):
        k = self.cfg.get("toggle_key", "insert")
        return f"{k.capitalize() if k != 'off' else 'Nenhuma tecla'} mostra/esconde a janelinha." if k != "off" else "Use o ícone da bandeja para mostrar/esconder."

    # ---------- bandeja do relógio ----------
    def start_tray(self):
        """Ícone ao lado do relógio: clique abre/esconde; botão direito tem Mostrar/esconder, Configurações e Sair."""
        try:
            import pystray
            from PIL import Image, ImageDraw
            img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
            d = ImageDraw.Draw(img)
            d.rounded_rectangle((2, 2, 62, 62), 14, fill=(10, 13, 22, 255), outline=(143, 123, 255, 255), width=3)
            d.ellipse((14, 18, 50, 50), fill=(95, 211, 154, 255))
            d.polygon([(32, 8), (42, 22), (22, 22)], fill=(95, 211, 154, 255))
            d.rectangle((30, 44, 34, 58), fill=(10, 13, 22, 255))
            menu = pystray.Menu(
                pystray.MenuItem("Mostrar / esconder", lambda: self.cmds.put("toggle"), default=True),
                pystray.MenuItem("Configurações", lambda: self.cmds.put("settings")),
                pystray.Menu.SEPARATOR,
                pystray.MenuItem("Sair do programa", lambda: self.cmds.put("quit")))
            self.tray = pystray.Icon("NinBossTimer", img, "Nin Boss Timer", menu)
            self.tray.run_detached()
        except Exception:
            self.tray = None   # sem bandeja o programa continua funcionando (Insert e o ✕ ainda escondem/mostram)

    def hide_to_tray(self):
        self.hide_tip()
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.destroy()
        self.root.withdraw()
        self.hidden = True
        self.update_masks()

    def show_window(self):
        self.root.deiconify()
        self.root.attributes("-topmost", self.cfg["topmost"])
        self.hidden = False
        self.update_masks()

    def toggle_window(self):
        (self.show_window if self.hidden else self.hide_to_tray)()

    def quit_app(self):
        self.closing = True
        if self.tray is not None:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.root.destroy()

    def handle_cmds(self):
        while True:
            try:
                cmd = self.cmds.get_nowait()
            except queue.Empty:
                return
            if cmd == "toggle":
                self.toggle_window()
            elif cmd == "settings":
                if self.hidden:
                    self.show_window()
                self.open_settings()
            elif cmd == "quit":
                self.quit_app()
                return

    def poll_keys(self):
        if getattr(self, "closing", False):
            return
        try:
            self.handle_cmds()
            vk = self.TOGGLE_KEYS.get(self.cfg.get("toggle_key", "insert"))
            down = bool(vk and core.user32.GetAsyncKeyState(vk) & 0x8000)
            if down and not self.toggle_was_down:
                self.toggle_window()
            self.toggle_was_down = down
            if self.hidden:
                self.root.after(80, self.poll_keys)
                return
            x, y = self.root.winfo_pointerxy()
            bid, over = self.boss_under(x, y)
            if bid and self.key_down(self.cfg["drops_key"]):
                self.watch.request = None
                self.show_tip(("boss", bid), x, y)
            elif not over and self.key_down(self.cfg["item_key"]):
                self.watch.request = (x, y)
                res = self.watch.result
                if res and abs(res[1][0] - x) < 90 and abs(res[1][1] - y) < 90 and time.time() - res[2] < 3:
                    self.show_tip(("item", res[0]["g"] or res[0]["en"]), x, y, res[0])
                else:
                    self.hide_tip()
            else:
                self.watch.request = None
                self.hide_tip()
        except Exception:
            self.hide_tip()
        self.root.after(80, self.poll_keys)

    def hide_tip(self):
        if self.tip is not None:
            self.tip.destroy()
            self.tip, self.tip_boss = None, None
            self.update_masks()

    def update_masks(self):
        """Janelas do programa (barra, tooltip, configurações): o OCR as vê pretas, então nunca lê o próprio texto."""
        rects = []
        for w in (self.root, self.tip, self.settings):
            try:
                if w is not None and w.winfo_exists():
                    rects.append((w.winfo_rootx() - 2, w.winfo_rooty() - 2, w.winfo_rootx() + w.winfo_width() + 2, w.winfo_rooty() + w.winfo_height() + 2))
            except tk.TclError:
                pass
        core.MASKS[:] = rects

    def tip_window(self):
        t = tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True, "-alpha", 0.97)
        f = tk.Frame(t, bg=PANEL, highlightthickness=1, highlightbackground=ACC)
        f.pack()
        t.update_idletasks()
        if self.cfg.get("hide_from_capture"):
            core.hide_from_capture(core.user32.GetParent(t.winfo_id()) or t.winfo_id())
        return t, f

    def place_tip(self, t, x, y, prefer_left=False):
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        if prefer_left:
            px = x - w - 24 if x - w - 24 > 0 else x + 24
        else:
            px = x + 20 if x + 20 + w < sw else x - w - 20
        py = y + 20 if y + 20 + h < sh else max(0, sh - h - 10)
        t.geometry(f"+{max(0, px)}+{py}")
        self.update_masks()

    def show_tip(self, key, x, y, item=None):
        if self.tip is None or self.tip_boss != key:
            self.hide_tip()
            self.tip_boss = key
            self.tip, f = self.tip_window()
            if key[0] == "boss":
                self.build_boss_tip(f, key[1])
            else:
                self.build_item_tip(f, item)
        self.place_tip(self.tip, x, y, prefer_left=key[0] == "item")

    def build_boss_tip(self, f, bid):
        boss = next((b for b in self.bosses if b["id"] == bid), None)
        head = tk.Frame(f, bg=PANEL)
        head.pack(fill="x", padx=8, pady=(6, 2))
        tk.Label(head, image=icon(bid, self.px(32)), bg=PANEL).pack(side="left", padx=(0, 6))
        tk.Label(head, text=boss["name"] if boss else "?", bg=PANEL, fg=TXT, font=("Segoe UI", 10, "bold")).pack(side="left")
        drops = self.drops.get(str(bid), [])
        tk.Label(f, text="Drops (iguais aos do site)" if drops else "Sem drops cadastrados no site", bg=PANEL, fg=MUT,
                 font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=8)
        for d in sorted(drops, key=lambda d: -float(d["c"] or 0))[:16]:
            row = tk.Frame(f, bg=PANEL)
            row.pack(fill="x", padx=8, pady=1)
            tk.Label(row, image=item_icon(d["g"], self.px(20)) if d.get("g") else "", width=self.px(20), bg=PANEL).pack(side="left")
            name = d["n"] if len(d["n"]) <= 30 else d["n"][:29] + "…"
            tk.Label(row, text=name + (f"  x{d['q']}" if (d.get("q") or 1) > 1 else ""), bg=PANEL, fg=TXT, font=FONT,
                     anchor="w").pack(side="left", padx=6, fill="x", expand=True)
            c = float(d["c"] or 0)
            tk.Label(row, text=pct(c), bg=PANEL, fg=OK if c >= 20 else WARN if c >= 2 else MUT,
                     font=("Consolas", 9, "bold"), width=8, anchor="e").pack(side="right")
        if len(drops) > 16:
            tk.Label(f, text=f"+ {len(drops) - 16} drops menores no site", bg=PANEL, fg=MUT, font=("Segoe UI", 8)).pack(pady=(2, 0))
        tk.Frame(f, bg=PANEL, height=6).pack()

    RARITY = {"common": MUT, "uncommon": OK, "enchanted": MEU, "rare": "#b58cff", "unique": WARN, "legendary": "#ff9b4d",
              "premium": WARN, "events": "#ff8a8a"}
    STATS_EN = {"crit_rate": "Critical chance", "crit_dmg": "Critical damage", "life_steal": "Life steal", "chakra_steal": "Chakra steal"}
    STATS_PT = {"crit_rate": "Chance de crítico", "crit_dmg": "Dano crítico", "life_steal": "Roubo de vida", "chakra_steal": "Roubo de chakra"}

    def build_item_tip(self, f, it):
        en = self.cfg["info_lang"] == "en"
        head = tk.Frame(f, bg=PANEL)
        head.pack(fill="x", padx=8, pady=(6, 2))
        if it.get("g"):
            tk.Label(head, image=item_icon(it["g"], self.px(32)), bg=PANEL).pack(side="left", padx=(0, 8))
        names = tk.Frame(head, bg=PANEL)
        names.pack(side="left")
        tk.Label(names, text=it["en"], bg=PANEL, fg=TXT, font=("Segoe UI", 11, "bold"), anchor="w").pack(fill="x")
        if it["pt"] and it["pt"] != it["en"]:
            tk.Label(names, text=it["pt"], bg=PANEL, fg=MUT, font=("Segoe UI", 9), anchor="w").pack(fill="x")
        meta = "  ·  ".join(x for x in (it["type"], it["weapon"], f"Nv {it['lvl']}" if it["lvl"] and it["lvl"] > 1 else "") if x)
        line = tk.Frame(f, bg=PANEL)
        line.pack(fill="x", padx=8)
        if it["rar"]:
            tk.Label(line, text=it["rar"], bg=PANEL, fg=self.RARITY.get(it["rar"].lower(), MUT), font=("Segoe UI", 9, "bold")).pack(side="left")
        if meta:
            tk.Label(line, text=("  ·  " if it["rar"] else "") + meta, bg=PANEL, fg=MUT, font=("Segoe UI", 9)).pack(side="left")
        desc = it["den"] if en else (it["dpt"] or it["den"])
        if desc:
            tk.Label(f, text=desc, bg=PANEL, fg="#c9cfe0", font=("Segoe UI", 9), wraplength=self.px(360), justify="left",
                     anchor="w").pack(fill="x", padx=8, pady=(6, 2))
        stats = []
        if it["dmg"]:
            stats.append(("Base damage" if en else "Dano base", f"{it['dmg']:g}"))
        if it["spd"]:
            stats.append(("Attack speed" if en else "Vel. de ataque", f"{it['spd']:g}"))
        stats += [(k, f"+{v}") for k, v in it["bon"]]
        stats += [((self.STATS_EN if en else self.STATS_PT).get(k, k), f"+{v:g}%") for k, v in it["pct"]]
        stats += [(("Requires " if en else "Requer ") + k, str(v)) for k, v in it["req"]]
        if it["sell"]:
            stats.append(("Sells for" if en else "Venda ao NPC", f"{it['sell']:,} Ryo".replace(",", ".")))
        if it["price"]:
            stats.append(("Game price" if en else "Preço no jogo", f"{it['price']:,} Ryo".replace(",", ".")))
        for k, v in stats:
            r = tk.Frame(f, bg=PANEL)
            r.pack(fill="x", padx=8)
            tk.Label(r, text=k, bg=PANEL, fg=MUT, font=("Segoe UI", 9)).pack(side="left")
            tk.Label(r, text=v, bg=PANEL, fg=TXT, font=("Segoe UI", 9, "bold")).pack(side="right")
        drops = it["drops"]
        tk.Frame(f, bg=BORDER, height=1).pack(fill="x", padx=8, pady=(6, 3))
        plus = "+" if len(drops) >= 40 else ""
        if drops:
            title = f"Dropped by ({len(drops)}{plus})" if en else f"Quem dropa ({len(drops)}{plus})"
        else:
            title = "No mob drops this item" if en else "Nenhum mob dropa este item"
        tk.Label(f, text=title, bg=PANEL, fg=MUT, font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=8)
        for name, lvl, chance, qty, boss, npc in drops[:12]:
            r = tk.Frame(f, bg=PANEL)
            r.pack(fill="x", padx=8, pady=1)
            tk.Label(r, image=mob_icon(npc, self.px(26)) if npc else "", width=self.px(26), bg=PANEL).pack(side="left")
            tk.Label(r, text=("★ " if boss else "") + name + (f"  x{qty}" if qty and qty > 1 else ""), bg=PANEL, fg=WARN if boss else TXT,
                     font=FONT, anchor="w").pack(side="left", padx=(6, 0))
            tk.Label(r, text=f"Nv {lvl}", bg=PANEL, fg=MUT, font=("Segoe UI", 8)).pack(side="left", padx=6)
            c = float(chance or 0)
            tk.Label(r, text=pct(c), bg=PANEL, fg=OK if c >= 20 else WARN if c >= 2 else MUT, font=("Consolas", 9, "bold"),
                     width=8, anchor="e").pack(side="right")
        if len(drops) > 12:
            tk.Label(f, text=f"+ {len(drops) - 12} …", bg=PANEL, fg=MUT, font=("Segoe UI", 8)).pack(anchor="w", padx=8)
        tk.Frame(f, bg=PANEL, height=6).pack()

    # ---------- configurações ----------
    def apply_settings(self, rebuild=False):
        c = self.cfg
        self.root.attributes("-topmost", c["topmost"], "-alpha", c["opacity"] / 100)
        core.hide_from_capture(core.user32.GetParent(self.root.winfo_id()) or self.root.winfo_id(), bool(c.get("hide_from_capture")))
        self.sound_btn.config(text="🔔" if c["sound"] else "🔕")
        if rebuild:
            self.sc = max(0.5, c["ui_scale"] / 100)
            self.root.tk.call("tk", "scaling", self.base_scaling * self.sc)
            self.canvas.config(height=self.px(270), width=self.px(330))
            self.row_sig = None
            self.fill_list()
        self.save_cfg()

    def open_settings(self):
        if self.settings is not None and self.settings.winfo_exists():
            self.settings.lift()
            return
        c = self.cfg
        w = self.settings = tk.Toplevel(self.root)
        w.title("Boss Timer · Configurações")
        w.configure(bg=PANEL)
        w.attributes("-topmost", True)
        w.resizable(False, False)
        w.geometry(f"+{self.root.winfo_x() + 40}+{self.root.winfo_y() + 40}")
        w.bind("<Destroy>", lambda e: self.root.after(50, self.update_masks))
        pad = {"padx": 12, "pady": 3}

        def section(text):
            tk.Label(w, text=text, bg=PANEL, fg=ACC, font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x", padx=12, pady=(10, 2))

        def slider(label, key, lo, hi, step, rebuild=False):
            row = tk.Frame(w, bg=PANEL)
            row.pack(fill="x", **pad)
            tk.Label(row, text=label, bg=PANEL, fg=TXT, font=FONT, width=24, anchor="w").pack(side="left")
            val = tk.Label(row, text=f"{c[key]}%", bg=PANEL, fg=MUT, font=FONT, width=5)
            sc = tk.Scale(row, from_=lo, to=hi, resolution=step, orient="horizontal", showvalue=False, length=170, bg=PANEL, fg=TXT,
                          troughcolor="#2a2540", highlightthickness=0, bd=0, activebackground=ACC)
            sc.set(c[key])
            sc.pack(side="left")
            val.pack(side="left", padx=6)

            def changed(v):
                c[key] = int(float(v))
                val.config(text=f"{c[key]}%")
                if not rebuild:     # o tamanho só é aplicado ao soltar (reconstruir a janela a cada pixel pesa)
                    self.apply_settings()
            sc.config(command=changed)
            if rebuild:
                sc.bind("<ButtonRelease-1>", lambda e: self.apply_settings(rebuild=True))

        def check(label, key):
            var = tk.BooleanVar(value=bool(c[key]))

            def changed():
                c[key] = var.get()
                self.apply_settings()
            tk.Checkbutton(w, text=label, variable=var, command=changed, bg=PANEL, fg=TXT, selectcolor=BTN, activebackground=PANEL,
                           activeforeground=TXT, font=FONT, anchor="w").pack(fill="x", **pad)

        def choice(label, key, options):
            row = tk.Frame(w, bg=PANEL)
            row.pack(fill="x", **pad)
            tk.Label(row, text=label, bg=PANEL, fg=TXT, font=FONT, width=46, anchor="w").pack(side="left")
            names = {v: n for n, v in options}
            var = tk.StringVar(value=names.get(c[key], options[0][0]))
            m = tk.OptionMenu(row, var, *[n for n, _ in options])
            m.config(bg=BTN, fg=TXT, activebackground=BTN_HOT, activeforeground=TXT, relief="flat", highlightthickness=1,
                     highlightbackground=BORDER, font=FONT, width=12)
            m["menu"].config(bg=BTN, fg=TXT, font=FONT)
            m.pack(side="right")

            def changed(*_):
                c[key] = dict(options)[var.get()]
                self.apply_settings()
            var.trace_add("write", changed)

        def spin(label, get, setter, lo, hi):
            row = tk.Frame(w, bg=PANEL)
            row.pack(fill="x", **pad)
            tk.Label(row, text=label, bg=PANEL, fg=TXT, font=FONT, width=46, anchor="w").pack(side="left")
            var = tk.StringVar(value=str(get()))
            tk.Spinbox(row, from_=lo, to=hi, textvariable=var, width=5, bg="#161830", fg=TXT, buttonbackground=BTN,
                       relief="flat", insertbackground=TXT, font=FONT).pack(side="right")
            var.trace_add("write", lambda *_: setter(var.get()))

        section("Aparência")
        slider("Tamanho do programa", "ui_scale", 60, 160, 5, rebuild=True)
        slider("Transparência", "opacity", 35, 100, 5)
        check("Janela sempre por cima do jogo", "topmost")
        check("Mostrar a vida do boss selecionado", "show_live")
        check("Esconder o programa de prints e gravações", "hide_from_capture")
        section("Teclas (segure sobre o alvo)")
        keys = [("Shift", "shift"), ("Ctrl", "ctrl"), ("Alt", "alt"), ("Desligado", "off")]
        choice("Ver drops de um boss do programa", "drops_key", keys)
        choice("Ver info de um item do jogo (mouse sobre o item)", "item_key", keys)
        choice("Idioma da descrição do item", "info_lang", [("Português", "pt"), ("English", "en")])
        choice("Mostrar/esconder a janelinha", "toggle_key", [("Insert", "insert"), ("Home", "home"), ("End", "end"), ("Pause", "pause"),
                                                              ("F8", "f8"), ("F9", "f9"), ("F10", "f10"), ("F11", "f11"), ("F12", "f12"),
                                                              ("Só pela bandeja", "off")])
        check("Abrir já escondido na bandeja do relógio", "start_hidden")
        section("Timer e avisos")
        check("Som quando o boss nasce", "sound")

        def set_near(v):
            if v.isdigit():
                c["near_seconds"] = max(5, min(900, int(v)))
                self.save_cfg()
        spin("Avisar “quase” (âmbar) faltando (segundos)", lambda: c["near_seconds"], set_near, 5, 900)
        tk.Label(w, text="Começar o timer quando a barra do boss chegar a (%), conforme a vida dele:", bg=PANEL, fg=MUT,
                 font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=12, pady=(6, 0))
        for idx, (hp, _) in enumerate(c["trigger_points"]):
            def getter(i=idx):
                return round(c["trigger_points"][i][1] * 100)

            def setter(v, i=idx):
                if v.isdigit() and 1 <= int(v) <= 100:
                    c["trigger_points"][i][1] = int(v) / 100
                    self.save_cfg()
            spin(f"Boss com até {hp:,} de vida".replace(",", "."), getter, setter, 1, 100)
        row = tk.Frame(w, bg=PANEL)
        row.pack(fill="x", padx=12, pady=(10, 10))
        self.btn(row, "Testar som", lambda: threading.Thread(target=self.beep, daemon=True).start()).pack(side="left", padx=2)
        self.btn(row, "Abrir pasta dos dados", lambda: __import__("os").startfile(str(core.USER))).pack(side="left", padx=2)
        self.btn(row, "Restaurar padrões", self.reset_settings, fg=WARN).pack(side="left", padx=2)
        self.btn(row, "Fechar", w.destroy, bold=True).pack(side="right", padx=2)
        self.btn(row, "Sair do programa", self.quit_app, fg="#ff9b9b").pack(side="right", padx=2)

    def reset_settings(self):
        keep = {"room", "client_id", "pos", "window_title", "map_roi", "boss_roi", "bar_full_frac"}
        for k, v in app.DEFAULTS.items():
            if k not in keep:
                self.cfg[k] = json.loads(json.dumps(v))
        self.apply_settings(rebuild=True)
        if self.settings is not None:
            self.settings.destroy()
            self.settings = None
        self.say("Configurações restauradas para o padrão.")

    # ---------- laço ----------
    def tick(self):
        now = time.time()
        self.update_masks()
        self.clock.config(text=time.strftime("%H:%M"))
        snap = self.timers.snapshot()
        sig = [(t["key"], t["state"], t["respawn_at"] > now, t.get("src")) for t in snap]
        if sig != self.row_sig:
            self.row_sig = sig
            self.build_rows(snap)
        self.paint_rows(snap, now)
        if snap:
            self.empty.pack_forget()
        else:
            self.empty.config(text="Nenhum chefe na lista. Selecione um chefe no jogo ou use “+ Chefe”. Shift sobre um chefe mostra os drops.")
            self.empty.pack(fill="x", pady=2)
        if self.cfg["room"] and not self.code():
            self.cfg["room"] = ""
            self.save_cfg()
            self.say("O grupo expirou (os grupos duram 24 horas). Crie um novo e mande o código de novo.", 8000)
        pn = self.scanner.panel if self.cfg["show_live"] else None
        if pn:
            b = self.scanner._boss(pn["name"], pn["map"]) if pn["name"] else None
            gat = self.scanner.trigger_ratio(b.get("hp", 0)) if b else None
            self.live_lab.config(text=f"◉ {(pn['name'] or 'chefe ?').title()}   vida {pn['ratio']:.0%}"
                                      + (f"   timer em {gat:.0%}" if gat is not None else "")
                                      + ("   ✔ contando" if pn["fired"] else ""))
            self.live_fill.place(relwidth=pn["ratio"])
            self.live_fill.config(bg=OK if pn["fired"] else ACC)
            if not self.live_frame_visible:
                self.live.pack(fill="x", pady=(0, 2), before=self.rows_frame)
                self.live_frame_visible = True
        elif self.live_frame_visible:
            self.live.pack_forget()
            self.live_frame_visible = False
        code = self.code()
        if code:
            st = self.recv.status or "conectando"
            ok = self.pub.status == "grupo ok" and st == "recebendo"
            self.group_btn.config(text=f"● Grupo {code[:4]}…" if ok else f"⚠ Grupo {code[:4]}… ({st if st != 'recebendo' else self.pub.status})",
                                  fg=OK if ok else WARN)
        else:
            self.group_btn.config(text="Entrar / criar grupo", fg=WARN)
        self.root.after(500, self.tick)

    def run(self):
        self.root.mainloop()
