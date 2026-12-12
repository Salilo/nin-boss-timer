"""Peças de interface com cantos arredondados para o tkinter (que só desenha retângulos).

RFrame = canvas que desenha um retângulo arredondado de fundo e leva um Frame dentro (`.inner`), onde se põe o conteúdo.
As janelas do overlay usam a cor KEY como "transparente" (-transparentcolor): os cantos do RFrame externo viram vazio de verdade.
"""
import tkinter as tk

KEY = "#010203"   # cor furada: transparente e não pega clique


def _rounded(x0, y0, x1, y1, r):
    r = max(1, min(r, (x1 - x0) // 2, (y1 - y0) // 2))
    return [x0 + r, y0, x0 + r, y0, x1 - r, y0, x1 - r, y0, x1, y0, x1, y0 + r, x1, y0 + r, x1, y1 - r, x1, y1 - r, x1, y1,
            x1 - r, y1, x1 - r, y1, x0 + r, y1, x0 + r, y1, x0, y1, x0, y1 - r, x0, y1 - r, x0, y0 + r, x0, y0 + r, x0, y0]


class RFrame(tk.Canvas):
    """Retângulo arredondado que cresce com o conteúdo.

    fixed=(w, h): tamanho fixo (ex.: quadro de ícone). autowidth=True: largura = a do conteúdo (chips, pílulas);
    senão ocupa a largura que o pack der (fill="x")."""

    def __init__(self, parent, fill, outline=None, radius=12, padx=0, pady=0, bg=None, fixed=None, autowidth=False):
        super().__init__(parent, bg=bg or parent["bg"], highlightthickness=0, bd=0)
        inset = int(radius * 0.3) + 1   # o Frame de dentro é retangular: afasta dos cantos para não tapar a curva
        padx, pady = max(padx, inset), max(pady, inset)
        self.fill, self.outline, self.r, self.px, self.py = fill, outline, radius, padx, pady
        self.fixed, self.autowidth = fixed, autowidth
        self.inner = tk.Frame(self, bg=fill)
        self._win = self.create_window(padx, pady, window=self.inner, anchor="nw")
        self._poly = None
        if fixed:
            self.configure(width=fixed[0], height=fixed[1])
        self.bind("<Configure>", self._draw)
        self.inner.bind("<Configure>", self._fit)

    def _fit(self, _=None):
        if self.fixed:
            return
        self.configure(height=self.inner.winfo_reqheight() + 2 * self.py)
        if self.autowidth:
            self.configure(width=self.inner.winfo_reqwidth() + 2 * self.px)

    def _draw(self, e=None):
        w, h = self.winfo_width(), self.winfo_height()
        if w < 4 or h < 4:
            return
        if self._poly is not None:
            self.delete(self._poly)
        self._poly = self.create_polygon(_rounded(0, 0, w - 1, h - 1, self.r), smooth=True, splinesteps=10, fill=self.fill,
                                         outline=self.outline or self.fill, width=1)
        self.tag_lower(self._poly)
        self.itemconfigure(self._win, width=max(1, w - 2 * self.px), height=max(1, h - 2 * self.py))

    def recolor(self, fill=None, outline=None):
        """Troca as cores (pílula ligada/desligada, campo focado) sem refazer os widgets."""
        if fill is not None:
            self.fill = fill
            self.inner.configure(bg=fill)
            for c in self.inner.winfo_children():
                try:
                    c.configure(bg=fill)
                except tk.TclError:
                    pass
        if outline is not None:
            self.outline = outline
        self._draw()


class Scroller(tk.Frame):
    """Área com rolagem: roda do mouse sobre o conteúdo e uma barra fina arrastável à direita.
    Põe o conteúdo em `.inner`; depois de preencher, chame `refresh(altura_máxima)`."""

    def __init__(self, parent, bg, thumb="#e8b04a", track="#26262d"):
        super().__init__(parent, bg=bg)
        self.bg, self.thumb_color, self.track_color = bg, thumb, track
        self.bar = tk.Canvas(self, width=8, bg=bg, highlightthickness=0, bd=0)
        self.cv = tk.Canvas(self, bg=bg, highlightthickness=0, bd=0)
        self.bar.pack(side="right", fill="y", padx=(4, 0))
        self.cv.pack(side="left", fill="both", expand=True)
        self.inner = tk.Frame(self.cv, bg=bg)
        self._win = self.cv.create_window(0, 0, window=self.inner, anchor="nw")
        self.cv.bind("<Configure>", lambda e: self.cv.itemconfigure(self._win, width=e.width))
        self.content_h = self.view_h = 0
        self._drag = None
        self.bar.bind("<Button-1>", self._bar_down)
        self.bar.bind("<B1-Motion>", self._bar_move)
        self.bind_wheel(self)

    def bind_wheel(self, w):
        w.bind("<MouseWheel>", self._wheel, add="+")
        for c in w.winfo_children():
            self.bind_wheel(c)

    def refresh(self, max_h):
        self.bind_wheel(self.inner)
        self.inner.update_idletasks()
        self.content_h = self.inner.winfo_reqheight()
        self.view_h = min(self.content_h, max(40, int(max_h)))
        self.cv.configure(height=self.view_h, scrollregion=(0, 0, 1, self.content_h))
        self.cv.yview_moveto(0)
        self._draw_bar()

    def _wheel(self, e):
        if self.content_h <= self.view_h:
            return
        self.cv.yview_scroll(-1 if e.delta > 0 else 1, "units")
        self.cv.yview_scroll(-2 if e.delta > 0 else 2, "units")   # 3 "unidades" (cada uma = ~10 px) por clique
        self._draw_bar()

    def _draw_bar(self):
        self.bar.delete("all")
        if self.content_h <= self.view_h:
            self.bar.configure(width=1)
            return
        self.bar.configure(width=8)
        h = self.view_h
        self.bar.create_line(4, 2, 4, h - 2, fill=self.track_color, width=3, capstyle="round")
        top, bot = self.cv.yview()
        self.bar.create_line(4, 2 + top * (h - 4), 4, max(2 + top * (h - 4) + 12, 2 + bot * (h - 4)), fill=self.thumb_color, width=5, capstyle="round")

    def _bar_down(self, e):
        self._bar_move(e)

    def _bar_move(self, e):
        if self.content_h <= self.view_h:
            return
        frac = min(1.0, max(0.0, (e.y - 6) / max(1, self.view_h - 12)))
        self.cv.yview_moveto(frac * (1 - self.view_h / self.content_h))
        self._draw_bar()


def fit_all(widget):
    """Recalcula o tamanho de todos os RFrame de dentro para fora (o tkinter não avisa quando o conteúdo de um cresce)."""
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
    if isinstance(widget, RFrame):
        widget._fit()


class RBtn(RFrame):
    """Botão de cantos arredondados (pílula ou redondo); troca de cor ao passar o mouse. `.config(text=, fg=)` muda o rótulo."""

    def __init__(self, parent, text, cmd, fg="#f3f1ee", normal="#202027", hot="#3a2f17", outline="#4a3d24", radius=12, padx=10, pady=2,
                 icon=False, size=26, font=("Segoe UI", 8)):
        super().__init__(parent, fill=normal, outline=outline, radius=size // 2 if icon else radius, padx=padx, pady=pady,
                         fixed=(size, size) if icon else None, autowidth=not icon)
        if icon and font == ("Segoe UI", 8):
            font = ("Segoe UI Symbol", 9)
        self.lab = tk.Label(self.inner, text=text, bg=normal, fg=fg, font=font, cursor="hand2", bd=0)
        self.lab.pack(expand=True)
        self.normal, self.hot = normal, hot
        for w in (self, self.inner, self.lab):
            w.bind("<Enter>", lambda e: self.recolor(fill=self.hot))
            w.bind("<Leave>", lambda e: self.recolor(fill=self.normal))
            w.bind("<Button-1>", lambda e: cmd())

    def config(self, **kw):
        if "text" in kw:
            self.lab.config(text=kw["text"])
        if "fg" in kw:
            self.lab.config(fg=kw["fg"])
