"""Minérios no mapa-múndi do jogo. Só lê a imagem da janela; nada é injetado.

Com o mapa-múndi aberto no jogo, a imagem de cada mapa do site (4 px por tile) é procurada na captura da tela
(casamento de imagem, em vários zooms); onde acha, cada depósito de minério vira um ícone sobre o mapa, numa janela
transparente que não captura cliques. Ainda não sabe quais depósitos já foram minerados.
"""
import json, threading, time, urllib.request
import tkinter as tk

import ctypes
from ctypes import wintypes

import cv2
import mss
import numpy as np
from PIL import Image, ImageDraw, ImageFont, ImageTk

from bosstimer import atlas as atl, core

SITE = "https://nin-trade.pages.dev"
ORE_ICON = {22: 1800, 23: 1801, 24: 1802, 25: 1803, 26: 1804, 27: 1798}   # id do recurso -> item de ícone
KEY = "#010203"
MIN_SCORE = 0.75   # para achar um mapa novo
MIN_GAP = 0.08     # o pico tem de superar o 2º melhor lugar da tela por isso (textura repetida casa em vários lugares)
TRUST_SCORE = 0.65 # acima disso a posição achada vale; abaixo, algo cobre o mapa e ele fica onde estava
MIN_TRACK = 0.3    # abaixo disso o mapa é descartado na hora
LOW_TTL = 4.0      # segundos coberto antes de descartar
SEEN_TTL = 8.0     # segundos sem a busca lenta confirmar antes de descartar
# perfis de velocidade (segundos entre leituras): arrastando / parado / busca de mapas novos. Parado, qualquer perfil já cai para o ritmo lento sozinho.
SPEEDS = {"fast": {"drag": 0.015, "idle": 0.15, "disc": 0.25}, "normal": {"drag": 0.03, "idle": 0.3, "disc": 0.4}, "eco": {"drag": 0.09, "idle": 0.7, "disc": 1.0}}
TRACK_R = 120   # raio (px) da janela de busca ao acompanhar um mapa de um quadro para o outro
MIN_SIDE = 24   # lado mínimo do modelo (px, já reduzido): menor que isso casa com qualquer coisa
TTL = 24 * 3600


def _fetch(name):
    """JSON do site, com cópia em cache local (vale por 24 h; se o site não responde, usa a cópia velha)."""
    cache = core.USER / "oremap-cache"
    cache.mkdir(parents=True, exist_ok=True)
    f = cache / name.replace("/", "_")
    if f.is_file() and time.time() - f.stat().st_mtime < TTL:
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        req = urllib.request.Request(f"{SITE}/{name}", headers={"User-Agent": "Mozilla/5.0"})
        data = urllib.request.urlopen(req, timeout=20).read()
        f.write_bytes(data)
        return json.loads(data.decode("utf-8"))
    except Exception:
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
        raise


def _fetch_file(name):
    """Imagem do site em cache local, sem vencimento (as imagens dos mapas quase não mudam)."""
    f = core.USER / "oremap-cache" / name.replace("/", "_")
    if not f.is_file():
        req = urllib.request.Request(f"{SITE}/{name}", headers={"User-Agent": "Mozilla/5.0"})
        f.write_bytes(urllib.request.urlopen(req, timeout=20).read())
    return f


def _grab_gray(sct, rc):
    """Captura rápida (mss, ~3x mais rápida que o PIL) da área cliente do jogo, em tons de cinza."""
    im = sct.grab({"left": rc[0], "top": rc[1], "width": rc[2] - rc[0], "height": rc[3] - rc[1]})
    return cv2.cvtColor(np.asarray(im), cv2.COLOR_BGRA2GRAY)


def _cursor():
    """(x, y, botão esquerdo apertado) — só a posição do mouse, nada é lido do jogo."""
    pt = wintypes.POINT()
    ctypes.windll.user32.GetCursorPos(ctypes.byref(pt))
    return pt.x, pt.y, bool(ctypes.windll.user32.GetAsyncKeyState(0x01) & 0x8000)


def _has_font():
    try:
        ImageFont.truetype("segoeuib.ttf", 12)
        return True
    except Exception:
        return False


