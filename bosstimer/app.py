"""Overlay de respawn de bosses. Só lê a imagem da janela do jogo (captura de tela); nada é injetado.

Uso:  python -m bosstimer.app              (overlay)
      python -m bosstimer.app --calibrate  (salva debug/frame.png e debug/mapa.png, mostra o mapa lido e as pontuações)
"""
import json
import sys
import threading
import time
from pathlib import Path

from bosstimer import core, room

ROOT = core.ROOT
SITE = "https://nin-trade.pages.dev"
CONFIG = core.USER / "config.json"
DEFAULTS = {
    "room": "",
    "client_id": "",
    "window_title": "Nin Online",
    "map_roi": [0.0, 0.545, 0.16, 0.055],   # nome do mapa (canto inferior esquerdo): x, y, largura, altura em frações da janela
    "boss_roi": [0.42, 0.008, 0.25, 0.075], # painel de vida do boss (topo, centro)
    "trigger_points": [[500, 0.95], [2000, 0.60], [8000, 0.20]],   # [vida máxima do boss, % da barra em que o timer começa]; entre os pontos interpola
    "panel_gap": 1.5,                 # segundos sem barra para considerar que o painel sumiu
    "bar_full_frac": 0.2363,          # largura da barra cheia / largura da janela (calibrar.bat mostra a medida)
    "fast_interval": 0.25,            # intervalo de leitura enquanto há painel de boss na tela
    "use_sprites": False,             # cadáver por imagem (experimental, pode confundir bosses parecidos)
    "scales": [1.0, 1.1, 1.25],   # tamanho do sprite na tela em relação ao arquivo do jogo (zoom)
    "threshold": 0.72,
    "hits_needed": 2,                 # vezes que o cadáver precisa ser visto dentro de hit_window antes de contar
    "hit_window": 40,
    "boss_budget": 6,                 # bosses testados por varredura quando o mapa não está na lista do site
    "scan_interval": 1.0,
    "map_interval": 3.0,
    "sound": True,
    "oremap_key": "f9",               # liga/desliga os minérios sobre o mapa-múndi do jogo (f8..f12, insert, home, end, pause ou off)
    "oremap_auto": True,              # overlay do mapa-múndi sempre ligado (aparece sozinho quando o mapa abre no jogo)
    "layer_ores": True,               # camadas visíveis no mapa-múndi
    "layer_mobs": True,
    "oremap_zoom": 4.0,               # px por tile do mapa-múndi do jogo (abre sempre no mesmo zoom)
    "toggle_key": "insert",           # mostra/esconde a janelinha (insert, home, end, pause, f8..f12 ou off)
    "start_hidden": False,            # abre já escondido na bandeja do relógio
    "ui_scale": 100,                  # tamanho da janelinha (%)
    "topmost": True,                  # sempre por cima do jogo
    "show_live": True,                # mostra a vida do boss selecionado
    "drops_key": "shift",             # tecla que mostra os drops do boss sob o mouse: shift, ctrl, alt ou off
    "item_key": "shift",              # tecla que mostra a info do item do jogo sob o mouse
    "info_lang": "pt",                # idioma da descrição do item: pt ou en
    "near_seconds": 60,               # faltando menos que isto o timer fica âmbar
    "opacity": 88,                    # transparência da janelinha (35 a 100)
    "shop_token": "",                 # segredo da conta do site (Conectar conta); nunca vai para o log
    "shop_title_roi": None,           # região do título da loja (x, y, largura, altura em frações da janela); None = janela toda
    "shop_panel_roi": None,           # região do painel do item selecionado; None = janela toda
    "pos": "+40+200",
}


def log(msg):
    """Registro em bosstimer.log para diagnosticar a detecção."""
    try:
        with open(core.USER / "bosstimer.log", "a", encoding="utf-8") as f:
            f.write(time.strftime("%H:%M:%S ") + msg + "\n")
    except Exception:
        pass


def load_config():
    cfg = dict(DEFAULTS)
    try:
        cfg.update(json.loads(CONFIG.read_text(encoding="utf-8")))
    except Exception:
        pass
    if not cfg.get("client_id"):
        import uuid
        cfg["client_id"] = "ovl-" + uuid.uuid4().hex[:8]
    CONFIG.write_text(json.dumps(cfg, indent=1), encoding="utf-8")
    return cfg


def load_data():
    bosses = json.loads((ROOT / "data" / "bosses.json").read_text(encoding="utf-8"))
    maps = json.loads((ROOT / "data" / "maps.json").read_text(encoding="utf-8"))
    return bosses, maps


def candidates(bosses, map_name, known_maps):
    """Bosses que nascem no mapa atual (ou sem mapa cadastrado). Mapa fora da lista do site: todos."""
    if not map_name:
        return []
    if map_name not in known_maps:
        return bosses
    return [b for b in bosses if not b["maps"] or map_name in b["maps"]]


