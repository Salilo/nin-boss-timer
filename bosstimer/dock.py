"""Overlay acoplado ao mapa-múndi do jogo. Só lê a imagem da janela (captura de tela); nada é injetado.

- Reconhece o mapa-múndi aberto pelos botões verdes (+, −, centralizar, tela cheia) no canto da tela.
- Com o painel do mapa aberto (botões mais à esquerda), lê o título do mapa e põe, na zona preta abaixo do texto,
  os inimigos e minérios daquele mapa (dados do site).
- Embaixo da caixa de busca do jogo: busca em tudo (mobs, itens, minérios, mapas) e as camadas visíveis no mapa.
- Fechou o mapa-múndi (botões sumiram): tudo se esconde junto.
"""
import ctypes
import hashlib
import os
import threading
import time
import tkinter as tk

import cv2
import mss
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageTk

from bosstimer import atlas, core
from bosstimer.roundui import KEY, RFrame, Scroller

BG, BG2, FG, MUT = "#101014", "#1d1d23", "#f3f1ee", "#9a9aa5"   # fundo, campo, texto, texto fraco
CARD, CARD2, BOX = "#17171c", "#202027", "#09090c"       # cartão, linha/chip, quadro dos ícones
GOLD, GOLD_LT, LINE = "#e8b04a", "#ffd58a", "#4a3d24"    # acento dourado (igual à borda de mapa selecionado do jogo)
ACC = GOLD
BTN_SIZE = 28                   # botões redondos (configurações, recarregar) ao lado do X do jogo
BTN_W, BTN_H = 38, 167          # tamanho dos botões verdes no jogo
PANEL_GAP = 14                  # espaço entre os botões e o painel do mapa
SEARCH_Y = 46                   # y (px do jogo) da nossa busca, logo abaixo da caixa de busca do jogo
WS_EX_NOACTIVATE = 0x08000000


def _font(size, bold=False):
    for n in (("segoeuib.ttf" if bold else "segoeui.ttf"), "arial.ttf"):
        try:
            return ImageFont.truetype(n, size)
        except Exception:
            pass
    return ImageFont.load_default()


def _green(bgr):
    """Máscara dos pixels verdes/oliva (os botões do mapa-múndi; o fundo do mapa muda, o verde não)."""
    b, g, r = (bgr[:, :, i].astype(np.int16) for i in range(3))
    return ((g - b > 30) & (g >= r - 8) & (g > 60)).astype(np.float32)   # tolera o tom avermelhado quando o jogo pinta a tela


def tk_image(pil):
    return ImageTk.PhotoImage(pil) if pil is not None else None


def set_noactivate(win, on):
    """Janela que não rouba o foco do jogo (o teclado continua no jogo) — exceto quando o usuário clica na busca."""
    try:
        hwnd = core.user32.GetParent(win.winfo_id()) or win.winfo_id()
        ex = core.user32.GetWindowLongW(hwnd, -20)
        core.user32.SetWindowLongW(hwnd, -20, (ex | WS_EX_NOACTIVATE | 0x80) if on else ((ex & ~WS_EX_NOACTIVATE) | 0x80))
    except Exception:
        pass