def _mask_icons(g, rects, f):
    """Apaga (cor média) as caixas dos ícones do próprio overlay na imagem g (escala f): o overlay aparece em prints, então a leitura do mapa não pode vê-lo."""
    if not rects:
        return g
    g = g.copy()
    m = int(g.mean())
    for x0, y0, x1, y1 in rects:
        g[max(0, int(y0 * f)):max(0, int(y1 * f) + 1), max(0, int(x0 * f)):max(0, int(x1 * f) + 1)] = m
    return g


def _gray(g, f):
    return cv2.resize(g, None, fx=f, fy=f, interpolation=cv2.INTER_AREA) if f != 1 else g


class OreMap:
    """Janela transparente por cima do jogo com os ícones de minério; liga/desliga por tecla."""

    def __init__(self, root, cfg, title_fn):
        self.root, self.cfg, self.title_fn = root, cfg, title_fn
        self.on = False
        self.top = None
        self.cv = None
        self.maps = []       # {name, tw, th, img (cinza, 4 px/tile), ores [(x, y, rid)]}
        self.icons = {}      # (rid, tamanho) -> PhotoImage
        self.state = None    # (px por tile, [(origem x, origem y, mapa)], origem da janela x, y, largura, altura)
        self.status = "carregando dados..."
        self.found = []      # mapas achados pela busca lenta
        self.extra_rects = []  # retângulos de tela das janelas do programa (o Dock atualiza)
        self.item_rects = []   # caixas dos ícones desenhados (px do jogo): saem da leitura da imagem, porque o overlay aparece em prints
        self.clip_right = None  # x a partir do qual o painel do jogo cobre o mapa: nada é desenhado ali
        self.atlas = None    # dados do site (definido pelo Dock)
        self.gate = None     # função: True quando o mapa-múndi está aberto (o Dock decide)
        self.layers = None   # (BooleanVar minérios, BooleanVar monstros)
        self._chips = {}
        self._tcache = {}
        self.drag_k = 1.0   # px que o mapa anda por px do mouse ao arrastar
        self._items = []    # itens do canvas, reaproveitados entre quadros
        self._sig = None
        self._geo = ""
        self._reset = False
        self.found_t = 0
        self.by_gid = {}
        self.P = {}            # componente -> [px, py]: onde o mundo do jogo está na tela agora
        self._streak = {}
        self._pcur = None
        self._layout_dirty = False
        self._saved_at = 0.0
        self._load_layout()
        self._active = True   # False quando nada se mexe: o desenho também desacelera
        self.ready = False
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        """Espera o atlas (dados do site) e monta a lista de mapas do mundo que têm minério ou mobs, com a imagem de cada um."""
        try:
            while self.atlas is None or not (self.atlas.ready or self.atlas.error):
                time.sleep(0.3)
            if self.atlas.error:
                self.status = f"sem dados do site ({self.atlas.error})"
                return
            out = []
            for gid, wm in self.atlas.world_maps.items():
                info = self.atlas.maps.get(gid)
                if not info:
                    continue
                ores = [(x, y, rid) for rid, lst in info.get("ore_pos", {}).items() for x, y in lst]
                if not ores and not info["mobs"]:
                    continue
                path = atl.fetch_file("mundo/" + wm["image"])
                img = np.array(Image.open(path).convert("L"))
                out.append({"name": wm["name"], "gid": gid, "tw": wm["tilesW"], "th": wm["tilesH"], "img": img, "ores": ores, "mobs": info["mobs"]})
            self.maps = out
            self.by_gid = {m["gid"]: m for m in out}
            self.ready = True
            self.status = f"{len(out)} mapas com minério ou monstros"
        except Exception as e:
            self.status = f"sem dados do site ({e.__class__.__name__})"

    def prof(self):
        return SPEEDS.get(self.cfg.get("oremap_speed", "normal"), SPEEDS["normal"])

    def reload(self):
        """Botão de recarregar: esquece o que foi achado e o que está desenhado; tudo é lido de novo do zero."""
        self._reset = True
        self.found = []
        self.state = None
        self._sig = None
        self._chips.clear()
        self.icons.clear()

    def reload_icons(self):
        self.icons.clear()
        self._chips.clear()
        self._sig = None

    # ---------- liga/desliga ----------
    def toggle(self):
        self.on = not self.on
        if self.on:
            self._open()
        else:
            self._close()
        return self.on

    def _open(self):
        t = self.top = tk.Toplevel(self.root)
        t.overrideredirect(True)
        t.attributes("-topmost", True, "-transparentcolor", KEY)
        t.configure(bg=KEY)
        self.cv = tk.Canvas(t, bg=KEY, highlightthickness=0)
        self.cv.pack(fill="both", expand=True)
        t.geometry("1x1+0+0")
        t.update_idletasks()
        hwnd = core.user32.GetParent(t.winfo_id()) or t.winfo_id()
        # clique atravessa a janela: WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOOLWINDOW
        ex = core.user32.GetWindowLongW(hwnd, -20)
        core.user32.SetWindowLongW(hwnd, -20, ex | 0x80000 | 0x20 | 0x80)
        self.state = None
        self._geo = ""
        threading.Thread(target=self._discover, daemon=True).start()
        threading.Thread(target=self._follow, daemon=True).start()
        self._tick()

    def _close(self):
        self.on = False
        if self.top is not None:
            try:
                self.top.destroy()
            except tk.TclError:
                pass
        self.top = self.cv = None
        self.state = None

    # ---------- casamento de imagem (threads) ----------
    def _tmpl(self, m, s, f):
        k = (m["name"], s, f)
        t = self._tcache.get(k)
        if t is None:
            tw, th = int(m["tw"] * s * f), int(m["th"] * s * f)
            t = cv2.resize(m["img"], (tw, th), interpolation=cv2.INTER_AREA) if tw >= MIN_SIDE and th >= MIN_SIDE else False
            if t is not False and t.std() < 6:
                t = False   # imagem lisa casa com qualquer lugar
            self._tcache[k] = t
        return t

    def _match(self, gray, s, maps):
        """Procura cada mapa na captura inteira com s px por tile. Devolve [(origem x, origem y, mapa)] em px da captura.
        Só aceita pico alto E isolado: textura repetida (caverna, mar) dá vários picos parecidos e casaria com qualquer lugar."""
        f = 0.5
        g = _gray(gray, f)
        hits = []
        for m in maps:
            t = self._tmpl(m, s, f)
            if t is False or t.shape[1] >= g.shape[1] or t.shape[0] >= g.shape[0]:
                continue
            r = cv2.matchTemplate(g, t, cv2.TM_CCOEFF_NORMED)
            _, mx, _, loc = cv2.minMaxLoc(r)
            if mx < MIN_SCORE:
                continue
            r2 = r.copy()
            hh, ww = t.shape[0] // 2, t.shape[1] // 2
            r2[max(0, loc[1] - hh):loc[1] + hh + 1, max(0, loc[0] - ww):loc[0] + ww + 1] = -1
            if mx - float(r2.max()) < MIN_GAP:
                continue   # outro lugar da tela também casa quase igual: ambíguo, não confia
            hits.append((loc[0] / f, loc[1] / f, m))
        return hits

    def _track(self, g, s, hit):
        """Reencontra um mapa já visto numa janela pequena em volta da última posição (rápido: acompanha o arrasto).
        Devolve (x, y, mapa, nota) — a nota é baixa quando algo (tooltip, janela) cobre o mapa — ou None se saiu da tela."""
        f = 0.5
        x, y, m = hit[:3]
        t = self._tmpl(m, s, f)
        if t is False:
            return None
        r = int(TRACK_R * f)
        cx, cy = int(x * f), int(y * f)
        x0, y0 = max(0, cx - r), max(0, cy - r)
        x1, y1 = min(g.shape[1], cx + t.shape[1] + r), min(g.shape[0], cy + t.shape[0] + r)
        if x1 - x0 <= t.shape[1] or y1 - y0 <= t.shape[0]:
            return None   # saiu da tela
        _, mx, _, loc = cv2.minMaxLoc(cv2.matchTemplate(g[y0:y1, x0:x1], t, cv2.TM_CCOEFF_NORMED))
        return (x0 + loc[0]) / f, (y0 + loc[1]) / f, m, mx

    def _discover(self):
        """Thread lenta: acha os mapas com minério que aparecem na tela (casamento na captura inteira)."""
        s = float(self.cfg.get("oremap_zoom", 4.0))
        sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        while self.on:
            try:
                hwnd = core.find_window(self.title_fn())
                rc = core.client_rect(hwnd) if hwnd and self.ready and (self.gate is None or self.gate()) else None
                if rc is None:
                    self.found = []
                    time.sleep(1)
                    continue
                self.found = self._match(_mask_icons(_grab_gray(sct, rc), list(self.item_rects), 1.0), s, self.maps)
                self.found_t = time.time()
                time.sleep(self.prof()["disc"] if self.found else 1.0)   # mapa fechado: não gasta CPU à toa
            except Exception as e:
                self.status = f"erro: {e.__class__.__name__}: {e}"
                time.sleep(1)

    def _follow(self):
        """Thread rápida: a cada quadro, recalcula a posição dos mapas já vistos, então os ícones andam junto com o arrasto.
        Nota baixa (algo por cima) NÃO move o mapa: ele fica onde estava; sem confirmação da busca lenta por muito tempo, é descartado."""
        s = float(self.cfg.get("oremap_zoom", 4.0))
        sct = mss.MSS() if hasattr(mss, "MSS") else mss.mss()
        tracked, prev, idle, meta = [], None, 0, {}
        pg, hann = None, None   # quadro anterior (1/4 da resolução) para medir o deslocamento do mapa inteiro
        while self.on:
            t0 = time.time()
            try:
                if self._reset:
                    tracked, prev, idle, meta, self._reset = [], None, 0, {}, False
                    pg = None
                    self.P.clear()
                    self._streak.clear()
                    self._pcur = None
                hwnd = core.find_window(self.title_fn())
                rc = core.client_rect(hwnd) if hwnd and (self.gate is None or self.gate()) else None
                cur = _cursor()   # posição do mouse no instante da captura: o desenho compensa o arrasto que acontece depois dela
                if rc is None:
                    self.state, tracked, prev, meta = None, [], None, {}
                    self.P.clear()
                    self._streak.clear()
                    self._pcur = None
                    time.sleep(0.5)
                    continue
                g = _mask_icons(_gray(_grab_gray(sct, rc), 0.5), list(self.item_rects), 0.5)
                # deslocamento do mapa inteiro entre este quadro e o anterior (correlação de fase): acompanha arrasto rápido e a inércia
                # depois de soltar o botão, sem depender do mouse nem de janelas de busca pequenas
                shift = None
                q = cv2.resize(g, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA).astype(np.float32)
                for x0, y0, x1, y1 in self._ui_rects(rc):   # interface parada (legenda, busca, janelas do programa) puxaria o resultado para zero
                    q[max(0, y0 // 4):max(0, y1 // 4), max(0, x0 // 4):max(0, x1 // 4)] = q.mean()
                if pg is not None and pg.shape == q.shape:
                    if hann is None or hann.shape != q.shape:
                        hann = cv2.createHanningWindow((q.shape[1], q.shape[0]), cv2.CV_32F)
                    (sdx, sdy), resp = cv2.phaseCorrelate(pg, q, hann)
                    if resp > 0.12 and abs(sdx) < q.shape[1] * 0.45 and abs(sdy) < q.shape[0] * 0.45:
                        shift = (sdx * 4.0, sdy * 4.0)
                pg = q
                sx, sy = shift if shift else (0.0, 0.0)
                now = time.time()
                old = {h[2]["name"]: h for h in tracked}
                found_names = {h[2]["name"] for h in self.found}
                kept, conf_names = [], set()
                for h in tracked:
                    r = self._track(g, s, (h[0] + sx, h[1] + sy, h[2]))   # procura onde o mapa deve estar depois do deslocamento
                    mt = meta.setdefault(h[2]["name"], {"seen": now, "low": None})
                    if r is None:
                        continue
                    x, y, m, sc = r
                    if h[2]["name"] in found_names:
                        mt["seen"] = now
                    if sc >= TRUST_SCORE:
                        mt["low"] = None
                        conf_names.add(m["name"])
                        kept.append((x, y, m))
                    else:   # coberto: segura a posição anterior; some se ficar assim por muito tempo ou a busca lenta não o confirma mais
                        mt["low"] = mt["low"] or now
                        if now - mt["low"] > LOW_TTL or sc < MIN_TRACK or now - mt["seen"] > SEEN_TTL:
                            continue
                        kept.append((h[0] + sx, h[1] + sy, h[2]))
                tracked = kept
                moved = cur[2] or any(abs(h[0] - old[h[2]["name"]][0]) + abs(h[1] - old[h[2]["name"]][1]) > 0.5 for h in tracked if h[2]["name"] in old)
                idle = 0 if moved else idle + 1
                # quanto o mapa anda por pixel de mouse durante o arrasto (normalmente 1:1): aprende na hora
                if prev and cur[2] and prev[2]:
                    dcx, dcy = cur[0] - prev[0], cur[1] - prev[1]
                    if dcx * dcx + dcy * dcy > 225:
                        for h in tracked:
                            o = old.get(h[2]["name"])
                            if o:
                                k = ((h[0] - o[0]) * dcx + (h[1] - o[1]) * dcy) / (dcx * dcx + dcy * dcy)
                                self.drag_k = min(1.5, max(0.5, 0.7 * self.drag_k + 0.3 * k))
                                break
                prev = cur
                have = {h[2]["name"] for h in tracked}
                for h in list(self.found):
                    if h[2]["name"] not in have:
                        r = self._track(g, s, h)   # a posição da busca lenta pode estar velha: confere/ajusta na hora
                        if r and r[3] >= MIN_SCORE:
                            tracked.append(r[:3])
                            conf_names.add(h[2]["name"])
                            meta[h[2]["name"]] = {"seen": now, "low": None}
                conf = [t for t in tracked if t[2]["name"] in conf_names]
                held = [t for t in tracked if t[2]["name"] not in conf_names]   # cobertos (tooltip etc.): não votam na posição do mundo
                conf, items, dropped = self._fuse(conf, held, cur, now, rc[2] - rc[0], rc[3] - rc[1], s, shift)
                tracked = conf + [t for t in held if t[2]["gid"] not in dropped]
                if self._layout_dirty and now - self._saved_at > 8:
                    self._saved_at = now
                    self._save_layout()
                self.state = (s, items, rc[0], rc[1], rc[2] - rc[0], rc[3] - rc[1], cur) if items else None
                if self.cfg.get("oremap_debug") and now - getattr(self, "_dbg_t", 0) > 0.5:
                    self._dbg_t = now
                    from bosstimer import app
                    app.log(f"P={ {c: [round(v[0]), round(v[1])] for c, v in self.P.items()} } votos={len(conf)} achados={len(self.found)} rastreados={len(tracked)} shift={shift and [round(shift[0]), round(shift[1])]}")
                self.status = f"{len(items)} mapas na camada ({len(tracked)} vistos, {len(self.layout)} conhecidos)" if items else "mapa-múndi fechado"
            except Exception as e:
                self.state, self.status = None, f"erro: {e.__class__.__name__}: {e}"
            self._active = idle < 4
            p = self.prof()
            time.sleep(max(0.005, (p["drag"] if idle < 4 else p["idle"]) - (time.time() - t0)))

    # ---------- camada gigante: o layout do mapa-múndi do jogo, aprendido e guardado ----------
    def _load_layout(self):
        """layout[gid] = [componente, wx, wy]: posição de cada mapa no mundo do jogo, em px (4 por tile), relativa ao componente.
        Um componente é um grupo de mapas vistos juntos na tela; quando dois grupos aparecem na mesma tela, viram um só."""
        self.layout, self._next_comp = {}, 1
        try:
            d = json.loads((core.USER / "worldlayout.json").read_text(encoding="utf-8"))
            self.layout = {int(g): [int(v[0]), float(v[1]), float(v[2])] for g, v in d.get("maps", {}).items()}
            self._next_comp = int(d.get("next", 1))
        except Exception:
            try:   # sem layout aprendido: usa o que vem com o programa (varredura feita por captura de tela; ver tools/)
                d = json.loads((core.ROOT / "data" / "layout-mundo.json").read_text(encoding="utf-8"))
                self.layout = {int(g): [1, float(v[0]), float(v[1])] for g, v in d["mapas"].items()}
                self._next_comp = 2
            except Exception:
                pass

    def _save_layout(self):
        try:
            (core.USER / "worldlayout.json").write_text(json.dumps({"next": self._next_comp, "maps": {str(g): v for g, v in self.layout.items()}}), encoding="utf-8")
            self._layout_dirty = False
        except Exception:
            pass

    @staticmethod
    def _median(v):
        v = sorted(v)
        return v[len(v) // 2]

    def _fuse(self, tracked, held, cur, now, w, h, s, shift=None):
        """Junta o que a imagem achou (mapas acompanhados) com o layout aprendido.
        - Cada mapa já conhecido vota na posição P do mundo na tela; o voto discordante é um falso positivo e é descartado.
        - Mapa novo e estável (3 quadros) entra no layout.
        - Com P, desenha TODOS os mapas conhecidos do componente, mesmo os que nunca foram achados nesta sessão: é a camada gigante.
        - Sem nenhum mapa visível (arrastou tudo para fora), P segue o mouse enquanto o botão está apertado."""
        L = self.layout
        votes = {}
        for x, y, m in tracked:
            e = L.get(m["gid"])
            if e:
                votes.setdefault(e[0], []).append((x - e[1], y - e[2], m))
        newP, dropped = {}, set()
        for c, lst in votes.items():
            mx, my = self._median([v[0] for v in lst]), self._median([v[1] for v in lst])
            good = [v for v in lst if abs(v[0] - mx) <= 6 and abs(v[1] - my) <= 6]
            newP[c] = (self._median([v[0] for v in good]), self._median([v[1] for v in good]))
            dropped |= {v[2]["gid"] for v in lst if v not in good}
        tracked = [t for t in tracked if t[2]["gid"] not in dropped]
        for g in dropped:
            self._streak.pop(g, None)
        # dois componentes na mesma tela: funde o menor no maior (world_a = world_b + P_b − P_a)
        if len(newP) > 1:
            a = max(newP, key=lambda c: len(votes[c]))
            for b in [c for c in newP if c != a]:
                dx, dy = newP[b][0] - newP[a][0], newP[b][1] - newP[a][1]
                for e in L.values():
                    if e[0] == b:
                        e[0], e[1], e[2] = a, e[1] + dx, e[2] + dy
                del newP[b]
                self.P.pop(b, None)
            self._layout_dirty = True
        dx_cur = dy_cur = 0.0
        if shift is not None:
            dx_cur, dy_cur = shift   # medido na imagem (vale também para a inércia do mapa depois de soltar)
        elif self._pcur and cur[2] and self._pcur[2]:
            dx_cur, dy_cur = (cur[0] - self._pcur[0]) * self.drag_k, (cur[1] - self._pcur[1]) * self.drag_k
        self._pcur = cur
        for c in list(self.P):
            if c in newP:
                self.P[c] = [newP[c][0], newP[c][1]]
            else:   # sem voto neste quadro: o mapa só anda se o usuário arrasta
                self.P[c][0] += dx_cur
                self.P[c][1] += dy_cur
        for c, p in newP.items():
            self.P[c] = [p[0], p[1]]
        # mapas novos e estáveis entram no layout
        best = max(newP, key=lambda c: len(votes[c])) if newP else None
        for x, y, m in tracked:
            g = m["gid"]
            if g in L:
                continue
            self._streak[g] = self._streak.get(g, 0) + 1
            if self._streak[g] < 3:
                continue
            if best is None:
                best = self._next_comp
                self._next_comp += 1
                self.P[best] = [0.0, 0.0]
            P = self.P[best]
            L[g] = [best, x - P[0], y - P[1]]
            self._layout_dirty = True
        # o que desenhar: todo mapa conhecido (com dados) dos componentes que têm P e que cai na tela, mais os recém-achados
        items, seen = [], set()
        for g, e in L.items():
            P = self.P.get(e[0])
            m = self.by_gid.get(g)
            if P is None or m is None:
                continue
            x0, y0 = e[1] + P[0], e[2] + P[1]
            if x0 < w + 40 and y0 < h + 40 and x0 + m["tw"] * s > -40 and y0 + m["th"] * s > -40:
                items.append((x0, y0, m))
                seen.add(g)
        for t in tracked:
            if t[2]["gid"] not in seen:
                items.append(t)
        for t in held:   # coberto e sem posição no layout: fica onde estava; com layout, a posição vem do mundo
            if t[2]["gid"] not in seen and t[2]["gid"] not in L and t[2]["gid"] not in dropped:
                items.append(t)
        return tracked, items, dropped

    def _ui_rects(self, rc):
        """Retângulos de interface parada, em px do jogo: legenda, busca, barras, botões e janelas do programa."""
        r = [(0, 0, 330, 70), (0, 850, 330, 1081), (750, 0, 1250, 60), (1840, 0, 1921, 60), (1840, 830, 1921, 1081)]
        extra = list(core.MASKS) + list(self.extra_rects)   # extra_rects: janelas do Dock, atualizadas pela thread da interface
        return r + [(a - rc[0], b - rc[1], c - rc[0], d - rc[1]) for a, b, c, d in extra] + list(self.item_rects)

    def _icon(self, rid, size):
        """Minério: quadrado de cantos arredondados, escuro, com borda dourada e o ícone do item dentro (desenhado em 4x e reduzido para suavizar)."""
        k = (rid, size)
        if k not in self.icons:
            try:
                ss = 4
                d = size + 4
                big = Image.new("RGBA", (d * ss, d * ss), (0, 0, 0, 0))
                dr = ImageDraw.Draw(big)
                dr.rounded_rectangle((0, 0, d * ss - 1, d * ss - 1), radius=int(d * 0.24 * ss), fill=(14, 15, 20, 232), outline=(232, 176, 74, 255), width=2 * ss)
                bg = big.resize((d, d), Image.LANCZOS)
                ic = atl.item_image(ORE_ICON[rid], None)
                if ic is None:
                    ic = Image.open(core.ROOT / "data" / "item_icons" / f"{ORE_ICON[rid]}.png").convert("RGBA")
                inner = int(size * 0.74)
                bg.alpha_composite(atl.fit(ic, (inner, inner)), ((d - inner) // 2, (d - inner) // 2))
                self.icons[k] = ImageTk.PhotoImage(bg)
            except Exception:
                self.icons[k] = None
        return self.icons[k]

    def _chip(self, m):
        """Selo de monstros de um mapa: cartão arredondado e translúcido, cada mob num quadro redondo com a foto sem deformar e ×N ao lado."""
        f = max(0.5, float(self.cfg.get("oremap_icon_scale", 100)) / 100)   # o "tamanho dos ícones" das configurações vale também para os monstros
        key = (m["gid"], round(f, 2))
        if key in self._chips:
            return self._chips[key]
        ss = 3
        font = ImageFont.truetype("segoeuib.ttf", max(8, int(14 * f * ss))) if _has_font() else ImageFont.load_default()
        mobs = m["mobs"][:6]
        extra = len(m["mobs"]) - len(mobs)
        cells = []
        for mob, qty in mobs:
            txt = f"×{qty}"
            cells.append((atl.mob_image(mob["npc"], None), txt, int(font.getlength(txt))))
        box, gap, pad = int(34 * f * ss), int(5 * f * ss), int(8 * f * ss)
        per_row = 3
        rows = [cells[i:i + per_row] for i in range(0, len(cells), per_row)]
        row_w = lambda r: sum(box + gap + tw + int(12 * f * ss) for _, _, tw in r) - int(12 * f * ss)
        w = max(row_w(r) for r in rows) + 2 * pad
        rh = box + int(6 * f * ss)
        h = rh * len(rows) + 2 * pad - int(6 * f * ss) + (int(16 * f * ss) if extra > 0 else 0)
        im = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(im)
        d.rounded_rectangle((0, 0, w - 1, h - 1), radius=int(14 * f * ss), fill=(14, 13, 20, 214), outline=(214, 170, 255, 235), width=2 * ss)
        for ri, r in enumerate(rows):
            x, y = pad, pad + ri * rh
            for ic, txt, tw in r:
                d.rounded_rectangle((x, y, x + box, y + box), radius=int(9 * f * ss), fill=(6, 6, 9, 235), outline=(70, 62, 90, 255), width=ss)
                if ic is not None:
                    fi = atl.fit(ic, (box - int(8 * f * ss), box - int(8 * f * ss)))
                    im.alpha_composite(fi, (x + int(4 * f * ss), y + int(4 * f * ss)))
                d.text((x + box + gap, y + box // 2), txt, fill=(255, 213, 138, 255), font=font, anchor="lm")
                x += box + gap + tw + int(12 * f * ss)
        if extra > 0:
            d.text((w // 2, h - int(9 * f * ss)), f"+{extra}", fill=(200, 200, 210, 255), font=font, anchor="mm")
        ph = ImageTk.PhotoImage(im.resize((w // ss, h // ss), Image.LANCZOS))
        self._chips[key] = ph
        return ph

    # ---------- desenho (thread da interface) ----------
    def _tick(self):
        if not self.on or self.top is None:
            return
        try:
            self._paint()
        except Exception:
            pass
        self.root.after(10 if self._active else 80, self._tick)   # parado: redesenha pouco

    def _paint(self):
        st = self.state
        cv = self.cv
        if not st:
            if self._items:
                cv.delete("all")
                self._items, self._sig = [], None
                self.item_rects = []
            if self._geo != "1x1+0+0":
                self._geo = "1x1+0+0"
                self.top.geometry(self._geo)
            return
        s, hits, ox, oy, w, h, cur0 = st
        geo = f"{w}x{h}+{ox}+{oy}"
        if geo != self._geo:
            self._geo = geo
            self.top.geometry(geo)
        dx = dy = 0.0
        cx, cy, down = _cursor()
        if down and cur0[2]:   # arrastando: desloca pelo quanto o mouse andou desde a captura (zero atraso)
            dx, dy = (cx - cur0[0]) * self.drag_k, (cy - cur0[1]) * self.drag_k
        size = int(max(14, min(44, (8 + s * 4) * float(self.cfg.get("oremap_icon_scale", 100)) / 100)))
        ores_on = self.layers[0].get() if self.layers else True
        mobs_on = self.layers[1].get() if self.layers else True
        pts = []   # (x, y, chave, fábrica da imagem)
        for x0, y0, m in hits:
            if ores_on:
                for i, (x, y, rid) in enumerate(m["ores"]):
                    pts.append((x0 + (x + 0.5) * s + dx, y0 + (y + 0.5) * s + dy, ("o", m["gid"], i, rid, size), lambda rid=rid: self._icon(rid, size)))
            if mobs_on and m["mobs"]:
                pts.append((x0 + m["tw"] * s / 2 + dx, y0 + m["th"] * s / 2 + dy, ("m", m["gid"]), lambda m=m: self._chip(m)))
        if self.clip_right is not None:
            pts = [p for p in pts if p[0] < self.clip_right]
        sig = tuple(p[2] for p in pts)
        if sig != self._sig:   # mudou o conjunto de itens: refaz; senão só move os existentes
            cv.delete("all")
            self._items = [cv.create_image(px, py, image=mk()) for px, py, _, mk in pts]
            self._sig = sig
            if self.cfg.get("oremap_debug"):
                from bosstimer import app
                app.log(f"overlay: {len(pts)} itens, janela {w}x{h}+{ox}+{oy}, escala {s}, mapas {[m['name'] for _, _, m in hits][:6]}")
        else:
            for it, (px, py, _, _) in zip(self._items, pts):
                cv.coords(it, px, py)
        self.item_rects = [tuple(int(v) for v in cv.bbox(it)) for it in self._items if cv.bbox(it)]
