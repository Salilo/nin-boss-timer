"""Tela "Registrar loja" / "Conta do site" do overlay: vidro escuro com acento dourado, igual ao overlay do mapa-múndi.
Só desenha; a lógica (leitura, envio, conta) fica no Overlay, que guarda o estado (shop_mode, shop_items, ...)."""
import tkinter as tk
from tkinter import ttk

from bosstimer import shop
from bosstimer.roundui import RFrame, RBtn

BG, CARD, LINE, FIELD = "#0f1013", "#17181d", "#2a2b33", "#101114"
TXT, MUT, GOLD, GOLD_LT = "#f3f1ee", "#9a9aa5", "#e8b04a", "#ffd58a"
OK, AMBER, DANGER = "#5fd39a", "#ffc872", "#ff9b9b"
RARITY = {"Common": "#cfcfd6", "Uncommon": "#62d36e", "Rare": "#4aa8ff", "Unique": "#c77dff", "Legendary": "#ff9a3d"}
FONT = ("Segoe UI", 9)


def rarity_color(rar):
    return RARITY.get(rar, RARITY["Common"])


def step_states(mode, map_ok):
    """Estado de cada passo (ITENS / ONDE FICA / ENVIAR): "done", "now" ou "todo"."""
    if mode == "collect":
        return ["now", "todo", "todo"]
    if mode == "confirm":
        return ["done", "done", "now"] if map_ok else ["done", "now", "todo"]
    return ["todo", "todo", "todo"]


