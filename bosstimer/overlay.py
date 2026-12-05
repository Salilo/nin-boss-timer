"""Janela do Boss Timer (overlay sobre o jogo). Visual no estilo do Leaf Overlay: painéis escuros, destaque roxo,
verde = nasceu, âmbar = quase, barra de progresso em cada timer. O fundo da janela é transparente e deixa o clique
passar para o jogo; só os painéis e botões pegam o mouse."""
import json
import threading
import time
import tkinter as tk

from bosstimer import app, core, room

KEY = "#010203"                      # cor "furada": transparente e não pega clique
PANEL, BORDER = "#0a0d16", "#38336a"
ACC, OK, WARN, MEU = "#8f7bff", "#5fd39a", "#ffc872", "#6fb6ff"
TXT, MUT = "#eef1f8", "#9aa4bd"
BTN, BTN_HOT = "#1f1e3b", "#322e5c"
FONT = ("Segoe UI", 9)
MONO = ("Consolas", 14, "bold")
NEAR = 60                            # faltando menos que isto (s) o timer fica âmbar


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
        self.pub = room.Publisher(lambda: room.parse_room(self.cfg["room"]), self.timers.wire)
        self.recv = room.Receiver(lambda: room.parse_room(self.cfg["room"]), self.on_remote)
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
        r.title("Boss Timer")
        r.overrideredirect(True)
        r.attributes("-topmost", True, "-alpha", cfg["opacity"] / 100, "-transparentcolor", KEY)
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
        self.scanner.start()
        self.tick()
        self.poll_shift()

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
        self.sound_btn = self.btn(top, "🔔", self.toggle_sound)
        self.sound_btn.pack(side="left", padx=2)
        self.btn(top, "◐", lambda: self.toggle("opac")).pack(side="left", padx=2)
        self.btn(top, "✕", self.root.destroy, fg="#ff9b9b").pack(side="left", padx=(2, 4))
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
        self.canvas = tk.Canvas(wrap, bg=PANEL, height=270, width=330, highlightthickness=0, bd=0)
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
        return room.parse_room(self.cfg["room"])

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
        """Grupo novo e privado: código aleatório de 12 caracteres (o link é o segredo; não precisa de conta)."""
        import secrets
        self.cfg["room"] = "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(12))
        self.save_cfg()
        self.pub.kick.set()
        self.refresh_group()
        self.copy_text(self.cfg["room"], "Grupo criado. Código copiado: mande para os amigos.")

    def ask_room(self):
        from tkinter import simpledialog
        v = simpledialog.askstring("Entrar no grupo", "Cole o código ou o link do grupo:", parent=self.root)
        if v:
            code = room.parse_room(v)
            if 8 <= len(code) <= 24 and code.isalnum():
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
            self.group_info.config(text=f"Grupo privado · código {self.code()}\nQuem tem o código vê e edita a lista. "
                                        f"Não publique em lugar aberto.")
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
            img = tk.Label(row, image=icon(b["id"], 32), bg=PANEL)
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
            tk.Label(top, image=icon(t["boss_id"], 32), bg=PANEL).pack(side="left", padx=(0, 6))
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
                    near = left <= NEAR
                    w["time"].config(text=hhmmss(left), fg=WARN if near else TXT, font=MONO)
                    w["fill"].place(relwidth=max(0, min(1, 1 - left / tot))); w["fill"].config(bg=WARN if near else base)
                    w["card"].config(highlightbackground="#a8844a" if near else BORDER)

    # ---------- drops (Shift sobre um chefe) ----------
    def boss_under(self, x, y):
        try:
            w = self.root.winfo_containing(x, y)
        except (KeyError, tk.TclError):
            return None
        while w is not None:
            bid = getattr(w, "boss_id", None)
            if bid:
                return bid
            w = w.master
        return None

    def poll_shift(self):
        try:
            shift = bool(core.user32.GetAsyncKeyState(0x10) & 0x8000)
            x, y = self.root.winfo_pointerxy()
            bid = self.boss_under(x, y) if shift else None
            if bid:
                self.show_tip(bid, x, y)
            else:
                self.hide_tip()
        except Exception:
            self.hide_tip()
        self.root.after(80, self.poll_shift)

    def hide_tip(self):
        if self.tip is not None:
            self.tip.destroy()
            self.tip, self.tip_boss = None, None

    def show_tip(self, bid, x, y):
        if self.tip is None or self.tip_boss != bid:
            self.hide_tip()
            self.tip_boss = bid
            boss = next((b for b in self.bosses if b["id"] == bid), None)
            t = self.tip = tk.Toplevel(self.root)
            t.overrideredirect(True)
            t.attributes("-topmost", True, "-alpha", 0.97)
            f = tk.Frame(t, bg=PANEL, highlightthickness=1, highlightbackground=ACC)
            f.pack()
            head = tk.Frame(f, bg=PANEL)
            head.pack(fill="x", padx=8, pady=(6, 2))
            tk.Label(head, image=icon(bid, 32), bg=PANEL).pack(side="left", padx=(0, 6))
            tk.Label(head, text=boss["name"] if boss else "?", bg=PANEL, fg=TXT, font=("Segoe UI", 10, "bold")).pack(side="left")
            drops = self.drops.get(str(bid), [])
            tk.Label(f, text="Drops (iguais aos do site)" if drops else "Sem drops cadastrados no site", bg=PANEL, fg=MUT,
                     font=("Segoe UI", 8), anchor="w").pack(fill="x", padx=8)
            for d in sorted(drops, key=lambda d: -float(d["c"] or 0))[:16]:
                row = tk.Frame(f, bg=PANEL)
                row.pack(fill="x", padx=8, pady=1)
                tk.Label(row, image=item_icon(d["g"]) if d.get("g") else "", width=20, bg=PANEL).pack(side="left")
                name = d["n"] if len(d["n"]) <= 30 else d["n"][:29] + "…"
                tk.Label(row, text=name + (f"  x{d['q']}" if (d.get("q") or 1) > 1 else ""), bg=PANEL, fg=TXT, font=FONT,
                         anchor="w").pack(side="left", padx=6, fill="x", expand=True)
                c = float(d["c"] or 0)
                tk.Label(row, text=pct(c), bg=PANEL, fg=OK if c >= 20 else WARN if c >= 2 else MUT,
                         font=("Consolas", 9, "bold"), width=8, anchor="e").pack(side="right")
            if len(drops) > 16:
                tk.Label(f, text=f"+ {len(drops) - 16} drops menores no site", bg=PANEL, fg=MUT, font=("Segoe UI", 8)).pack(pady=(2, 0))
            tk.Frame(f, bg=PANEL, height=6).pack()
        t = self.tip
        t.update_idletasks()
        w, h = t.winfo_reqwidth(), t.winfo_reqheight()
        sw, sh = self.root.winfo_screenwidth(), self.root.winfo_screenheight()
        px = x + 20 if x + 20 + w < sw else x - w - 20
        py = y + 20 if y + 20 + h < sh else max(0, sh - h - 10)
        t.geometry(f"+{max(0, px)}+{py}")

    # ---------- laço ----------
    def tick(self):
        now = time.time()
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
        pn = self.scanner.panel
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
