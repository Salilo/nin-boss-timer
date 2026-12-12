"""Janela do Nin Hub Overlay (overlay sobre o jogo). Visual no estilo do Leaf Overlay: painéis escuros, destaque roxo,
verde = nasceu, âmbar = quase, barra de progresso em cada timer. O fundo da janela é transparente e deixa o clique
passar para o jogo; só os painéis e botões pegam o mouse."""
import json
import queue
import threading
import time
import tkinter as tk

from bosstimer import app, core, dock, items, oremap, room, shop, shopui
from bosstimer.roundui import RFrame, RBtn, fit_all

KEY = "#010203"                      # cor "furada": transparente e não pega clique
# mesma paleta do overlay do mapa-múndi: vidro escuro, acento dourado, cantos arredondados
BG, PANEL, CARD2, BOX = "#101014", "#17171c", "#202027", "#09090c"
BORDER, ACC, GOLD_LT = "#4a3d24", "#e8b04a", "#ffd58a"
OK, WARN, MEU = "#5fd39a", "#ffc872", "#6fb6ff"
TXT, MUT = "#f3f1ee", "#9a9aa5"
BTN, BTN_HOT = "#202027", "#3a2f17"
FONT = ("Segoe UI", 9)
MONO = ("Consolas", 13, "bold")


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
        self.shop_mode, self.shop_items, self.shop_owner, self.shop_map, self.shop_last = "", [], "", None, None
        self.shop_q = queue.Queue()   # resultados das chamadas ao site (feitas em thread) para o laço do tk
        self.shopw = shop.ShopWatcher(cfg, self.index, lambda: bool(self.cfg.get("shop_token")) and shop.reading_on(self.cfg), lambda: self.shop_mode == "collect", app.log)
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
        r.title("Nin Hub Overlay")
        r.overrideredirect(True)
        r.attributes("-topmost", cfg["topmost"], "-alpha", cfg["opacity"] / 100, "-transparentcolor", KEY)
        r.configure(bg=KEY)
        r.geometry(cfg.get("pos", "+40+200"))
        self.shell = RFrame(r, fill=BG, outline=BORDER, radius=14, bg=KEY, autowidth=True)
        self.shell.pack(padx=4, pady=4)
        self.box = tk.Frame(self.shell.inner, bg=BG)
        self.box.pack(padx=8, pady=8)
        tk.Frame(self.box, bg=BG, height=1, width=self.px(380)).pack()   # largura mínima (cabe a barra de cima inteira)
        self.build_top()
        self.panels = {}
        self.build_opacity()
        self.build_group()
        self.build_shop()
        self.build_list()
        self.live_card = self.panel_frame()
        self.live = self.live_card.inner
        self.live_lab = tk.Label(self.live, text="", bg=PANEL, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), anchor="w")
        self.live_lab.pack(fill="x", padx=8, pady=(6, 4))
        self.live_bar = tk.Frame(self.live, bg="#26262d", height=8)
        self.live_bar.pack(fill="x", padx=8, pady=(0, 8))
        self.live_fill = tk.Frame(self.live_bar, bg=ACC, height=8)
        self.live_fill.place(x=0, y=0, relheight=1, relwidth=0)
        self.live_frame_visible = False
        self.shop_bar = tk.Frame(self.box, bg=BG)   # só aparece com uma loja aberta no jogo
        self.shop_btn = self.btn(self.shop_bar, "Registrar loja", self.start_register, fg=OK, accent=True)
        self.shop_btn_on = False
        self.shop_bar_lab = tk.Label(self.shop_bar, text="", bg=BG, fg=MUT, font=("Segoe UI", 8))
        self.shop_bar_lab.pack(side="left", padx=4)
        self.shop_bar_on = False
        self.rows_frame = tk.Frame(self.box, bg=BG)
        self.rows_frame.pack(fill="x")
        self.empty = tk.Label(self.box, text="", bg=PANEL, fg=MUT, font=("Segoe UI", 8), padx=8, pady=4,
                              highlightthickness=1, highlightbackground=BORDER)
        self.toast = tk.Label(self.box, text="", bg=PANEL, fg="#d9d2ff", font=("Segoe UI", 8), padx=8, pady=4,
                              highlightthickness=1, highlightbackground=BORDER, wraplength=300, justify="left")
        self._toast_job = None
        r.update_idletasks()
        self.pub.start()
        self.recv.start()
        self.watch.start()
        self.shopw.start()
        self.scanner.start()
        self.hidden = False
        self.cmds = queue.Queue()
        self.toggle_was_down = False
        self.ore_was_down = False
        self.oremap = oremap.OreMap(self.root, cfg, lambda: self.cfg["window_title"])
        self.dock = dock.Dock(self.root, cfg, lambda: self.cfg["window_title"], self.oremap)
        self.dock.overlay = self   # as configurações do mapa-múndi também controlam a janelinha de bosses
        if cfg.get("oremap_auto", True):
            self.oremap.toggle()   # o overlay do mapa-múndi fica sempre ligado: só aparece com o mapa aberto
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
        """Cartão arredondado (devolve o RFrame; o conteúdo vai em .inner)."""
        return RFrame(self.box, fill=PANEL, outline=BORDER, radius=14, padx=4, pady=4)

    def btn(self, parent, text, cmd, fg=TXT, width=None, bold=False, icon=False, size=26, accent=False):
        return RBtn(parent, text, cmd, fg=fg, normal=BTN, hot=BTN_HOT, outline=ACC if accent else BORDER, icon=icon, size=size, radius=12,
                    padx=8, pady=1, font=("Segoe UI", 8, "bold" if bold or accent else "normal"))

    def build_top(self):
        top = self.top_bar = tk.Frame(self.box, bg=BG)
        top.pack(fill="x", pady=(0, 5))
        tk.Frame(top, bg=ACC, width=3, height=16).pack(side="left", padx=(2, 6))
        self.clock = tk.Label(top, text="--:--", bg=BG, fg=GOLD_LT, font=("Consolas", 12, "bold"))
        self.clock.pack(side="left")
        grip = tk.Label(top, text="⋮⋮", bg=BG, fg=MUT, cursor="fleur", font=("Segoe UI", 10, "bold"))
        grip.pack(side="left", padx=(8, 2))
        grip.bind("<ButtonPress-1>", self._drag_start)
        grip.bind("<B1-Motion>", self._drag)
        grip.bind("<ButtonRelease-1>", self._drag_end)
        self.group_btn = tk.Button(top, text="Grupo", command=lambda: self.toggle("group"), relief="flat", bd=0, bg=BG,
                                   fg=WARN, anchor="w", cursor="hand2", font=("Segoe UI", 8, "bold"), activebackground=BG)
        self.group_btn.pack(side="left", fill="x", expand=True, padx=2)
        self.btn(top, "＋ Chefe", lambda: self.toggle("list"), fg=GOLD_LT, accent=True).pack(side="left", padx=2)
        self.btn(top, "🏪", lambda: self.toggle("shop"), icon=True, fg=GOLD_LT).pack(side="left", padx=2)
        self.btn(top, "⚙", self.open_settings, icon=True, fg=GOLD_LT).pack(side="left", padx=2)
        self.sound_btn = self.btn(top, "🔔", self.toggle_sound, icon=True, fg=GOLD_LT)
        self.sound_btn.pack(side="left", padx=3)
        self.btn(top, "◐", lambda: self.toggle("opac"), icon=True, fg=GOLD_LT).pack(side="left", padx=2)
        self.btn(top, "▁", self.hide_to_tray, icon=True, fg=MUT).pack(side="left", padx=(3, 0))   # minimizar: volta pelo botão ao lado do recarregar, no mapa-múndi
        self.sound_btn.config(text="🔔" if self.cfg["sound"] else "🔕")

    def build_opacity(self):
        pf = self.panel_frame()
        self.panels["opac"] = pf
        f = pf.inner
        tk.Label(f, text="Transparência", bg=PANEL, fg=MUT, font=FONT).pack(side="left", padx=6, pady=5)
        s = tk.Scale(f, from_=35, to=100, orient="horizontal", showvalue=False, length=150, bg=PANEL, fg=TXT,
                     troughcolor="#26262d", highlightthickness=0, bd=0, activebackground=ACC, command=self.set_opacity)
        s.set(self.cfg["opacity"])
        s.pack(side="left", padx=6)

    def build_group(self):
        pf = self.panel_frame()
        self.panels["group"] = pf
        f = pf.inner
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

    def build_shop(self):
        pf = self.panel_frame()
        self.panels["shop"] = pf
        self.shop_ignored = set()   # leituras dispensadas com ✕ (ou já resolvidas): não voltam enquanto a loja estiver aberta
        self.shop_pos, self.shop_mini, self.shop_manual = None, None, False   # shop_manual: ponto marcado à mão (o minimapa só sugere)
        self.ui = shopui.ShopUI(self, pf.inner, item_icon)
        self.shop_info, self.shop_diag = self.ui.info, self.ui.diag
        self.shop_set("", None)

    # ---------- lojas móveis ----------
    def shop_set(self, mode, text=""):
        """mode: "" (conta), "collect" (lendo itens) ou "confirm" (resumo). text: mensagem mostrada abaixo."""
        self.shop_mode = mode
        if getattr(self, "dock", None):
            self.dock.refresh_account()
        if mode == "confirm":
            self.shop_map_var.set(shop.ALLOWED_MAPS.get(self.shop_map, ""))
        self.ui.render(note=text or "")

    def shop_job(self, fn, done):
        """Roda fn() numa thread (rede) e entrega done(resultado, erro) no laço do tk."""
        def run():
            try:
                res, err = fn(), None
            except shop.ShopError as e:
                res, err = None, str(e)
            except Exception as e:
                res, err = None, f"Erro inesperado ({e.__class__.__name__})."
            self.shop_q.put(lambda: done(res, err))
        threading.Thread(target=run, daemon=True).start()

    def connect_account(self):
        from tkinter import simpledialog
        v = simpledialog.askstring("Conectar conta", "Código de 8 caracteres de Meu perfil > Overlay no site:", parent=self.root)
        if not v:
            return
        self.shop_info.config(text="Conectando…")

        def done(tok, err):
            if err:
                self.shop_info.config(text=err)
                return
            self.cfg["shop_token"] = tok
            self.save_cfg()
            self.shop_set("", None)
            self.say("Conta conectada.")
        self.shop_job(lambda: shop.claim_code(v, self.cfg["client_id"]), done)

    def disconnect_account(self):
        self.cfg["shop_token"] = ""
        self.save_cfg()
        self.shop_set("", None)
        self.say("Conta desconectada deste computador.")

    def start_register(self):
        det = self.shopw.detected
        if not shop.reading_on(self.cfg):
            self.say("A leitura de lojas está desligada nas Configurações.")
            return
        if not det:
            self.say("Nenhuma loja aberta no jogo.")
            return
        mp = self.read_map_now()
        mid = shop.resolve_map(mp)   # None: o usuário escolhe o mapa na confirmação (só valem os 6 permitidos)
        owner = det[0]
        if not owner or not self.shopw.owner_sure:   # leitura incerta: mostra o nome lido num campo editável
            owner = self.ask_owner(owner)
            if not owner:
                return
        self.shop_owner, self.shop_map, self.shop_items, self.shop_last = owner, mid, [], None
        self.shop_manual, self.shop_pos = False, None
        self.shop_ignored.clear()
        if self.open_panel != "shop":
            self.toggle("shop")
        self.shop_set("collect")
        self.shop_refresh()

    def read_map_now(self):
        """Mapa lido na hora do registro (a janela da loja aberta não atrapalha: o nome fica no canto esquerdo)."""
        try:
            frame = core.grab_client(core.find_window(self.cfg["window_title"]))
            if frame is not None:
                self.shop_mini = core.crop_rel(frame, self.cfg.get("minimap_roi") or shop.MINIMAP_ROI)   # posição: casada com o mapa depois
                self.shop_mini.save(core.USER / "debug_minimapa.png")
                name, _ = self.scanner.reader.read(frame, self.cfg["map_roi"])
                if shop.resolve_map(name):
                    return name
        except Exception:
            pass
        return self.scanner.map_name or ""

    def shop_locate(self):
        """Estima a posição da loja pelo minimapa (jogador no centro = carrinho da loja) no mapa escolhido, numa thread."""
        if self.shop_manual:
            return
        mid = shop.MAP_IDS.get(self.shop_map_var.get().strip().lower()) or self.shop_map
        mini = getattr(self, "shop_mini", None)
        if mini is None or mid not in shop.ALLOWED_MAPS:
            self.shop_pos = None
            return
        self.shop_pos = "calc"

        def done(res, err):
            if self.shop_manual:
                return
            self.shop_pos = res if res and res[2] >= shop.MIN_SCORE else None
            app.log(f"posição pelo minimapa (mapa {mid}): {res and tuple(round(v, 3) for v in res)}{' erro: ' + err if err else ''}")
            self.shop_refresh()
        self.shop_job(lambda: shop.locate_minimap(mini, mid, debug=core.USER / "debug_minimapa_match.png"), done)

    def ask_owner(self, guess=""):
        from tkinter import simpledialog
        v = (simpledialog.askstring("Dono da loja", ("Li o dono como “" + guess + "”. Confira e corrija se preciso:") if guess else
                                    "Não consegui ler o dono no título (“Fulano's … Store”). Digite o nome:",
                                    initialvalue=guess or self.cfg.get("shop_last_owner", ""), parent=self.root) or "").strip()
        if not (2 <= len(v) <= 24):
            return ""
        self.cfg["shop_last_owner"] = v
        self.save_cfg()
        self.shopw.owner, self.shopw.owner_sure = v, True
        return v

    def shop_fix_owner(self):
        v = self.ask_owner(self.shop_owner)
        if v:
            self.shop_owner = v
            self.shop_refresh()

    def shop_refresh(self, note=""):
        if self.shop_mode in ("collect", "confirm"):
            self.ui.render(note=note)

    def shop_poll(self):
        """A cada tick: resultados de rede, leitura do painel do item e botão Registrar."""
        while True:
            try:
                self.shop_q.get_nowait()()
            except queue.Empty:
                break
        det = self.shopw.detected if self.cfg.get("shop_token") and shop.reading_on(self.cfg) else None
        self.shop_diag.config(text=f"Detecção: {self.shopw.reason}" + (chr(10) + f"Último texto lido do título: “{self.shopw.last_text}”" if self.shopw.last_text else ""))
        self.shop_float(det)
        on = bool(self.cfg.get("shop_token")) and shop.reading_on(self.cfg)
        if on and not self.shop_bar_on:
            self.shop_bar.pack(fill="x", pady=(0, 4), before=self.rows_frame)   # selo de status: sempre visível com a conta conectada
            self.shop_bar_on = True
        elif not on and self.shop_bar_on:
            self.shop_bar.pack_forget()
            self.shop_bar_on = False
        if det and not self.shop_btn_on:
            self.shop_btn.pack(side="left", padx=2, before=self.shop_bar_lab)
            self.shop_btn_on = True
        elif not det and self.shop_btn_on and not self.shop_mode:
            self.shop_btn.pack_forget()
            self.shop_btn_on = False
        self.shop_bar_lab.config(text=(f"Loja: detectada ({det[0] or 'dono ?'})" if det else "Loja: procurando…") if on else "",
                                 fg=OK if det else MUT)
        if self.shop_mode == "collect":
            p = self.shopw.panel
            sig = (p["name"], p["price"], p["stock"]) if p else None
            if p and shop.read_key(p) in self.shop_ignored:
                sig = None
            if det is None and self.shopw.detected is None:
                self.shop_ignored.clear()   # a janela da loja fechou: o que foi dispensado volta a valer
            if sig and sig != self.shop_last:
                self.shop_last = sig
                if shop.add_item(self.shop_items, p):
                    self.shop_refresh(f"Lido: {p['name']} — {p['price']} Ryo, estoque {p['stock']}")
                else:
                    shop.add_unmatched(self.shop_items, p)
                    self.shop_refresh(f"Não reconheci “{p['name']}”: toque em “escolher…” (âmbar) para casar o item, ou ✕ para tirar.")

    def shop_float(self, det):
        """Botão "Registrar loja" flutuante sobre a janela do jogo, logo acima do painel do item (acompanha a janela da loja)."""
        show = bool(det) and not self.shop_mode and not self.hidden and self.shopw.anchor
        w = getattr(self, "shop_fl", None)
        if not show:
            if w is not None:
                w.withdraw()
            return
        if w is None:
            w = self.shop_fl = tk.Toplevel(self.root)
            w.overrideredirect(True)
            w.attributes("-topmost", True)
            tk.Button(w, text="🏪  Registrar loja", command=self.start_register, bg="#2e8b57", fg="white", activebackground="#3aa66a",
                      activeforeground="white", relief="flat", bd=0, cursor="hand2", font=("Segoe UI", 14, "bold"), padx=20, pady=10, highlightthickness=2, highlightbackground="#ffffff").pack()
        w.update_idletasks()
        x, y = self.shopw.anchor
        w.geometry(f"+{int(x - w.winfo_reqwidth())}+{int(y - w.winfo_reqheight() - 8)}")
        w.deiconify()

    def shop_finish(self):
        if not self.shop_items:
            self.say("Nenhum item lido ainda.")
            return
        self.shop_set("confirm")
        self.shop_locate()
        self.shop_refresh()

    def shop_pick_point(self):
        """Painel com o mapa da loja: clique para pôr o ponteiro (clique de novo para mover) e "Salvar ponto"."""
        mid = shop.MAP_IDS.get(self.shop_map_var.get().strip().lower())
        if mid not in shop.ALLOWED_MAPS:
            self.shop_info.config(text="Escolha o mapa da loja na lista antes de marcar o ponto.")
            return
        try:
            from PIL import Image, ImageTk
            from bosstimer import oremap
            im = Image.open(oremap._fetch_file(f"mundo/mapas/{mid}.webp")).convert("RGBA")
        except Exception as e:
            self.shop_info.config(text=f"Não consegui carregar o mapa ({e.__class__.__name__}). Use o botão do site depois de enviar.")
            return
        bg = Image.new("RGBA", im.size, (16, 16, 20, 255))
        bg.alpha_composite(im)
        sc = min(1.0, (self.root.winfo_screenheight() - 170) / bg.height, (self.root.winfo_screenwidth() - 80) / bg.width)
        W, H = int(bg.width * sc), int(bg.height * sc)
        photo = ImageTk.PhotoImage(bg.convert("RGB").resize((W, H), Image.LANCZOS))
        win = tk.Toplevel(self.root)
        win.title("Marcar a loja no mapa")
        win.attributes("-topmost", True)
        win.configure(bg=BG)
        sug = self.shop_pos if isinstance(self.shop_pos, tuple) else None
        pt = {"xy": (sug[0], sug[1]) if sug else None, "sug": bool(sug) and not self.shop_manual}
        lab = tk.Label(win, text="", bg=BG, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), anchor="w")
        lab.pack(fill="x", padx=8, pady=(6, 2))
        cv = tk.Canvas(win, width=W, height=H, highlightthickness=0, bd=0, cursor="crosshair")
        cv.pack(padx=8)
        cv.create_image(0, 0, image=photo, anchor="nw")
        cv.photo = photo

        def draw():
            cv.delete("ptr")
            if pt["xy"]:
                x, y = pt["xy"][0] * W, pt["xy"][1] * H
                col = "#ffd400" if pt["sug"] else "#ff2d2d"
                cv.create_oval(x - 9, y - 9, x + 9, y + 9, outline="#000000", width=4, tags="ptr")
                cv.create_oval(x - 9, y - 9, x + 9, y + 9, outline=col, width=2, tags="ptr")
                cv.create_line(x - 15, y, x + 15, y, fill=col, width=2, tags="ptr")
                cv.create_line(x, y - 15, x, y + 15, fill=col, width=2, tags="ptr")
            lab.config(text=("Sugestão do minimapa (amarelo): clique para ajustar." if pt["sug"] else
                             "Ponto marcado (vermelho). Clique de novo para mover." if pt["xy"] else "Clique no mapa onde fica a loja."))
            save.config(state="normal" if pt["xy"] else "disabled")

        def click(e):
            pt["xy"] = (min(1.0, max(0.0, e.x / W)), min(1.0, max(0.0, e.y / H)))
            pt["sug"] = False
            draw()

        def do_save():
            if pt["xy"]:
                self.shop_pos, self.shop_manual = (pt["xy"][0], pt["xy"][1], 1.0), True
                self.shop_refresh()
            win.destroy()
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=8, pady=6)
        save = tk.Button(row, text="Salvar ponto", command=do_save, bg="#2e8b57", fg="white", relief="flat", font=("Segoe UI", 11, "bold"), padx=14, pady=4)
        save.pack(side="left")
        tk.Button(row, text="Cancelar", command=win.destroy, bg=CARD2, fg=TXT, relief="flat", padx=10, pady=4).pack(side="left", padx=6)
        cv.bind("<Button-1>", click)
        draw()

    def shop_cancel(self):
        self.shop_items, self.shop_last = [], None
        self.shop_ignored.clear()
        self.shop_set("", None)

    def shop_send(self):
        if not shop.reading_on(self.cfg):
            self.shop_info.config(text="A leitura de lojas está desligada nas Configurações: nada foi enviado.")
            return
        if any(x["game_item_id"] is None for x in self.shop_items):
            self.shop_info.config(text="Há itens em âmbar sem casar: use “escolher…” ou ✕ antes de enviar.")
            return
        mid = shop.MAP_IDS.get(self.shop_map_var.get().strip().lower())
        if mid not in shop.ALLOWED_MAPS:
            self.shop_info.config(text="Escolha o mapa da loja na lista (Leaf, Mist, Sand, Takumi, Asoki ou Northern Asoki) antes de enviar.")
            return
        self.shop_map = mid
        tok, owner, its = self.cfg.get("shop_token"), self.shop_owner, shop.payload_items(self.shop_items)
        self.shop_info.config(text="Enviando…")

        def done(res, err):
            if err:
                self.shop_info.config(text=err + "\n(Os itens lidos continuam aqui: use Voltar ou tente de novo.)")
                return
            msg = res[1]
            self.shop_items, self.shop_last = [], None
            self.shop_set("", msg)
            self.say(msg, 7000)
        sp = self.shop_pos if self.shop_manual and isinstance(self.shop_pos, tuple) else None   # só vale o ponto marcado à mão
        self.shop_job(lambda: shop.report_shop(tok, owner, mid, its, sp and sp[0], sp and sp[1], enabled=shop.reading_on(self.cfg)), done)

    def build_list(self):
        pf = self.panel_frame()
        self.panels["list"] = pf
        f = pf.inner
        self.search = tk.StringVar()
        e = tk.Entry(f, textvariable=self.search, bg=CARD2, fg=TXT, insertbackground=TXT, relief="flat", font=FONT,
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
        self.panels[name].pack(fill="x", pady=(0, 4), after=self.top_bar)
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
            card = RFrame(self.rows_frame, fill=PANEL, outline=BORDER, radius=12, padx=4, pady=4)
            card.boss_id = t["boss_id"]
            card.pack(fill="x", pady=2)
            ci = card.inner
            box = self.px(36)
            ico = RFrame(ci, fill=BOX, outline=MEU if mine else BORDER, radius=10, fixed=(box, box))
            ico.pack(side="left", padx=(0, 7))
            tk.Label(ico.inner, image=icon(t["boss_id"], self.px(28)), bg=BOX, bd=0).pack(expand=True)
            names = tk.Frame(ci, bg=PANEL)
            names.pack(side="left", fill="x", expand=True)
            tk.Label(names, text=t["name"], bg=PANEL, fg=TXT, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(names, text=t["map"] or "mapa desconhecido", bg=PANEL, fg=MUT, font=("Segoe UI", 8), anchor="w").pack(fill="x")
            track = tk.Frame(names, bg="#26262d", height=4)
            track.pack(fill="x", pady=(3, 0))
            fill = tk.Frame(track, bg=ACC, height=4)
            fill.place(x=0, y=0, relheight=1, relwidth=0)
            right = tk.Frame(ci, bg=PANEL)
            right.pack(side="left", padx=(6, 5))
            state_lab = tk.Label(right, text="", bg=PANEL, fg=MUT, font=("Segoe UI", 7, "bold"), anchor="e")
            state_lab.pack(anchor="e")
            time_lab = tk.Label(right, text="", bg=PANEL, fg=TXT, font=MONO, width=6, anchor="e")
            time_lab.pack(anchor="e")
            acts = tk.Frame(ci, bg=PANEL)
            acts.pack(side="left")
            running = t["state"] == "running" and t["respawn_at"] > time.time()
            if running:
                self.btn(acts, "II", lambda k=k: self._act(self.timers.pause, k), icon=True, size=22, fg=GOLD_LT).pack(pady=(0, 2))
            else:
                self.btn(acts, "▶", lambda k=k: self._act(self.timers.play, k), icon=True, size=22, fg=OK).pack(pady=(0, 2))
            self.btn(acts, "✕", lambda k=k: self._act(self.timers.remove, k), icon=True, size=22, fg="#ff9b9b").pack()
            self.rows[k] = {"card": card, "time": time_lab, "state": state_lab, "fill": fill, "mine": mine, "out": None}
        fit_all(self.shell)

    def _outline(self, w, color):
        if w["out"] != color:   # só redesenha quando a cor muda
            w["out"] = color
            w["card"].recolor(outline=color)

    def paint_rows(self, snap, now):
        for t in snap:
            w = self.rows.get(t["key"])
            if not w:
                continue
            base = MEU if w["mine"] else ACC
            if t["state"] == "seen":
                w["state"].config(text="AVISTADO", fg=WARN)
                w["time"].config(text="—", fg=WARN, font=MONO)
                w["fill"].place(relwidth=0)
                self._outline(w, BORDER)
            elif t["state"] == "paused":
                w["state"].config(text="PAUSADO", fg=MUT)
                w["time"].config(text=hhmmss(t["remaining"]), fg=MUT, font=MONO)
                tot = t.get("respawn_s") or 1
                w["fill"].place(relwidth=max(0, min(1, 1 - t["remaining"] / tot))); w["fill"].config(bg=MUT)
                self._outline(w, BORDER)
            else:
                left = t["respawn_at"] - now
                tot = t.get("respawn_s") or max(1, t["respawn_at"] - t["died_at"])
                if left <= 0:
                    on = int(now * 2) % 2 == 0
                    w["state"].config(text="NASCEU", fg=OK)
                    w["time"].config(text="00:00", fg=OK, font=MONO)
                    w["fill"].place(relwidth=1); w["fill"].config(bg=OK)
                    self._outline(w, OK if on else BORDER)
                    k = (t["key"], t["respawn_at"])
                    if k not in self.alerted:
                        self.alerted.add(k)
                        threading.Thread(target=self.beep, daemon=True).start()
                else:
                    near = left <= self.cfg['near_seconds']
                    w["state"].config(text="QUASE" if near else "FALTAM", fg=WARN if near else MUT)
                    w["time"].config(text=hhmmss(left), fg=WARN if near else TXT, font=MONO)
                    w["fill"].place(relwidth=max(0, min(1, 1 - left / tot))); w["fill"].config(bg=WARN if near else base)
                    self._outline(w, WARN if near else BORDER)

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
            self.tray = pystray.Icon("NinHubOverlay", img, "Nin Hub Overlay", menu)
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
            ovk = self.TOGGLE_KEYS.get(self.cfg.get("oremap_key", "f9"))
            odown = bool(ovk and core.user32.GetAsyncKeyState(ovk) & 0x8000)
            if odown and not self.ore_was_down:
                on = self.oremap.toggle()
                self.say("Minérios no mapa-múndi: " + ("ligado — abra o mapa (" + self.oremap.status + ")" if on else "desligado"), 4000)
            self.ore_was_down = odown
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
        self.sound_btn.config(text="🔔" if c["sound"] else "🔕")
        if rebuild:
            self.sc = max(0.5, c["ui_scale"] / 100)
            self.root.tk.call("tk", "scaling", self.base_scaling * self.sc)
            self.canvas.config(height=self.px(270), width=self.px(330))
            self.row_sig = None
            self.fill_list()
        self.save_cfg()

    def open_settings(self):
        """A configuração dos bosses mora na janela de configurações do mapa-múndi (aba "Bosses")."""
        self.dock.open_settings("boss")

    def reset_settings(self):
        keep = {"room", "client_id", "pos", "window_title", "map_roi", "boss_roi", "bar_full_frac"}
        for k, v in app.DEFAULTS.items():
            if k not in keep:
                self.cfg[k] = json.loads(json.dumps(v))
        self.apply_settings(rebuild=True)
        self.say("Configurações restauradas para o padrão.")

    # ---------- laço ----------
    def tick(self):
        now = time.time()
        self.update_masks()
        self.shop_poll()
        self.clock.config(text=time.strftime("%H:%M"))
        snap = self.timers.snapshot()
        sig = [(t["key"], t["state"], t["respawn_at"] > now, t.get("src")) for t in snap]
        if sig != self.row_sig:
            self.row_sig = sig
            self.build_rows(snap)
        self.paint_rows(snap, now)
        fit_all(self.shell)   # a janela cresce/encolhe com o conteúdo (RFrame não avisa sozinho)
        try:   # a janela ficou mais larga: não deixa passar do canto direito da tela
            x, y, w = self.root.winfo_x(), self.root.winfo_y(), self.root.winfo_width()
            sw = self.root.winfo_screenwidth()
            if w > 50 and x + w > sw - 4 and not self.hidden:
                nx = max(0, sw - w - 8)
                self.root.geometry(f"+{nx}+{y}")
                self.cfg["pos"] = f"+{nx}+{y}"
                self.save_cfg()
        except Exception:
            pass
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
                self.live_card.pack(fill="x", pady=(0, 6), before=self.rows_frame)
                self.live_frame_visible = True
        elif self.live_frame_visible:
            self.live_card.pack_forget()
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