class ShopUI:
    def __init__(self, o, parent, icon_fn):
        self.o, self.icon_fn = o, icon_fn
        self.by_gid = {it["g"]: it for it in o.index.items if it.get("g")}
        root = self.root = tk.Frame(parent, bg=BG)
        root.pack(fill="both", expand=True)
        head = tk.Frame(root, bg=BG)
        head.pack(fill="x", padx=6, pady=(6, 2))
        tk.Frame(head, bg=GOLD, width=3, height=16).pack(side="left")
        self.title = tk.Label(head, text="", bg=BG, fg=GOLD_LT, font=("Segoe UI", 11, "bold"))
        self.title.pack(side="left", padx=8)
        self.badge = RFrame(head, fill="#12301f", outline=OK, radius=10, padx=8, pady=1, autowidth=True)
        tk.Label(self.badge.inner, text="CONTA CONECTADA", bg="#12301f", fg=OK, font=("Segoe UI", 7, "bold")).pack()
        self.steps = tk.Frame(root, bg=BG)
        self.body = tk.Frame(root, bg=BG)
        self.body.pack(fill="x", padx=4)
        # seletor de mapa: criado uma vez (o combobox guarda a escolha) e mostrado só no resumo
        self.map_card = RFrame(root, fill=CARD, outline=LINE, radius=12, padx=8, pady=6)
        mi = self.map_card.inner
        tk.Label(mi, text="LOJA MÓVEL · MAPA", bg=CARD, fg=MUT, font=("Segoe UI", 7, "bold"), anchor="w").pack(fill="x")
        row = tk.Frame(mi, bg=CARD)
        row.pack(fill="x", pady=(4, 2))
        o.shop_map_var = tk.StringVar()
        self.map_box = ttk.Combobox(row, textvariable=o.shop_map_var, state="readonly", width=20,
                                    values=[shop.ALLOWED_MAPS[i] for i in (1, 100, 51, 114, 296, 326)])
        self.map_box.pack(side="left")
        self.map_box.bind("<<ComboboxSelected>>", lambda e: (setattr(o, "shop_manual", False), o.shop_locate(), o.shop_refresh()))
        o.shop_map_box = self.map_box
        prow = tk.Frame(mi, bg=CARD)
        prow.pack(fill="x", pady=(2, 0))
        self.pt_lab = tk.Label(prow, text="", bg=CARD, fg=TXT, font=FONT, anchor="w")
        self.pt_lab.pack(side="left")
        RBtn(prow, "Marcar no mapa", o.shop_pick_point, fg=GOLD_LT, normal=CARD, hot="#3a2f17", outline=GOLD, radius=12, padx=10, pady=1,
             font=("Segoe UI", 8, "bold")).pack(side="right")
        self.info = tk.Label(root, text="", bg=BG, fg=TXT, font=FONT, justify="left", anchor="w", wraplength=330)
        self.info.pack(fill="x", padx=8, pady=(4, 0))
        self.diag = tk.Label(root, text="", bg=BG, fg=MUT, font=("Segoe UI", 8), justify="left", anchor="w", wraplength=330)
        self.diag.pack(fill="x", padx=8, pady=(2, 4))
        self.btns = tk.Frame(root, bg=BG)
        self.btns.pack(fill="x", padx=4, pady=(0, 6))

    # ---------- peças ----------
    def card(self, parent=None, fill=CARD, pady=3):
        c = RFrame(parent or self.body, fill=fill, outline=LINE, radius=12, padx=8, pady=6)
        c.pack(fill="x", pady=pady)
        return c.inner

    def pill(self, parent, text, cmd, gold=False, danger=False, side="right"):
        if gold:
            b = RBtn(parent, text, cmd, fg="#1a1305", normal=GOLD, hot=GOLD_LT, outline=GOLD_LT, radius=14, padx=14, pady=3,
                     font=("Segoe UI", 9, "bold"))
        else:
            b = RBtn(parent, text, cmd, fg=DANGER if danger else TXT, normal=CARD, hot="#2a2218", outline="#8a4a4a" if danger else LINE,
                     radius=14, padx=12, pady=3, font=("Segoe UI", 9))
        b.pack(side=side, padx=3)
        return b

    # ---------- desenho ----------
    def render(self, note=None):
        o = self.o
        mode, token = o.shop_mode, bool(o.cfg.get("shop_token"))
        for w in list(self.body.winfo_children()) + list(self.btns.winfo_children()) + list(self.steps.winfo_children()):
            w.destroy()
        self.title.config(text="Registrar loja" if mode else "Conta do site")
        if token and not self.badge.winfo_ismapped():
            self.badge.pack(side="left", padx=4)
        elif not token:
            self.badge.pack_forget()
        self.steps.pack_forget()
        self.map_card.pack_forget()
        if note is not None:
            self.info.config(text=note)
        if mode:
            self.steps.pack(fill="x", padx=8, pady=(2, 4), before=self.body)
            self._steps(mode)
            self._store_card()
            self._items()
            if mode == "confirm":
                self.pt_lab.config(text=self._point_text())
                self.map_card.pack(fill="x", padx=4, pady=3, before=self.info)
            self._buttons(mode)
        else:
            self._account(token)

    def _steps(self, mode):
        o = self.o
        for i, (name, st) in enumerate(zip(("ITENS", "ONDE FICA", "ENVIAR"), step_states(mode, o.shop_map in shop.ALLOWED_MAPS))):
            f = tk.Frame(self.steps, bg=BG)
            f.pack(side="left", expand=True, fill="x", padx=2)
            col = {"done": OK, "now": GOLD_LT, "todo": MUT}[st]
            tk.Label(f, text=f"{i + 1} {name}" + (" ✓" if st == "done" else ""), bg=BG, fg=col,
                     font=("Segoe UI", 8, "bold")).pack()
            tk.Frame(f, bg=col if st != "todo" else LINE, height=2).pack(fill="x", pady=(2, 0))

    def _store_card(self):
        o = self.o
        c = self.card()
        row = tk.Frame(c, bg=CARD)
        row.pack(fill="x")
        col = tk.Frame(row, bg=CARD)
        col.pack(side="left", fill="x", expand=True)
        tk.Label(col, text=f"Loja de {o.shop_owner}", bg=CARD, fg=GOLD_LT, font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        n = len(o.shop_items)
        tk.Label(col, text=f"detectada na tela · {n} {'item lido ✓' if n == 1 else 'itens lidos ✓'}", bg=CARD, fg=MUT,
                 font=("Segoe UI", 8), anchor="w").pack(fill="x")
        self.pill(row, "Dono ✎", o.shop_fix_owner)

    def _items(self):
        o = self.o
        items = o.shop_items
        if not items:
            tk.Label(self.body, text="Clique nos itens da loja no jogo: leio nome, preço e estoque sozinho.", bg=BG, fg=MUT, font=FONT,
                     wraplength=320, justify="left").pack(fill="x", padx=6, pady=6)
            return
        h = min(len(items), 4) * 50
        cv = tk.Canvas(self.body, bg=BG, height=h, highlightthickness=0, bd=0)
        inner = tk.Frame(cv, bg=BG)
        win = cv.create_window((0, 0), window=inner, anchor="nw")
        if len(items) > 4:
            sb = tk.Scrollbar(self.body, orient="vertical", command=cv.yview)
            cv.configure(yscrollcommand=sb.set)
            sb.pack(side="right", fill="y")
        cv.pack(side="left", fill="x", expand=True)
        cv.bind("<Configure>", lambda e: cv.itemconfigure(win, width=e.width))
        inner.bind("<Configure>", lambda e: cv.configure(scrollregion=cv.bbox("all")))
        cv.bind("<Enter>", lambda e: cv.bind_all("<MouseWheel>", lambda ev: cv.yview_scroll(-1 * (ev.delta // 120), "units")))
        cv.bind("<Leave>", lambda e: cv.unbind_all("<MouseWheel>"))
        for i, it in enumerate(items):
            known = it["game_item_id"] is not None
            ref = self.by_gid.get(it["game_item_id"], {})
            row = RFrame(inner, fill=CARD, outline="#5a4524" if not known else LINE, radius=10, padx=6, pady=3)
            row.pack(fill="x", pady=2)
            r = row.inner
            box = tk.Frame(r, bg=FIELD, width=30, height=30, highlightthickness=1, highlightbackground=LINE)
            box.pack(side="left")
            box.pack_propagate(False)
            if known:
                tk.Label(box, image=self.icon_fn(it["game_item_id"], 24), bg=FIELD).pack(expand=True)
            else:
                tk.Label(box, text="?", bg=FIELD, fg=AMBER, font=("Segoe UI", 11, "bold")).pack(expand=True)
            col = tk.Frame(r, bg=CARD)
            col.pack(side="left", fill="x", expand=True, padx=6)
            tk.Label(col, text=it["name"], bg=CARD, fg=rarity_color(ref.get("rar")) if known else AMBER,
                     font=("Segoe UI", 9, "bold"), anchor="w").pack(fill="x")
            sub = tk.Frame(col, bg=CARD)
            sub.pack(fill="x")
            tk.Label(sub, text=f"{it['price']:,} Ryo".replace(",", "."), bg=CARD, fg=GOLD_LT, font=("Segoe UI", 9, "bold")).pack(side="left")
            tk.Label(sub, text=f"  ×{it['quantity']}", bg=CARD, fg=MUT, font=FONT).pack(side="left")
            x = tk.Label(r, text="✕", bg=CARD, fg=MUT, cursor="hand2", font=("Segoe UI", 10))
            x.pack(side="right", padx=(4, 0))
            x.bind("<Button-1>", lambda e, i=i: o_remove(self.o, i))
            if not known:
                ch = tk.Label(r, text="escolher…", bg=CARD, fg=AMBER, cursor="hand2", font=("Segoe UI", 9, "underline"))
                ch.pack(side="right", padx=4)
                ch.bind("<Button-1>", lambda e, i=i: self.choose_item(i))

    def _point_text(self):
        o = self.o
        sp = o.shop_pos
        if o.shop_manual and isinstance(sp, tuple):
            return f"Ponto marcado: {sp[0] * 100:.0f}%, {sp[1] * 100:.0f}%"
        return "Sem ponto no mapa"

    def _buttons(self, mode):
        o = self.o
        if mode == "collect":
            self.pill(self.btns, "Terminei →", o.shop_finish, gold=True)
            self.pill(self.btns, "Cancelar", o.shop_cancel, danger=True, side="left")
        else:
            self.pill(self.btns, "Confirmar e enviar ao site", o.shop_send, gold=True)
            self.pill(self.btns, "Voltar", lambda: o.shop_set("collect"))
            self.pill(self.btns, "Cancelar", o.shop_cancel, danger=True, side="left")

    def _account(self, token):
        o = self.o
        c = self.card()
        on = shop.reading_on(o.cfg)
        tk.Label(c, text=("● conectada ao site" if token else "não conectada"), bg=CARD, fg=OK if token else MUT,
                 font=("Segoe UI", 10, "bold"), anchor="w").pack(fill="x")
        tk.Label(c, text=("Abra a loja de um jogador no jogo e use “Registrar loja”." if token and on else
                          "Leitura de lojas desligada nas Configurações (nada é lido nem enviado)." if token else
                          "Gere o código de 8 caracteres em Meu perfil > Overlay no site."),
                 bg=CARD, fg=MUT, font=("Segoe UI", 8), anchor="w", justify="left", wraplength=320).pack(fill="x", pady=(2, 4))
        if token:
            self.pill(self.btns, "Desconectar", o.disconnect_account, danger=True, side="left")
        else:
            self.pill(self.btns, "Conectar conta", o.connect_account, gold=True, side="left")

    # ---------- escolher o item de uma leitura não reconhecida ----------
    def choose_item(self, i):
        o = self.o
        it = o.shop_items[i]
        win = tk.Toplevel(o.root)
        win.title("Escolher o item")
        win.attributes("-topmost", True)
        win.configure(bg=BG)
        tk.Label(win, text=f"Li “{it['name']}”. Procure o item certo:", bg=BG, fg=GOLD_LT, font=("Segoe UI", 10, "bold")).pack(anchor="w", padx=10, pady=(8, 4))
        var = tk.StringVar(value=it["name"])
        e = tk.Entry(win, textvariable=var, bg=FIELD, fg=TXT, insertbackground=TXT, relief="flat", font=("Segoe UI", 10),
                     highlightthickness=1, highlightbackground=LINE, highlightcolor=GOLD)
        e.pack(fill="x", padx=10, ipady=3)
        lb = tk.Listbox(win, height=10, width=44, bg=FIELD, fg=TXT, selectbackground="#3a2f17", selectforeground=GOLD_LT, relief="flat",
                        highlightthickness=1, highlightbackground=LINE, font=("Segoe UI", 10), activestyle="none")
        lb.pack(fill="both", padx=10, pady=6)
        found = []

        def fill(*_):
            found[:] = shop.search_items(o.index, var.get())
            lb.delete(0, "end")
            for r in found:
                lb.insert("end", f"{r['en']}  ·  {r['pt']}")
            if found:
                lb.selection_set(0)

        def pick(*_):
            sel = lb.curselection()
            if sel:
                r = found[sel[0]]
                it["game_item_id"], it["name"] = r["g"], r["en"]
                if it.get("key"):
                    o.shop_ignored.add(it["key"])   # já resolvido: não pergunta de novo
                win.destroy()
                o.shop_refresh(f"Item ajustado: {r['en']}")
        var.trace_add("write", fill)
        lb.bind("<Double-Button-1>", pick)
        e.bind("<Return>", pick)
        row = tk.Frame(win, bg=BG)
        row.pack(fill="x", padx=10, pady=(0, 8))
        RBtn(row, "Usar este item", pick, fg="#1a1305", normal=GOLD, hot=GOLD_LT, outline=GOLD_LT, radius=14, padx=12, pady=2,
             font=("Segoe UI", 9, "bold")).pack(side="left")
        RBtn(row, "Cancelar", win.destroy, fg=TXT, normal=CARD, hot="#2a2218", outline=LINE, radius=14, padx=12, pady=2).pack(side="left", padx=6)
        fill()
        e.focus_set()


def o_remove(o, i):
    if 0 <= i < len(o.shop_items):
        row = o.shop_items.pop(i)
        if row.get("key"):
            o.shop_ignored.add(row["key"])   # dispensado: as leituras automáticas não o trazem de volta
        o.shop_last = None
        o.shop_refresh("Item removido.")