class Scanner(threading.Thread):
    def __init__(self, cfg, bosses, maps, timers, on_change):
        super().__init__(daemon=True)
        self.cfg, self.bosses, self.timers, self.on_change = cfg, bosses, timers, on_change
        self.reader = core.MapReader(maps)
        self.det = None   # detecção por sprite (opcional) só é criada se ligada: precisa do OpenCV
        self.map_name, self.map_raw, self.status = None, "", "procurando o jogo"
        self.hits = {}
        self.panel = None
        self.fast = False
        self.names = sorted({b['name'].lower() for b in bosses})
        self._map_t = 0
        self._rr = 0
        self._map_cand = None

    def run(self):
        cfg = self.cfg
        while True:
            try:
                self.step()
            except Exception as e:
                self.status = f"erro: {e.__class__.__name__}"
            time.sleep(cfg["fast_interval"] if self.fast else cfg["scan_interval"])

    def step(self):
        hwnd = core.find_window(self.cfg["window_title"])
        frame = core.grab_client(hwnd)
        if frame is None:
            self.status = "jogo não encontrado ou minimizado"
            return
        now = time.time()
        if now - self._map_t > self.cfg["map_interval"]:
            self._map_t = now
            name, raw = self.reader.read(frame, self.cfg["map_roi"])
            self.map_raw = raw
            # mapa da lista do site vale na hora; texto fora da lista só depois de lido igual duas vezes
            if name and len(name) > 3 and (name in self.reader.known or name == self._map_cand):
                if name != self.map_name:
                    log(f"mapa: {name}")
                self.map_name = name
            self._map_cand = name
        if not self.map_name:
            self.status = f"mapa não reconhecido ({self.map_raw or 'sem texto'})"
            return
        self.status = "lendo a tela"
        self.check_panel(frame, now)
        if self.cfg["use_sprites"]:
            self.check_sprites(frame, now)

    def trigger_ratio(self, hp):
        """Barra (fração) em que o timer começa, conforme a vida máxima do boss."""
        pts = sorted(self.cfg["trigger_points"])
        if hp <= pts[0][0]:
            return pts[0][1]
        for (h0, r0), (h1, r1) in zip(pts, pts[1:]):
            if hp <= h1:
                return r0 + (r1 - r0) * (hp - h0) / (h1 - h0)
        return pts[-1][1]

    def check_panel(self, frame, now):
        """Painel de vida do boss (topo). O timer começa quando a barra chega ao ponto definido para a vida do boss
        (boss fraco: no primeiro dano; boss forte: mais perto da morte), sem esperar o painel sumir."""
        width = core.read_boss_bar(frame, self.cfg["boss_roi"])
        last = self.panel
        if width is not None:
            full = self.cfg["bar_full_frac"] * frame.width
            ratio = max(0.0, min(1.0, width / full)) if full else 1.0
            name = last["name"] if last else None
            if name is None or now - last.get("name_t", 0) > 3:
                name = core.read_boss_name(frame, self.cfg["boss_roi"], self.names) or name
            fired = last["fired"] if last else False
            if not last:
                log(f"painel apareceu: {name} barra {ratio:.0%} (mapa {self.map_name})")
            seen = last["seen"] if last else False
            if name and not seen and self.map_name:
                b = self._boss(name, self.map_name)
                if b:
                    seen = True
                    if self.timers.seen(b, self.map_name):
                        log(f"avistado: {b['name']} em {self.map_name} (fica na lista até morrer, play ou x)")
                        self.on_change(b)
            if name and not fired:
                b = self._boss(name, self.map_name)
                if b and ratio <= self.trigger_ratio(b.get("hp", 0)):
                    fired = True
                    log(f"gatilho: {name} (vida {b.get('hp')}) barra {ratio:.0%} <= {self.trigger_ratio(b.get('hp', 0)):.0%}")
                    self._dead(name, self.map_name)
            self.panel = {"name": name, "ratio": ratio, "t": now, "name_t": now if name else 0, "map": self.map_name, "fired": fired, "seen": seen}
            self.fast = True
            return
        if last and now - last["t"] <= self.cfg["panel_gap"]:
            return   # pode ser só um quadro sem barra; espera o painel voltar
        if last:
            self.panel = None
            self.fast = False
            log(f"painel sumiu: {last['name']} última barra {last['ratio']:.0%}{' (timer já iniciado)' if last['fired'] else ''}")

    def _boss(self, name, map_name):
        opts = [b for b in self.bosses if b["name"].lower() == name]
        return next((x for x in opts if map_name in x["maps"]), opts[0] if opts else None)

    def _dead(self, name, map_name):
        b = self._boss(name, map_name)
        ok = bool(b and self.timers.died(b, map_name))
        log(f"morte: {name} em {map_name} -> {'timer iniciado' if ok else 'ignorada (boss desconhecido ou já contando)'}")
        if ok:
            self.on_change(b)

    def check_sprites(self, frame, now):
        """Extra (desligado por padrão): cadáver por imagem. Confunde bosses de formato parecido."""
        if self.det is None:
            self.det = core.Detector(self.bosses, ROOT / "sprites", self.cfg["scales"])
        small = self.det.prepare(frame)
        cands = candidates(self.bosses, self.map_name, self.reader.known)
        budget = self.cfg["boss_budget"]
        if len(cands) > budget:
            start = self._rr % len(cands)
            cands = (cands + cands)[start:start + budget]
            self._rr += budget
        for b in cands:
            score, _ = self.det.best(small, b["id"])
            lst = [t for t in self.hits.get(b["id"], []) if now - t < self.cfg["hit_window"]]
            if score >= self.cfg["threshold"]:
                lst.append(now)
                if len(lst) >= self.cfg["hits_needed"] and self.timers.died(b, self.map_name):
                    self.on_change(b)
            self.hits[b["id"]] = lst