class Dock:
    def __init__(self, root, cfg, title_fn, oremap):
        self.root, self.cfg, self.title_fn, self.oremap = root, cfg, title_fn, oremap
        self.atlas = atlas.Atlas()
        oremap.atlas = self.atlas
        oremap.gate = lambda: self.layout is not None
        self.layout = None        # dict(rc, W, H, bx, by, open, text_bottom) ou None quando o mapa-múndi está fechado
        self.map_title = None     # linhas do título lidas do painel
        self.cur_map = None       # mapa selecionado (dict do atlas)
        self._title_hash = None
        self._tmpl = None
        self._bgr = None
        self._mask_rects = []
        self._suppress = 0.0
        self._title_fail = 0
        self._tb_key, self._tb_lock, self._tb_prev = None, None, None
        self._hk_down = False
        self._capturing = False
        self._last_ocr = 0
        try:
            self._tmpl = _green(cv2.imread(str(core.ROOT / "data" / "mapbtn.png")))
        except Exception:
            pass
        self.show_ores = tk.BooleanVar(value=cfg.get("layer_ores", True))
        self.show_mobs = tk.BooleanVar(value=cfg.get("layer_mobs", True))
        self._imgs = []           # referências de PhotoImage vivas
        self._card_imgs = []
        self._info_key = None
        self.info_rect = None     # área da janela de informações, em px do jogo
        self._shown = False
        self._geo = {}
        self._settings_open = False
        self._wins = []

        def _cb_error(exc, val, tb):   # erros em cliques/teclas do tk iam para o nada (pythonw não tem console): vão para o log
            import traceback
            from bosstimer import app
            app.log("tk erro: " + " | ".join(traceback.format_exception(exc, val, tb)).strip())
        root.report_callback_exception = _cb_error
        self._build_windows()
        self._hotkey()
        threading.Thread(target=self._detect, daemon=True).start()
        self._ui()

    # ---------- janelas ----------
    def _window(self, radius=16):
        """Janela sem borda, com o fundo arredondado desenhado por nós e os cantos furados (transparentes de verdade)."""
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True, "-alpha", self._alpha(), "-transparentcolor", KEY)
        w.configure(bg=KEY)
        w.withdraw()
        shell = RFrame(w, fill=BG, outline=LINE, radius=radius, bg=KEY)
        shell.pack(fill="both", expand=True)
        self._wins.append(w)
        return w, shell

    def _alpha(self):
        return min(1.0, max(0.5, float(self.cfg.get("dock_alpha", 0.9))))

    def _apply_alpha(self):
        for w in self._wins:
            try:
                w.attributes("-alpha", self._alpha())
            except tk.TclError:
                pass

    def _fit_all(self, widget):
        """Recalcula a altura de todos os RFrame de dentro para fora (o tkinter não avisa quando o conteúdo de um cresce)."""
        levels = {}

        def walk(w, d):
            for c in w.winfo_children():
                if isinstance(c, RFrame):
                    levels.setdefault(d, []).append(c)
                walk(c, d + 1)
        walk(widget, 0)
        for d in sorted(levels, reverse=True):
            widget.update_idletasks()
            for rf in levels[d]:
                rf._fit()
        widget.update_idletasks()

    def _bind_all(self, widget, fn):
        """Clique em qualquer parte do bloco (inclusive nos filhos) chama fn."""
        widget.bind("<Button-1>", fn)
        for c in widget.winfo_children():
            self._bind_all(c, fn)

    def _build_windows(self):
        self._wins = []
        self.info, self.info_shell = self._window()
        self.info_body = self.info_shell.inner
        self.search, self.search_shell = self._window()
        b = self.search_shell.inner
        top = tk.Frame(b, bg=BG)
        top.pack(fill="x", padx=12, pady=(12, 4))
        self.q = tk.StringVar()
        self.field = RFrame(top, fill=CARD2, outline=LINE, radius=11, padx=12, pady=5)
        self.field.pack(fill="x")
        self.entry = tk.Entry(self.field.inner, textvariable=self.q, bg=CARD2, fg=FG, insertbackground=GOLD, relief="flat", bd=0,
                              font=("Segoe UI", 11), highlightthickness=0)
        self.entry.pack(fill="x", ipady=3)
        self._bind_all(self.field, lambda e: self.root.after(1, self._focus_entry))   # clicar em qualquer parte do campo (borda, espaço) foca a digitação
        self.entry.bind("<Button-1>", lambda e: self.root.after(1, self._focus_entry))   # nunca ligar ao FocusIn: focus_force dispara FocusIn de novo (laço infinito = travava)
        self.entry.bind("<FocusIn>", lambda e: self.field.recolor(outline=GOLD))
        self.entry.bind("<FocusOut>", lambda e: (self.field.recolor(outline=LINE), set_noactivate(self.search, True)))
        self.entry.bind("<Escape>", lambda e: self._leave_entry(clear=True))
        self.entry.bind("<Return>", lambda e: self._pick_first())
        self.q.trace_add("write", lambda *a: self._on_query())
        layers = tk.Frame(b, bg=BG)
        layers.pack(fill="x", padx=12, pady=(4, 6))
        tk.Label(layers, text="NO MAPA", bg=BG, fg=MUT, font=("Segoe UI", 8, "bold")).pack(side="left")
        for text, var, key in (("Minérios", self.show_ores, "layer_ores"), ("Monstros", self.show_mobs, "layer_mobs")):
            self._pill(layers, text, var, key)
        self.results = tk.Frame(b, bg=BG)
        self.results.pack(fill="x", padx=12, pady=(0, 12))
        self.oremap.layers = (self.show_ores, self.show_mobs)
        self._build_buttons()
        self._build_settings()

    # ---------- peças reutilizáveis ----------
    def _pill(self, parent, text, var, key):
        """Botão de camada em forma de pílula: dourado quando ligado."""
        pill = RFrame(parent, fill=CARD2, outline=LINE, radius=13, padx=11, pady=3, autowidth=True)
        pill.pack(side="left", padx=(8, 0))
        lab = tk.Label(pill.inner, text="●  " + text, font=("Segoe UI", 9), cursor="hand2", bd=0)
        lab.pack()

        def paint():
            on = var.get()
            pill.recolor(fill="#3a2f17" if on else CARD2, outline=GOLD if on else LINE)
            lab.config(fg=GOLD_LT if on else MUT)

        def click(_):
            var.set(not var.get())
            paint()
            self._layer_changed(key, var)
        self._bind_all(pill, click)
        paint()

    def _icon_box(self, parent, pil, box=36, keep=None, outline=LINE):
        """Quadro escuro arredondado com a imagem centralizada, sem deformar (a imagem já vem ajustada por proporção)."""
        f = RFrame(parent, fill=BOX, outline=outline, radius=max(6, box // 5), fixed=(box, box))
        ph = tk_image(pil)
        if keep is not None:
            keep.append(ph)
        if ph:
            tk.Label(f.inner, image=ph, bg=BOX, bd=0).pack(expand=True)
        return f

    def _tag(self, parent, text):
        t = RFrame(parent, fill="#2c2c35", radius=7, padx=7, pady=1, autowidth=True)
        tk.Label(t.inner, text=text, bg="#2c2c35", fg="#cfcfd6", font=("Segoe UI", 7, "bold")).pack()
        return t

    def _save_cfg(self):
        try:
            from bosstimer import app
            import json
            app.CONFIG.write_text(json.dumps(self.cfg, indent=1), encoding="utf-8")
        except Exception:
            pass

    def _layer_changed(self, key, var):
        self.cfg[key] = bool(var.get())
        self._save_cfg()

    def _focus_entry(self):
        set_noactivate(self.search, False)
        self.search.focus_force()
        self.entry.focus_set()

    def _leave_entry(self, clear=False):
        if clear:
            self.q.set("")
        set_noactivate(self.search, True)
        try:
            core.user32.SetForegroundWindow(core.find_window(self.title_fn()))   # devolve o teclado ao jogo
        except Exception:
            pass

    # ---------- tecla do mapa-múndi ----------
    def _map_vk(self):
        return int(self.cfg.get("map_key_vk", 0xDB))   # padrão "[" (VK_OEM_4)

    @staticmethod
    def vk_name(vk):
        try:
            buf = ctypes.create_unicode_buffer(32)
            sc = core.user32.MapVirtualKeyW(vk, 0)
            if ctypes.windll.user32.GetKeyNameTextW(sc << 16, buf, 32):
                return buf.value
        except Exception:
            pass
        return f"tecla {vk}"

    def _hotkey(self):
        """Aperta a tecla do mapa com o mapa aberto: o overlay some na hora, sem esperar o jogo fechar o mapa e a detecção confirmar."""
        try:
            gui = core.user32.GetAsyncKeyState
            if self._capturing:   # configurações: aguardando o usuário apertar a tecla nova
                for vk in range(0x08, 0xFF):
                    if vk in (0x01, 0x02, 0x04, 0x10, 0x11, 0x12, 0x5B, 0x5C) or not (gui(vk) & 0x8000):
                        continue
                    if vk == 0x1B:
                        self._capturing = False
                        self._key_btn_text.set(self.vk_name(self._map_vk()))
                        break
                    self.cfg["map_key_vk"] = vk
                    self._save_cfg()
                    self._capturing = False
                    self._key_btn_text.set(self.vk_name(vk))
                    self._hk_down = True
                    break
            else:
                down = bool(gui(self._map_vk()) & 0x8000)
                if down and not self._hk_down and core.user32.GetForegroundWindow() == core.find_window(self.title_fn()):
                    if self.layout is not None:
                        self._hide_now()
                    else:
                        self._suppress = 0.0   # abrindo o mapa: a detecção volta a valer
                self._hk_down = down
        except Exception:
            pass
        self.root.after(25, self._hotkey)

    def _hide_now(self):
        self.layout, self.cur_map = None, None
        self._suppress = time.time() + 1.5
        self._tb_key = None
        self.oremap.state = None
        for w in (self.info, self.search, self.btn_cfg, self.btn_reload, self.btn_boss, self.settings):
            w.withdraw()
        self._shown = False
        self._info_key = None
        self.info_rect = None

    # ---------- botões ao lado do X do jogo (configurações e recarregar) ----------
    def _round_button(self, glyph, command, tip):
        w = tk.Toplevel(self.root)
        w.overrideredirect(True)
        w.attributes("-topmost", True, "-alpha", self._alpha(), "-transparentcolor", KEY)
        w.configure(bg=KEY)
        w.withdraw()
        cv = tk.Canvas(w, width=BTN_SIZE, height=BTN_SIZE, bg=KEY, highlightthickness=0, cursor="hand2")
        cv.pack()
        oval = cv.create_oval(1, 1, BTN_SIZE - 2, BTN_SIZE - 2, fill=CARD, outline=GOLD, width=1)
        cv.create_text(BTN_SIZE // 2, BTN_SIZE // 2 - 1, text=glyph, fill=GOLD_LT, font=("Segoe UI Symbol", 13))
        cv.bind("<Enter>", lambda e: cv.itemconfigure(oval, fill="#3a2f17"))
        cv.bind("<Leave>", lambda e: cv.itemconfigure(oval, fill=CARD))
        cv.bind("<Button-1>", lambda e: command())
        self._wins.append(w)
        return w

    def _build_buttons(self):
        self.btn_cfg = self._round_button("⚙", self._toggle_settings, "Configurações")
        self.btn_reload = self._round_button("⟳", self.reload, "Recarregar")
        self.btn_boss = self._round_button("⏱", lambda: getattr(self, "overlay", None) and self.overlay.show_window(), "Mostrar os timers dos bosses")

    def reload(self):
        """Recarregar: apaga o que está desenhado/achado e relê o mapa que está na tela (resolve ícone preso no lugar errado)."""
        self.oremap.reload()
        self.cur_map, self._title_hash, self._info_key = None, None, None
        self.info_rect = None
        try:
            self.info.withdraw()
        except tk.TclError:
            pass

    # ---------- janela de configurações ----------
    SPEED_TEXT = {
        "fast": "Acompanha o arrasto do mapa com o mínimo de atraso. Usa mais processador enquanto você arrasta.",
        "normal": "Equilíbrio entre fluidez e consumo de processador.",
        "eco": "Lê a tela bem menos vezes: o programa fica mais leve, mas os ícones demoram um pouco para acompanhar um arrasto rápido.",
    }

    def _build_settings(self):
        self.settings, self.settings_shell = self._window()
        b = self.settings_shell.inner
        self._settings_open = False
        top = tk.Frame(b, bg=BG)
        top.pack(fill="x", padx=14, pady=(12, 0))
        head = tk.Frame(top, bg=BG)
        head.pack(fill="x")
        # conta do site (registro de lojas): no topo, visível em qualquer aba sem rolar
        acc = RFrame(top, fill=CARD2, outline=GOLD, radius=14, padx=10, pady=8)
        acc.pack(fill="x", pady=(10, 0))
        self._acc_text = tk.StringVar()
        tk.Label(acc.inner, textvariable=self._acc_text, bg=CARD2, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(acc.inner, text="Gere o código em Meu perfil > Overlay no site.", bg=CARD2, fg=MUT, font=("Segoe UI", 8),
                 anchor="w").pack(fill="x", pady=(2, 6))
        arow = tk.Frame(acc.inner, bg=CARD2)
        arow.pack(fill="x")
        self._acc_btn = RFrame(arow, fill="#3a2f17", outline=GOLD, radius=12, padx=18, pady=7, autowidth=True)
        self._acc_btn.pack(side="left")
        self._acc_btn_lab = tk.Label(self._acc_btn.inner, text="", bg="#3a2f17", fg=GOLD_LT, font=("Segoe UI", 11, "bold"), cursor="hand2")
        self._acc_btn_lab.pack()
        ovl = lambda: getattr(self, "overlay", None)
        self._bind_all(self._acc_btn, lambda e: ovl() and (ovl().disconnect_account() if self.cfg.get("shop_token") else ovl().connect_account()))
        pf = RFrame(arow, fill=CARD2, outline=LINE, radius=12, padx=12, pady=7, autowidth=True)
        pf.pack(side="left", padx=(8, 0))
        tk.Label(pf.inner, text="Abrir meu perfil no site", bg=CARD2, fg=FG, font=("Segoe UI", 9), cursor="hand2").pack()
        self._bind_all(pf, lambda e: __import__("webbrowser").open("https://nin-trade.pages.dev/#/perfil"))
        trow = tk.Frame(acc.inner, bg=CARD2)
        trow.pack(fill="x", pady=(8, 0))
        tk.Label(trow, text="Ler lojas do jogo e enviar ao site (ajudar a comunidade)", bg=CARD2, fg=FG, font=("Segoe UI", 9, "bold"),
                 anchor="w", justify="left", wraplength=210).pack(side="left")
        self._rd_pill = RFrame(trow, fill=CARD2, outline=LINE, radius=12, padx=12, pady=2, autowidth=True)
        self._rd_pill.pack(side="right")
        self._rd_lab = tk.Label(self._rd_pill.inner, text="", font=("Segoe UI", 9, "bold"), cursor="hand2", bg=CARD2)
        self._rd_lab.pack()

        def toggle_reading(_):
            from bosstimer import shop
            self.cfg["shop_reading"] = not shop.reading_on(self.cfg)
            self._save_cfg()
            self.refresh_account()
            o = ovl()
            if o:
                o.shop_set(o.shop_mode, "")
        self._bind_all(self._rd_pill, toggle_reading)
        tk.Label(acc.inner, text="Quando ligado, o overlay lê a janela da loja aberta no jogo e oferece registrá-la no site. "
                                 "Desligado: nada é lido nem enviado.", bg=CARD2, fg=MUT, font=("Segoe UI", 8), anchor="w", justify="left",
                 wraplength=300).pack(fill="x", pady=(4, 0))
        self.refresh_account()
        tabs = tk.Frame(top, bg=BG)
        tabs.pack(fill="x", pady=(10, 0))
        self._settings_sc = Scroller(b, BG)
        self._settings_sc.pack(fill="x", padx=(14, 8), pady=(0, 12))
        page_map = tk.Frame(self._settings_sc.inner, bg=BG)
        page_boss = tk.Frame(self._settings_sc.inner, bg=BG)
        wrap = page_map   # os controles do mapa-múndi vão na 1ª aba; mais abaixo `wrap` passa a ser a aba dos bosses
        self._tab_pills = {}
        x = tk.Label(head, text="✕", bg=BG, fg=MUT, cursor="hand2", font=("Segoe UI", 11))
        x.pack(side="right")
        x.bind("<Button-1>", lambda e: self._toggle_settings())
        tk.Frame(head, bg=GOLD, width=3, height=16).pack(side="left")
        tk.Label(head, text="Configurações", bg=BG, fg=GOLD_LT, font=("Segoe UI", 11, "bold")).pack(side="left", padx=8)

        def section(text):
            tk.Label(wrap, text=text, bg=BG, fg=MUT, font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x", pady=(14, 5))

        section("TECLA PARA ABRIR/FECHAR O MAPA-MÚNDI")
        krow = tk.Frame(wrap, bg=BG)
        krow.pack(fill="x")
        self._key_btn_text = tk.StringVar(value=self.vk_name(self._map_vk()))
        kb = RFrame(krow, fill=CARD2, outline=GOLD, radius=12, padx=14, pady=4, autowidth=True)
        kb.pack(side="left")
        tk.Label(kb.inner, textvariable=self._key_btn_text, bg=CARD2, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), cursor="hand2").pack()

        def start_capture(_):
            self._capturing = True
            self._key_btn_text.set("aperte a tecla… (Esc cancela)")
        self._bind_all(kb, start_capture)
        tk.Label(wrap, text="Com o mapa aberto, apertar essa tecla fecha o overlay na hora, sem esperar o jogo fechar o mapa.",
                 bg=BG, fg=MUT, font=("Segoe UI", 8), anchor="w", justify="left", wraplength=290).pack(fill="x", pady=(6, 0))

        section("VELOCIDADE DO OVERLAY NO MAPA")
        row = tk.Frame(wrap, bg=BG)
        row.pack(fill="x")
        desc = tk.Label(wrap, text="", bg=BG, fg="#cfcfd6", font=("Segoe UI", 9), anchor="w", justify="left", wraplength=290)
        pills = {}

        def select(key):
            self.cfg["oremap_speed"] = key
            self._save_cfg()
            for k, p in pills.items():
                on = k == key
                p.recolor(fill="#3a2f17" if on else CARD2, outline=GOLD if on else LINE)
                for c in p.inner.winfo_children():
                    c.configure(fg=GOLD_LT if on else MUT)
            desc.config(text=self.SPEED_TEXT[key])
        for key, text in (("fast", "Rápido"), ("normal", "Normal"), ("eco", "Econômico")):
            p = RFrame(row, fill=CARD2, outline=LINE, radius=12, padx=12, pady=4, autowidth=True)
            p.pack(side="left", padx=(0, 6))
            tk.Label(p.inner, text=text, font=("Segoe UI", 9), cursor="hand2", bg=CARD2).pack()
            self._bind_all(p, lambda e, k=key: select(k))
            pills[key] = p
        desc.pack(fill="x", pady=(8, 0))
        tk.Label(wrap, text="Com o mapa parado o programa já reduz o ritmo sozinho: o consumo só sobe enquanto você arrasta.",
                 bg=BG, fg=MUT, font=("Segoe UI", 8), anchor="w", justify="left", wraplength=290).pack(fill="x", pady=(6, 0))

        def slider(label, key, lo, hi, default, scale, apply):
            section(label)
            line = tk.Frame(wrap, bg=BG)
            line.pack(fill="x")
            val = tk.Label(line, text="", bg=BG, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), width=4, anchor="e")
            val.pack(side="right")

            def changed(v):
                val.config(text=f"{float(v):.0f}")
                self.cfg[key] = float(v) / scale
                apply()
                self._save_cfg_later()
            sc = tk.Scale(line, from_=lo, to=hi, orient="horizontal", showvalue=False, bg=GOLD, troughcolor=CARD2, bd=0, relief="flat",
                          highlightthickness=0, activebackground=GOLD_LT, sliderrelief="flat", sliderlength=16, width=10, command=changed)
            sc.set(float(self.cfg.get(key, default)) * scale)
            val.config(text=f"{float(self.cfg.get(key, default)) * scale:.0f}")
            sc.pack(side="left", fill="x", expand=True)
        slider("OPACIDADE DAS JANELAS (%)", "dock_alpha", 50, 100, 0.9, 100, self._apply_alpha)
        slider("TAMANHO DOS ÍCONES E MONSTROS NO MAPA (%)", "oremap_icon_scale", 60, 160, 100, 1, lambda: self.oremap.reload_icons())
        select(self.cfg.get("oremap_speed", "normal"))

        # ---------- overlay de bosses (a janelinha de timers, que fica sobre o jogo) ----------
        # ---------- aba "Bosses": toda a configuração da janelinha de timers (antes era uma janela separada) ----------
        wrap = page_boss
        tk.Label(wrap, text="A janelinha de timers que aparece sobre o jogo, fora do mapa-múndi.", bg=BG, fg=MUT, font=("Segoe UI", 8), anchor="w").pack(fill="x", pady=(4, 0))

        def ov_apply(rebuild=False):
            ov = getattr(self, "overlay", None)
            if ov is not None:
                try:
                    ov.apply_settings(rebuild)
                except Exception:
                    pass

        def ov_rebuild_later():
            if getattr(self, "_ov_job", None):
                self.root.after_cancel(self._ov_job)
            self._ov_job = self.root.after(450, lambda: ov_apply(True))   # refazer a lista é pesado: só quando o slider para

        def ov_toggle(label, key):
            row = tk.Frame(wrap, bg=BG)
            row.pack(fill="x", pady=(9, 0))
            tk.Label(row, text=label, bg=BG, fg=FG, font=("Segoe UI", 9), anchor="w", justify="left", wraplength=190).pack(side="left")
            pill = RFrame(row, fill=CARD2, outline=LINE, radius=12, padx=12, pady=2, autowidth=True)
            pill.pack(side="right")
            lab = tk.Label(pill.inner, text="", font=("Segoe UI", 9, "bold"), cursor="hand2", bg=CARD2)
            lab.pack()

            def paint():
                on = bool(self.cfg.get(key))
                pill.recolor(fill="#3a2f17" if on else CARD2, outline=GOLD if on else LINE)
                lab.config(text="ligado" if on else "desligado", fg=GOLD_LT if on else MUT)

            def click(_):
                self.cfg[key] = not self.cfg.get(key)
                paint()
                ov_apply()
            self._bind_all(pill, click)
            paint()

        def ov_choice(label, key, options):
            section(label)
            pills = {}

            def paint():
                for v, p in pills.items():
                    on = self.cfg.get(key) == v
                    p.recolor(fill="#3a2f17" if on else CARD2, outline=GOLD if on else LINE)
                    for c in p.inner.winfo_children():
                        c.configure(fg=GOLD_LT if on else MUT)

            def pick(v):
                self.cfg[key] = v
                paint()
                ov_apply()
            row = None
            for n, (v, text) in enumerate(options):
                if n % 4 == 0:   # no máximo 4 por linha: cabem na largura da janela
                    row = tk.Frame(wrap, bg=BG)
                    row.pack(fill="x")
                p = RFrame(row, fill=CARD2, outline=LINE, radius=11, padx=9, pady=2, autowidth=True)
                p.pack(side="left", padx=(0, 5), pady=2)
                tk.Label(p.inner, text=text, font=("Segoe UI", 9), cursor="hand2", bg=CARD2).pack()
                self._bind_all(p, lambda e, v=v: pick(v))
                pills[v] = p
            paint()

        def ov_slider(label, key, lo, hi, default, rebuild=False, unit="%"):
            section(label)
            line = tk.Frame(wrap, bg=BG)
            line.pack(fill="x")
            val = tk.Label(line, text="", bg=BG, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), width=5, anchor="e")
            val.pack(side="right")

            def changed(v):
                self.cfg[key] = int(float(v))
                val.config(text=f"{self.cfg[key]}{unit}")
                if rebuild:
                    ov_rebuild_later()
                else:
                    ov_apply()
                self._save_cfg_later()
            sc = tk.Scale(line, from_=lo, to=hi, orient="horizontal", showvalue=False, bg=GOLD, troughcolor=CARD2, bd=0, relief="flat",
                          highlightthickness=0, activebackground=GOLD_LT, sliderrelief="flat", sliderlength=16, width=10, command=changed)
            sc.set(int(self.cfg.get(key, default)))
            val.config(text=f"{int(self.cfg.get(key, default))}{unit}")
            sc.pack(side="left", fill="x", expand=True)

        ov_toggle("Janela sempre por cima do jogo", "topmost")
        ov_toggle("Mostrar a vida do boss selecionado", "show_live")
        ov_toggle("Som quando o boss nasce", "sound")
        ov_toggle("Abrir já escondido na bandeja do relógio", "start_hidden")
        ov_slider("TAMANHO DA JANELINHA DE TIMERS (%)", "ui_scale", 60, 160, 100, rebuild=True)
        ov_slider("TRANSPARÊNCIA DA JANELINHA (%)", "opacity", 35, 100, 88)
        ov_slider("AVISAR \"QUASE\" (ÂMBAR) FALTANDO (SEGUNDOS)", "near_seconds", 5, 600, 60, unit="s")
        keys = [("shift", "Shift"), ("ctrl", "Ctrl"), ("alt", "Alt"), ("off", "Desligado")]
        ov_choice("VER DROPS DE UM BOSS (SEGURAR SOBRE ELE)", "drops_key", keys)
        ov_choice("VER INFO DE UM ITEM DO JOGO (SEGURAR SOBRE ELE)", "item_key", keys)
        ov_choice("IDIOMA DA DESCRIÇÃO DO ITEM", "info_lang", [("pt", "Português"), ("en", "English")])
        ov_choice("MOSTRAR/ESCONDER A JANELINHA", "toggle_key", [("insert", "Insert"), ("home", "Home"), ("end", "End"), ("pause", "Pause"), ("f8", "F8"), ("f9", "F9"),
                                                                  ("f10", "F10"), ("f11", "F11"), ("f12", "F12"), ("off", "Só pela bandeja")])

        # vida em que o timer começa, por faixa de vida do boss
        section("COMEÇAR O TIMER QUANDO A BARRA DO BOSS CHEGAR A (%)")
        for idx, (hp, _) in enumerate(self.cfg.get("trigger_points", [])):
            line = tk.Frame(wrap, bg=BG)
            line.pack(fill="x", pady=(4, 0))
            tk.Label(line, text=f"Boss com até {hp:,} de vida".replace(",", "."), bg=BG, fg=FG, font=("Segoe UI", 9), anchor="w").pack(side="left")
            val = tk.Label(line, text="", bg=BG, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), width=5, anchor="e")
            val.pack(side="right")

            def changed(v, i=idx, val=val):
                self.cfg["trigger_points"][i][1] = int(float(v)) / 100
                val.config(text=f"{int(float(v))}%")
                self._save_cfg_later()
            sc = tk.Scale(wrap, from_=1, to=100, orient="horizontal", showvalue=False, bg=GOLD, troughcolor=CARD2, bd=0, relief="flat",
                          highlightthickness=0, activebackground=GOLD_LT, sliderrelief="flat", sliderlength=16, width=10, command=changed)
            sc.set(round(self.cfg["trigger_points"][idx][1] * 100))
            val.config(text=f"{round(self.cfg['trigger_points'][idx][1] * 100)}%")
            sc.pack(fill="x")

        # ações
        section("AÇÕES")
        acts = tk.Frame(wrap, bg=BG)
        acts.pack(fill="x")

        def act(text, fn, color=FG, outline=LINE):
            b = RFrame(acts, fill=CARD2, outline=outline, radius=12, padx=12, pady=4, autowidth=True)
            b.pack(side="left", padx=(0, 6), pady=3)
            tk.Label(b.inner, text=text, bg=CARD2, fg=color, font=("Segoe UI", 9), cursor="hand2").pack()
            self._bind_all(b, lambda e: fn())
        ov = lambda: getattr(self, "overlay", None)
        act("Testar som", lambda: ov() and threading.Thread(target=ov().beep, daemon=True).start())
        act("Abrir pasta dos dados", lambda: os.startfile(str(core.USER)))
        acts2 = tk.Frame(wrap, bg=BG)
        acts2.pack(fill="x")
        acts = acts2
        act("Restaurar padrões", lambda: ov() and ov().reset_settings(), "#ffc872", "#a8844a")
        act("Sair do programa", lambda: ov() and ov().quit_app(), "#ff9b9b", "#8a4a4a")

        # abas
        def show_tab(name):
            self._tab = name
            for n, pg in (("map", page_map), ("boss", page_boss)):
                if n == name:
                    pg.pack(fill="x")
                else:
                    pg.pack_forget()
            for n, p in self._tab_pills.items():
                on = n == name
                p.recolor(fill="#3a2f17" if on else CARD2, outline=GOLD if on else LINE)
                for c in p.inner.winfo_children():
                    c.configure(fg=GOLD_LT if on else MUT)
            self._settings_sc.refresh(self._settings_max)
        self._show_tab = show_tab
        self._settings_max = 640
        for n, text in (("map", "Mapa-múndi"), ("boss", "Bosses")):
            p = RFrame(tabs, fill=CARD2, outline=LINE, radius=13, padx=14, pady=3, autowidth=True)
            p.pack(side="left", padx=(0, 6))
            tk.Label(p.inner, text=text, bg=CARD2, fg=MUT, font=("Segoe UI", 10, "bold"), cursor="hand2").pack()
            self._bind_all(p, lambda e, n=n: show_tab(n))
            self._tab_pills[n] = p
        show_tab("map")

    def refresh_account(self):
        on = bool(self.cfg.get("shop_token"))
        self._acc_text.set("Conta do site: conectada" if on else "Conta do site: não conectada")
        self._acc_btn_lab.config(text="Desconectar" if on else "Conectar conta", fg="#ff9b9b" if on else GOLD_LT)
        from bosstimer import shop
        rd = shop.reading_on(self.cfg)
        self._rd_pill.recolor(fill="#3a2f17" if rd else CARD2, outline=GOLD if rd else LINE)
        self._rd_lab.config(text="ligado" if rd else "desligado", fg=GOLD_LT if rd else MUT)

    def _save_cfg_later(self):
        if getattr(self, "_save_job", None):
            self.root.after_cancel(self._save_job)
        self._save_job = self.root.after(600, self._save_cfg)   # sliders disparam muitas vezes: grava só quando para

    def _toggle_settings(self):
        self._settings_open = not self._settings_open
        if not self._settings_open:
            self.settings.withdraw()

    def open_settings(self, tab="map"):
        """Abre a janela de configurações já numa aba (a engrenagem da janelinha de bosses abre a aba dos bosses)."""
        self._settings_open = True
        self._show_tab(tab)

    # ---------- detecção (thread) ----------
    def _grab(self, sct, rc):
        im = sct.grab({"left": rc[0], "top": rc[1], "width": rc[2] - rc[0], "height": rc[3] - rc[1]})
        bgr = cv2.cvtColor(np.asarray(im), cv2.COLOR_BGRA2BGR)
        rects = list(core.MASKS)   # janelas do próprio programa (barra de timers etc.) ficam pretas: nunca viram "texto do jogo"
        for w in self._wins:
            try:
                if w.winfo_viewable():
                    rects.append((w.winfo_rootx(), w.winfo_rooty(), w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height()))
            except Exception:
                pass
        rects += [(a + rc[0], b + rc[1], c + rc[0], d + rc[1]) for a, b, c, d in self.oremap.item_rects]   # ícones do overlay do mapa (agora aparecem em prints)
        self._mask_rects = [(x0 - rc[0], y0 - rc[1], x1 - rc[0], y1 - rc[1]) for x0, y0, x1, y1 in rects]
        for x0, y0, x1, y1 in rects:
            bgr[max(0, y0 - rc[1]):max(0, y1 - rc[1]), max(0, x0 - rc[0]):max(0, x1 - rc[0])] = 0
        self._bgr = bgr
        return bgr

    def _find_buttons(self, bgr):
        if self._tmpl is None:
            return None
        H, W = bgr.shape[:2]
        x0 = W // 2
        region = _green(bgr[:, x0:])
        if region.shape[0] <= self._tmpl.shape[0] or region.shape[1] <= self._tmpl.shape[1]:
            return None
        _, mx, _, loc = cv2.minMaxLoc(cv2.matchTemplate(region, self._tmpl, cv2.TM_CCOEFF_NORMED))
        return (x0 + loc[0], loc[1]) if mx >= 0.55 else None

    def _detect(self):
        sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        miss = 0
        while True:
            try:
                hwnd = core.find_window(self.title_fn())
                rc = core.client_rect(hwnd) if hwnd else None
                if rc is None:
                    self.layout = None
                    time.sleep(0.6)
                    continue
                bgr = self._grab(sct, rc)
                H, W = bgr.shape[:2]
                pos = self._find_buttons(bgr)
                if pos is None:
                    miss += 1
                    if miss >= 3:   # 3 leituras seguidas sem os botões: o mapa-múndi fechou
                        self.layout, self.cur_map, self._title_hash = None, None, None
                    time.sleep(0.2)
                    continue
                miss = 0
                bx, by = pos
                lay = {"rc": rc, "W": W, "H": H, "bx": bx, "by": by, "open": bx < W - 130, "text_bottom": None, "px0": bx + BTN_W + PANEL_GAP}
                self.oremap.clip_right = lay["px0"] - 4 if lay["open"] else None   # os ícones do mapa não passam por cima do painel do jogo
                if time.time() < self._suppress:
                    time.sleep(0.05)   # acabamos de fechar o mapa pela tecla: o jogo ainda desenha o mapa por um instante
                    continue
                if lay["open"]:
                    self._read_panel(cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY), lay)
                    self._lock_text_bottom(lay)
                    if self.cur_map is None:   # título ilegível (algo por cima): usa o mapa com a borda dourada de selecionado
                        self.cur_map = self._gold_map(bgr)
                else:
                    self.cur_map, self._title_hash = None, None
                self.layout = lay
                sig = (lay["open"], self.cur_map["name"] if self.cur_map else None, lay["text_bottom"], bool(self.oremap.state))
                if sig != getattr(self, "_logged", None):
                    self._logged = sig
                    from bosstimer import app
                    app.log(f"mapa-múndi: painel={'aberto' if sig[0] else 'fechado'} mapa={sig[1]} fim do texto={sig[2]} ore={"sim" if sig[3] else "não"} botões=({bx},{by})")
            except Exception as e:
                from bosstimer import app
                app.log(f"dock erro: {e.__class__.__name__}: {e}")
            time.sleep(0.2)

    def _lock_text_bottom(self, lay):
        """O fim do texto do painel é fixo para um mapa; passar o mouse nas linhas do jogo o muda por um instante. Trava depois de
        duas leituras iguais, até o título mudar. Sem isso a janela pulava de lugar e era refeita sob o mouse (cliques se perdiam)."""
        key = self.cur_map["id"] if self.cur_map else None
        if key != self._tb_key:
            self._tb_key, self._tb_lock, self._tb_prev = key, None, None
        tb = lay["text_bottom"]
        if self._tb_lock is None:
            if tb is not None and tb == self._tb_prev:
                self._tb_lock = tb
            self._tb_prev = tb
        lay["text_bottom"] = self._tb_lock

    def _gold_map(self, bgr):
        st = self.oremap.state
        if not st or self.atlas is None or not self.atlas.ready:
            return None
        s, hits = st[0], st[1]
        for x0, y0, m in hits:
            xa, xb = int(x0) + 8, int(x0 + m["tw"] * s) - 8
            if xb <= xa:
                continue
            for dy in (-2, -1, 0):
                y = int(y0) + dy
                if 0 <= y < bgr.shape[0]:
                    row = bgr[y, xa:xb].astype(int)
                    if (((row[:, 2] > 180) & (row[:, 1] > 120) & (row[:, 1] < 215) & (row[:, 0] < 130)).mean()) > 0.6:
                        return self.atlas.maps.get(m["gid"])
        return None

    def _read_panel(self, g, lay):
        H, W = g.shape
        px0, bottom = lay["px0"], min(H - 10, lay["by"] + BTN_H)
        x1 = W - 8
        g = g.copy()
        ir = self.info_rect   # nossa própria janela aparece na captura: apaga-a antes de procurar o fim do texto do painel
        if ir:
            g[max(0, ir[1] - 4):ir[3] + 4, max(0, ir[0] - 4):ir[2] + 4] = 0
        col = g[:bottom, px0 + 8:x1 - 20]   # sem as bordas do painel (linha clara fixa)
        rows = (col > 110).sum(axis=1)
        covered = np.zeros(H, bool)   # linhas escondidas por janelas nossas (barra de timers etc.): sem informação, não contam como vão
        for mx0, my0, mx1, my1 in self._mask_rects:
            if mx1 > px0 + 8 and mx0 < x1 - 20:
                covered[max(0, my0):max(0, my1)] = True
        last, gap = None, 0
        for y in range(50, bottom - 40):
            if covered[y]:
                continue   # texto do painel: blocos de linhas; um vão grande = fim do texto (o resto é fundo do mapa aparecendo)
            if rows[y] >= 3:
                last, gap = y, 0
            else:
                gap += 1
                if last is not None and gap > 80:
                    break
        lay["text_bottom"] = last
        # título: só os pixels brancos do texto (o painel é translúcido e o mapa por trás mexe); relê (OCR) só quando o texto muda
        title = g[45:160, px0:x1]
        bina = (title > 225).astype(np.uint8) * 255
        small = cv2.resize(bina, (64, 16), interpolation=cv2.INTER_AREA)
        h = hashlib.md5((small > 60).tobytes()).hexdigest()
        if h != self._title_hash and self.atlas.ready and time.time() - self._last_ocr > 0.5:
            self._title_hash, self._last_ocr = h, time.time()
            im = Image.fromarray(255 - bina).convert("RGB")   # texto escuro em fundo branco: o OCR do Windows lê melhor
            try:
                lines = [t.strip() for t in core.ocr_lines(im, 3) if t.strip()]
            except Exception:
                lines = []
            new = self.atlas.map_by_title(lines)
            if new is not None:
                self.cur_map, self._title_fail = new, 0
            else:
                self._title_fail += 1
                if self._title_fail >= 2:   # uma leitura ruim não apaga o mapa; duas seguidas, sim
                    self.cur_map = None
            if self.cur_map:   # esquenta as imagens para a janela abrir sem esperar a rede
                for mob, _ in self.cur_map["mobs"][:12]:
                    atlas.mob_image(mob["npc"], (26, 26))
                for rid in self.cur_map["ores"]:
                    atlas.item_image(atlas.ORE_ICON[rid], (22, 22))
                for fr in self.atlas.fish_for(self.cur_map["id"])[:12]:
                    atlas.item_image(fr["gid"], (22, 22))

    # ---------- interface (thread do tk) ----------
    def _place(self, win, x, y, w=None, h=None):
        geo = f"{int(w)}x{int(h)}+{int(x)}+{int(y)}" if w else f"+{int(x)}+{int(y)}"
        if self._geo.get(win) != geo:
            self._geo[win] = geo
            win.geometry(geo)

    def _ui(self):
        try:
            self.oremap.extra_rects = [(w.winfo_rootx(), w.winfo_rooty(), w.winfo_rootx() + w.winfo_width(), w.winfo_rooty() + w.winfo_height()) for w in self._wins if w.winfo_viewable()]
            lay = self.layout
            if lay is None:
                if self._shown:
                    for w in (self.info, self.search, self.btn_cfg, self.btn_reload, self.btn_boss):
                        w.withdraw()
                    if not self._settings_open:
                        self.settings.withdraw()
                    self._shown = False
                    self._info_key = None
                if self._settings_open:   # aberta pela engrenagem da janelinha de bosses, mesmo sem o mapa-múndi
                    hw = core.find_window(self.title_fn())
                    rc = core.client_rect(hw) if hw else None
                    if rc:
                        self.settings.update_idletasks()
                        self._fit_all(self.settings_shell)
                        self.settings_shell._fit()
                        self._place(self.settings, rc[2] - 350, rc[1] + 60, 334, self.settings_shell.winfo_reqheight())
                        if not self.settings.winfo_viewable():
                            self.settings.deiconify()
                            set_noactivate(self.settings, True)
                        self.settings.lift()
                elif self.settings.winfo_viewable():
                    self.settings.withdraw()
            else:
                rc, W = lay["rc"], lay["W"]
                if not self._shown:
                    for w in (self.search, self.btn_cfg, self.btn_reload):
                        w.deiconify()
                        set_noactivate(w, True)
                    self._shown = True
                self.search.update_idletasks()
                self._fit_all(self.search_shell)   # recalcula a altura pelo conteúdo (resultados da busca, cartão)
                self.search_shell._fit()
                self._place(self.search, rc[0] + 14, rc[1] + SEARCH_Y, 300, self.search_shell.winfo_reqheight())
                # botões ao lado do X do jogo: X, configurações, recarregar (da direita para a esquerda)
                self._place(self.btn_cfg, rc[0] + W - 46 - 4 - BTN_SIZE, rc[1] + 9)
                self._place(self.btn_reload, rc[0] + W - 46 - 4 - 2 * BTN_SIZE - 6, rc[1] + 9)
                ov = getattr(self, "overlay", None)
                if ov is not None and ov.hidden:   # a janelinha de bosses está minimizada: o botão para trazê-la de volta fica ao lado do recarregar
                    self._place(self.btn_boss, rc[0] + W - 46 - 4 - 3 * BTN_SIZE - 12, rc[1] + 9)
                    if not self.btn_boss.winfo_viewable():
                        self.btn_boss.deiconify()
                        set_noactivate(self.btn_boss, True)
                elif self.btn_boss.winfo_viewable():
                    self.btn_boss.withdraw()
                if self._settings_open:
                    self.settings.update_idletasks()
                    sx = rc[0] + (lay["px0"] - 334 - 14 if lay['open'] else W - 350)   # com o painel do jogo aberto, a janela fica à esquerda dele
                    self._fit_all(self.settings_shell)
                    self.settings_shell._fit()
                    self._place(self.settings, sx, rc[1] + 46, 334, self.settings_shell.winfo_reqheight())
                    if not self.settings.winfo_viewable():
                        self.settings.deiconify()
                        set_noactivate(self.settings, True)
                    self.settings.lift()
                self._update_info(lay)
        except Exception as e:
            from bosstimer import app
            app.log(f"dock ui erro: {e.__class__.__name__}: {e}")
        self.root.after(120, self._ui)

    def _update_info(self, lay):
        mp = self.cur_map
        tb = lay.get("text_bottom")
        if not lay["open"] or mp is None or tb is None:
            if self.info.winfo_viewable():
                self.info.withdraw()
            self._info_key = None
            self.info_rect = None
            return
        rc = lay["rc"]
        x, y = rc[0] + lay["px0"], rc[1] + tb + 16
        w = lay["W"] - 20 - lay["px0"]
        avail = lay["by"] + BTN_H - 14 - (tb + 16)
        key = (mp["id"], int(avail), int(w))
        if key != self._info_key:
            self._info_key = key
            self._fill_info(mp, max(60, int(avail)))
        self.info.update_idletasks()
        self._fit_all(self.info_shell)
        self.info_shell._fit()
        hh = min(avail, self.info_shell.winfo_reqheight())
        self._place(self.info, x, y, w, hh)
        self.info_rect = (x - rc[0], y - rc[1], x - rc[0] + w, y - rc[1] + hh)
        if not self.info.winfo_viewable():
            self.info.deiconify()
            set_noactivate(self.info, True)
        self.info.lift()

    def _clear(self, frame):
        for c in frame.winfo_children():
            c.destroy()
        try:
            frame.configure(height=1)   # um Frame sem filhos mantém a altura antiga no tk: sem isto a busca ficava esticada depois de fechar o cartão
        except tk.TclError:
            pass

    # ---------- painel de informações do mapa ----------
    def _fill_info(self, mp, avail):
        f = self.info_body
        self._clear(f)
        self._imgs = []
        head = tk.Frame(f, bg=BG)
        head.pack(fill="x", padx=14, pady=(12, 4))
        tk.Frame(head, bg=GOLD, width=3, height=16).pack(side="left")
        tk.Label(head, text="Neste mapa", bg=BG, fg=GOLD_LT, font=("Segoe UI", 11, "bold")).pack(side="left", padx=8)
        sc = Scroller(f, BG)
        sc.pack(fill="x", padx=(14, 8), pady=(0, 12))
        inner = sc.inner
        mobs = mp["mobs"]
        fish = self.atlas.fish_for(mp["id"]) if self.atlas.ready else []

        def section(text):
            tk.Label(inner, text=text, bg=BG, fg=MUT, font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x", pady=(11, 5))
        if mobs:
            section("INIMIGOS · QUANTOS NASCEM")
            for mob, qty in mobs:
                self._mob_row(inner, mob, qty)
        else:
            tk.Label(inner, text="Sem inimigos cadastrados", bg=BG, fg=MUT, font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(10, 0))
        if fish:
            section("PESCA · CHANCE MÉDIA DE CADA PEIXE")
            for fr in fish:
                col = atlas.RARITY_COLOR.get(fr["rar"], FG)
                row = RFrame(inner, fill=CARD2, radius=10, padx=4, pady=3)
                row.pack(fill="x", pady=1)
                ri = row.inner
                self._icon_box(ri, atlas.item_image(fr["gid"], (22, 22)), 28, self._imgs, outline=col).pack(side="left", padx=(0, 8))
                tk.Label(ri, text=fr["name"], bg=CARD2, fg=col, font=("Segoe UI", 9, "bold"), anchor="w").pack(side="left")
                tk.Label(ri, text=f"{fr['avg']:.1f}%".replace(".", ","), bg=CARD2, fg=GOLD_LT, font=("Segoe UI", 10, "bold")).pack(side="right", padx=6)
        if mp["ores"]:
            section("MINÉRIOS")
            row = tk.Frame(inner, bg=BG)
            row.pack(fill="x")
            for rid, n in sorted(mp["ores"].items()):
                chip = RFrame(row, fill=CARD2, radius=11, padx=4, pady=4, autowidth=True)
                chip.pack(side="left", padx=(0, 7), pady=2)
                ci = chip.inner
                self._icon_box(ci, atlas.item_image(atlas.ORE_ICON[rid], (22, 22)), 30, self._imgs).pack(side="left", padx=(0, 6))
                tk.Label(ci, text=atlas.ORE_NAME[rid], bg=CARD2, fg=FG, font=("Segoe UI", 9)).pack(side="left")
                tk.Label(ci, text=f"×{n}", bg=CARD2, fg=GOLD_LT, font=("Segoe UI", 10, "bold")).pack(side="left", padx=(5, 8))
                self._bind_all(chip, lambda e, r=rid: self.show_card({"kind": "ore", "label": atlas.ORE_NAME[r], "ref": r}))
        self._fit_all(inner)
        sc.refresh(avail - 64 - 24)   # o que passar da altura da zona preta rola (roda do mouse ou barra à direita)

    def _mob_row(self, parent, mob, qty):
        r = RFrame(parent, fill=CARD2, radius=12, padx=5, pady=5)
        r.pack(fill="x", pady=2)
        ri = r.inner
        self._icon_box(ri, atlas.mob_image(mob["npc"], (32, 32)), 40, self._imgs).pack(side="left", padx=(0, 9))
        col = tk.Frame(ri, bg=CARD2)
        col.pack(side="left", fill="x", expand=True)
        tk.Label(col, text=mob["name"], bg=CARD2, fg=FG, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(col, text=f"nível {mob['level']}" + (" · boss" if mob["boss"] else ""), bg=CARD2, fg=MUT, font=("Segoe UI", 8), anchor="w").pack(fill="x")
        tk.Label(ri, text=f"×{qty}", bg=CARD2, fg=GOLD_LT, font=("Segoe UI", 15, "bold")).pack(side="right", padx=8)
        self._bind_all(r, lambda e, m=mob: self.show_card({"kind": "mob", "label": m["name"], "ref": m}))

    # ---------- busca ----------
    def _on_query(self):
        q = self.q.get()
        self._clear(self.results)
        self._card_imgs = []
        if not q.strip():
            return
        if not self.atlas.ready:
            tk.Label(self.results, text="Carregando dados do site...", bg=BG, fg=MUT, font=("Segoe UI", 9)).pack(anchor="w", pady=4)
            return
        res = self.atlas.search(q, 7)
        if not res:
            tk.Label(self.results, text="Nada encontrado", bg=BG, fg=MUT, font=("Segoe UI", 9)).pack(anchor="w", pady=4)
        tags = {"mob": "MOB", "item": "ITEM", "ore": "MINÉRIO", "map": "MAPA"}
        for r in res:
            row = RFrame(self.results, fill=CARD2, radius=12, padx=6, pady=5)
            row.pack(fill="x", pady=2)
            ri = row.inner
            pil = None
            if r["kind"] == "mob":
                pil = atlas.mob_image(r["ref"]["npc"], (26, 26))
            elif r["kind"] == "item":
                pil = atlas.item_image(r["ref"].get("game_item_id"), (26, 26))
            elif r["kind"] == "ore":
                pil = atlas.item_image(atlas.ORE_ICON[r["ref"]], (26, 26))
            if r["kind"] != "map":
                self._icon_box(ri, pil, 34, self._card_imgs).pack(side="left", padx=(0, 9))
            else:
                tk.Frame(ri, bg=CARD2, width=6).pack(side="left")
            col = tk.Frame(ri, bg=CARD2)
            col.pack(side="left", fill="x", expand=True)
            tk.Label(col, text=r["label"], bg=CARD2, fg=atlas.RARITY_COLOR.get(r["ref"].get("rarity") or "Common", FG) if r["kind"] == "item" else FG,
                     font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
            tk.Label(col, text=r["sub"], bg=CARD2, fg=MUT, font=("Segoe UI", 8), anchor="w").pack(fill="x")
            self._tag(ri, tags[r["kind"]]).pack(side="right", padx=4)
            self._bind_all(row, lambda e, rr=r: self.show_card(rr))

    def _pick_first(self):
        res = self.atlas.search(self.q.get(), 1) if self.atlas.ready else []
        if res:
            self.show_card(res[0])

    def show_card(self, r):
        """Detalhes de um resultado (mob, item, minério ou mapa) abaixo da busca."""
        self._clear(self.results)
        self._card_imgs = []
        card = RFrame(self.results, fill=CARD, outline=LINE, radius=14, padx=12, pady=12)
        card.pack(fill="x", pady=(2, 0))
        box = card.inner
        head = tk.Frame(box, bg=CARD)
        head.pack(fill="x")
        kind, ref = r["kind"], r["ref"]
        keep = self._card_imgs
        x = tk.Label(head, text="✕", bg=CARD, fg=MUT, cursor="hand2", font=("Segoe UI", 11))
        x.pack(side="right", anchor="n")
        x.bind("<Button-1>", lambda e: (self.q.set(""), self._leave_entry()))

        def title(text, sub, pil):
            if pil is not None:
                self._icon_box(head, pil, 54, keep).pack(side="left", padx=(0, 11))
            col = tk.Frame(head, bg=CARD)
            col.pack(side="left", fill="x", expand=True)
            tk.Label(col, text=text, bg=CARD, fg=GOLD_LT, font=("Segoe UI", 13, "bold"), anchor="w", wraplength=170, justify="left").pack(fill="x")
            if sub:
                tk.Label(col, text=sub, bg=CARD, fg=MUT, font=("Segoe UI", 9), anchor="w", wraplength=170, justify="left").pack(fill="x")

        def section(text):
            tk.Label(box, text=text, bg=CARD, fg=MUT, font=("Segoe UI", 8, "bold"), anchor="w").pack(fill="x", pady=(12, 3))

        def row(pil, text, right="", color=FG, outline=LINE):
            rr = tk.Frame(box, bg=CARD)
            rr.pack(fill="x", pady=3)
            if pil is not None:
                self._icon_box(rr, pil, 28, keep, outline=outline).pack(side="left", padx=(0, 9))
            tk.Label(rr, text=text, bg=CARD, fg=color, font=("Segoe UI", 9, "bold" if color != FG else "normal"), anchor="w").pack(side="left")
            if right:
                tk.Label(rr, text=right, bg=CARD, fg=GOLD_LT, font=("Segoe UI", 10, "bold")).pack(side="right")
            tk.Frame(box, bg="#26262d", height=1).pack(fill="x")

        if kind == "mob":
            title(ref["name"], f"Nível {ref['level']} · {ref['hp']:,} HP".replace(",", ".") + (" · Boss" if ref["boss"] else ""), atlas.mob_image(ref["npc"], (44, 44)))
            section("ONDE NASCE")
            for gid, qty in sorted(ref["maps"], key=lambda t: -t[1])[:8]:
                m = self.atlas.maps.get(gid)
                if m:
                    row(None, m["name"], f"×{qty}")
            section("DROPS")
            for it, ch, q in ref["drops"][:8]:
                col = atlas.RARITY_COLOR.get(it.get("rarity") or "Common", FG)   # cor do item pela raridade, como nos peixes
                row(atlas.item_image(it.get("game_item_id"), (22, 22)), it.get("game_name") or it["item_name"], f"{ch:g}%" if ch is not None else "", col, col)
        elif kind == "item":
            title(r["label"], f"{ref.get('game_type_name') or ''} · {ref.get('rarity') or ''} · nv {ref.get('required_level') or 0}", atlas.item_image(ref.get("game_item_id"), (44, 44)))
            desc = ref.get("game_description") or ref.get("game_description_pt") or ""
            if desc and "�" not in desc:
                tk.Label(box, text=desc[:170], bg=CARD, fg="#d6d6dc", font=("Segoe UI", 9), anchor="w", justify="left", wraplength=250).pack(fill="x", pady=(9, 0))
            if ref.get("game_price"):
                tk.Label(box, text=f"Preço: {ref['game_price']:,} ryo".replace(",", "."), bg=CARD, fg=MUT, font=("Segoe UI", 9), anchor="w").pack(fill="x", pady=(4, 0))
            drops = self.atlas.mobs_dropping(ref)
            if drops:
                section("DROPA DE")
                for mob, ch, q in drops[:8]:
                    row(atlas.mob_image(mob["npc"], (22, 22)), mob["name"], f"{ch:g}%" if ch is not None else "")
        elif kind == "ore":
            title(atlas.ORE_NAME[ref], "Minério · picareta", atlas.item_image(atlas.ORE_ICON[ref], (44, 44)))
            section("ONDE TEM")
            for name, n in self.atlas.ore_maps(ref)[:10]:
                row(None, name, f"×{n}")
        else:
            title(ref["name"], ref.get("zone") or "Mapa", None)
            if ref["mobs"]:
                section("INIMIGOS")
                for mob, qty in ref["mobs"][:8]:
                    row(atlas.mob_image(mob["npc"], (22, 22)), mob["name"], f"×{qty}")
            if ref["ores"]:
                section("MINÉRIOS")
                for rid, n in sorted(ref["ores"].items()):
                    row(atlas.item_image(atlas.ORE_ICON[rid], (22, 22)), atlas.ORE_NAME[rid], f"×{n}")
        self.search.update_idletasks()