def calibrate(cfg, bosses, maps):
    (core.USER / "debug").mkdir(exist_ok=True)
    hwnd = core.find_window(cfg["window_title"])
    frame = core.grab_client(hwnd)
    if frame is None:
        print("Janela do jogo não encontrada/minimizada. Deixe o jogo visível e tente de novo.")
        return
    frame.save(core.USER / "debug" / "frame.png")
    core.crop_rel(frame, cfg["map_roi"]).save(core.USER / "debug" / "mapa.png")
    core.crop_rel(frame, cfg["boss_roi"]).save(core.USER / "debug" / "painel-boss.png")
    name, raw = core.MapReader(maps).read(frame, cfg["map_roi"])
    print("janela:", frame.size, "| OCR do mapa:", repr(raw), "| mapa reconhecido:", name)
    names = sorted({b["name"].lower() for b in bosses})
    w = core.read_boss_bar(frame, cfg["boss_roi"])
    print("barra de vida do boss:", w, "px" if w else "(sem painel de boss na tela)",
          "| fração da janela:", round(w / frame.width, 4) if w else None, "(use com o boss de vida CHEIA em bar_full_frac)")
    print("nome no painel:", core.read_boss_name(frame, cfg["boss_roi"], names))


def calibrate_shop(cfg):
    """Salva debug/loja.png e mostra o que o OCR leu da loja aberta (para ajustar shop_title_roi / shop_panel_roi)."""
    from bosstimer import items, shop
    (core.USER / "debug").mkdir(exist_ok=True)
    frame = core.grab_client(core.find_window(cfg["window_title"]))
    if frame is None:
        print("Janela do jogo não encontrada/minimizada.")
        return
    frame.save(core.USER / "debug" / "loja.png")
    r = shop.read_frame(frame, cfg, items.ItemIndex())
    open(core.USER / "debug" / "loja_ocr.txt", "w", encoding="utf-8").write(chr(10).join(r["lines"]))
    print("linhas lidas:", *r["lines"], sep=chr(10) + "  ")
    print("detecção:", r["reason"], "| título:", repr(r["title"]), "| dono:", r["owner"], "| âncora:", r["anchor"])
    print("painel:", r["panel"] and {k: v for k, v in r["panel"].items() if k != "item"})


def selftest(maps):
    """Confere se o OCR do Windows funciona neste computador (escreve o resultado em bosstimer.log)."""
    from PIL import Image, ImageDraw, ImageFont
    im = Image.new("RGB", (300, 60), (30, 30, 40))
    try:
        font = ImageFont.truetype("arial.ttf", 22)
    except Exception:
        font = ImageFont.load_default()
    ImageDraw.Draw(im).text((10, 15), "Mountain Peak", fill=(255, 255, 255), font=font)
    frame = Image.new("RGB", (1000, 800), (30, 30, 40))
    frame.paste(im, (0, 440))
    name, raw = core.MapReader(maps).read(frame, [0.0, 0.5, 0.4, 0.2])
    log(f"selftest OCR: leu {raw!r} -> {name}")
    print("OCR:", repr(raw), "->", name)


def main():
    cfg = load_config()
    bosses, maps = load_data()
    if "--calibrate" in sys.argv:
        calibrate(cfg, bosses, maps)
    elif "--loja" in sys.argv:
        calibrate_shop(cfg)
    elif "--selftest" in sys.argv:
        selftest(maps)
    else:
        from bosstimer.overlay import Overlay
        Overlay(cfg, bosses, maps).run()


if __name__ == "__main__":
    main()
