"""Captura de tela, OCR do mapa, detecção de cadáver por imagem e timers. Nada é injetado no jogo."""
import asyncio, ctypes, difflib, json, os, re, sys, time
from ctypes import wintypes
from pathlib import Path
import numpy as np
from PIL import Image, ImageGrab

FROZEN = getattr(sys, "frozen", False)
ROOT = Path(sys._MEIPASS) if FROZEN else Path(__file__).resolve().parents[1]   # dados do programa (somente leitura)
USER = (Path(os.environ.get("APPDATA", str(Path.home()))) / "NinHubOverlay") if FROZEN else ROOT   # config, timers e log
if FROZEN and not USER.exists():   # o programa se chamava Nin Boss Timer: leva a configuração e os timers da pasta antiga
    _old = USER.parent / "NinBossTimer"
    if _old.is_dir():
        try:
            import shutil
            shutil.copytree(_old, USER)
        except Exception:
            pass
USER.mkdir(parents=True, exist_ok=True)
user32 = ctypes.windll.user32
try:
    user32.SetProcessDPIAware()
except Exception:
    pass


# ---------- captura ----------
def find_window(title="Nin Online"):
    found = []
    cb = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

    def f(h, _):
        if user32.IsWindowVisible(h):
            n = user32.GetWindowTextLengthW(h)
            b = ctypes.create_unicode_buffer(n + 1)
            user32.GetWindowTextW(h, b, n + 1)
            if b.value == title:
                found.append(h)
        return True
    user32.EnumWindows(cb(f), 0)
    return found[0] if found else None


MASKS = []   # retângulos (x0, y0, x1, y1) da tela com janelas do próprio programa: ficam pretos ao ler a imagem do jogo


def apply_masks(img, origin):
    """Pinta de preto, em img (cujo canto superior esquerdo está em `origin` na tela), as janelas do próprio programa.
    Assim o overlay aparece em prints normalmente, mas o OCR nunca lê o texto dele."""
    from PIL import ImageDraw
    d = ImageDraw.Draw(img)
    ox, oy = origin
    for x0, y0, x1, y1 in list(MASKS):
        d.rectangle((x0 - ox, y0 - oy, x1 - ox, y1 - oy), fill=(0, 0, 0))
    return img


def client_rect(hwnd):
    """(x0, y0, x1, y1) da área cliente da janela, em coordenadas da tela; None se não dá para ver."""
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    return (pt.x, pt.y, pt.x + rc.right, pt.y + rc.bottom) if rc.right >= 100 and rc.bottom >= 100 else None


def grab_client(hwnd):
    """Área cliente da janela (o que o jogador vê). None se minimizada."""
    if not hwnd or user32.IsIconic(hwnd):
        return None
    rc = wintypes.RECT()
    user32.GetClientRect(hwnd, ctypes.byref(rc))
    pt = wintypes.POINT(0, 0)
    user32.ClientToScreen(hwnd, ctypes.byref(pt))
    if rc.right < 100 or rc.bottom < 100:
        return None
    img = ImageGrab.grab(bbox=(pt.x, pt.y, pt.x + rc.right, pt.y + rc.bottom), all_screens=True).convert("RGB")
    return apply_masks(img, (pt.x, pt.y))


def hide_from_capture(tk_hwnd, on=True):
    """O overlay não aparece nas capturas (WDA_EXCLUDEFROMCAPTURE), senão ele leria o próprio texto."""
    try:
        user32.SetWindowDisplayAffinity(tk_hwnd, 0x11 if on else 0)
    except Exception:
        pass


# ---------- OCR (Windows.Media.Ocr, já vem no Windows) ----------
_engine = None


async def _ocr(im, boxes=False):
    global _engine
    from winsdk.windows.media.ocr import OcrEngine
    from winsdk.windows.globalization import Language
    from winsdk.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
    from winsdk.windows.storage.streams import DataWriter
    if _engine is None:
        _engine = OcrEngine.try_create_from_language(Language("en-US")) or OcrEngine.try_create_from_user_profile_languages()
    r, g, b = im.convert("RGB").split()
    bgra = Image.merge("RGBA", (b, g, r, Image.new("L", im.size, 255)))
    dw = DataWriter()
    dw.write_bytes(bgra.tobytes())
    bmp = SoftwareBitmap.create_copy_from_buffer(dw.detach_buffer(), BitmapPixelFormat.BGRA8, im.width, im.height,
                                                 BitmapAlphaMode.PREMULTIPLIED)
    res = await _engine.recognize_async(bmp)
    if boxes:
        out = []
        for ln in res.lines:
            rs = [w.bounding_rect for w in ln.words]
            if rs:
                x0, y0 = min(r.x for r in rs), min(r.y for r in rs)
                out.append((ln.text, (x0, y0, max(r.x + r.width for r in rs) - x0, max(r.y + r.height for r in rs) - y0)))
        return out
    return [ln.text for ln in res.lines]


def ocr_lines(im, upscale=3):
    big = im.resize((im.width * upscale, im.height * upscale), Image.LANCZOS)
    return asyncio.run(_ocr(big))


def ocr_boxes(im, upscale=2):
    """[(texto, (x, y, largura, altura))] por linha, com a caixa em pixels da imagem original."""
    big = im.resize((im.width * upscale, im.height * upscale), Image.LANCZOS)
    return [(t, tuple(v / upscale for v in b)) for t, b in asyncio.run(_ocr(big, True))]


def crop_rel(frame, roi):
    """roi em frações da janela: (x, y, largura, altura)."""
    W, H = frame.size
    x, y, w, h = roi
    return frame.crop((int(x * W), int(y * H), int((x + w) * W), int((y + h) * H)))


class MapReader:
    """Nome do mapa (canto inferior esquerdo da tela), casado com a lista de mapas do site."""

    def __init__(self, names):
        self.low = {n.lower(): n for n in names}
        self.known = set(names)

    @staticmethod
    def clean(text):
        text = re.sub(r"[^A-Za-z0-9' ()\-]", " ", text)
        return re.sub(r"\s+", " ", text).strip(" '-")

    def read(self, frame, roi):
        lines = ocr_lines(crop_rel(frame, roi), 3)
        if not lines:
            return None, ""
        raw = lines[0].strip()
        txt = self.clean(raw).lower()
        if txt in self.low:
            return self.low[txt], raw
        hit = difflib.get_close_matches(txt, self.low, n=1, cutoff=0.85)
        if hit:
            return self.low[hit[0]], raw
        # lixo colado depois do nome ("Mountain Peava-"): aceita se começa com um mapa conhecido
        pref = [n for n in self.low if len(n) >= 6 and txt.startswith(n)]
        if pref:
            return self.low[max(pref, key=len)], raw
        return (self.clean(raw) or None), raw   # mapa fora da lista do site: usa o texto lido


PANEL_NAME = re.compile(r"L[vV]\.?\s*(\d+)\s+(.+)")


def read_boss_name(frame, roi, boss_names):
    """Nome do boss no painel de vida do topo ("Lv. 13 Enraged Wolf"). None se não reconhecer."""
    for ln in ocr_lines(crop_rel(frame, roi), 2):
        m = PANEL_NAME.search(ln)
        if m:
            cand = difflib.get_close_matches(m.group(2).strip().lower(), boss_names, n=1, cutoff=0.8)
            if cand:
                return cand[0]
    return None


def read_boss_bar(frame, roi):
    """Barra de vida vermelha do painel (não depende de o painel mostrar números).
    Devolve a largura da barra em pixels, ou None se não há barra."""
    a = np.asarray(crop_rel(frame, roi)).astype(np.int16)
    red = (a[:, :, 0] > 140) & (a[:, :, 1] < 95) & (a[:, :, 2] < 95) & (a[:, :, 0] - a[:, :, 1] > 70)
    counts = red.sum(axis=1)
    if counts.max() < 12:
        return None
    # linhas da barra: as que têm quase a mesma quantidade de vermelho que a melhor (ignora o botão X)
    rows = np.where(counts >= counts.max() * 0.8)[0]
    cols = np.where(red[rows].mean(axis=0) > 0.6)[0]
    if cols.size < 8:
        return None
    return int(cols.max() - cols.min() + 1)


# ---------- detecção de cadáver ----------
class Detector:
    """Procura os frames de morte de cada boss na captura.

    Compara em tons de cinza (o jogo tinge o cenário, então cor não serve), com máscara pelo alfa do sprite.
    O contorno magenta de "alvo selecionado" é apagado antes. Passo grosso em meia resolução, depois
    confirmação em resolução cheia só ao redor dos melhores pontos."""

    def __init__(self, bosses, sprites_dir, scales, coarse=0.62):
        import cv2
        self.cv2, self.scales, self.coarse = cv2, scales, coarse
        self.tpl = {}
        for b in bosses:
            lst = []
            for r in range(4):
                f = Path(sprites_dir) / f"{b['id']}_dead{r}.png"
                if f.exists():
                    lst.append(np.array(Image.open(f).convert("RGBA")))
            self.tpl[b["id"]] = lst

    def prepare(self, frame_rgb):
        cv2 = self.cv2
        a = np.asarray(frame_rgb).copy()
        mg = ((a[:, :, 0] > 170) & (a[:, :, 1] < 110) & (a[:, :, 2] > 170)).astype(np.uint8)
        if mg.any():
            a = cv2.inpaint(cv2.cvtColor(a, cv2.COLOR_RGB2BGR), cv2.dilate(mg, np.ones((3, 3), np.uint8)), 3, cv2.INPAINT_TELEA)
            a = cv2.cvtColor(a, cv2.COLOR_BGR2RGB)
        full = cv2.GaussianBlur(cv2.cvtColor(a, cv2.COLOR_RGB2GRAY), (3, 3), 0)
        return {"full": full, "half": cv2.resize(full, None, fx=0.5, fy=0.5, interpolation=cv2.INTER_AREA)}

    def _match(self, g, t, k):
        cv2 = self.cv2
        w, h = max(4, int(t.shape[1] * k)), max(4, int(t.shape[0] * k))
        if w >= g.shape[1] or h >= g.shape[0]:
            return 0.0, (0, 0), (w, h)
        tt = cv2.resize(t, (w, h), interpolation=cv2.INTER_AREA)
        m = (tt[:, :, 3] > 60).astype(np.float32)
        if m.sum() < 12:
            return 0.0, (0, 0), (w, h)
        tg = cv2.GaussianBlur(cv2.cvtColor(tt[:, :, :3], cv2.COLOR_RGB2GRAY), (3, 3), 0)
        res = cv2.matchTemplate(g, tg, cv2.TM_CCOEFF_NORMED, mask=m)
        res[~np.isfinite(res)] = 0
        y, x = np.unravel_index(int(res.argmax()), res.shape)
        return float(res.max()), (int(x), int(y)), (w, h)

    def best(self, prep, boss_id):
        """(pontuação, escala) do melhor encontro do boss."""
        top = (0.0, None)
        full = prep["full"]
        for t in self.tpl.get(boss_id, []):
            for s in self.scales:
                v, (x, y), (w, h) = self._match(prep["half"], t, s * 0.5)
                if v < self.coarse:
                    continue
                X, Y = int(x * 2) - 12, int(y * 2) - 12
                X0, Y0 = max(0, X), max(0, Y)
                crop = full[Y0:Y0 + h * 2 + 28, X0:X0 + w * 2 + 28]
                v2, _, _ = self._match(crop, t, s)
                if v2 > top[0]:
                    top = (v2, s)
        return top


# ---------- timers ----------
class Timers:
    """Lista de bosses por mapa. Estados: seen (avistado, sem contar), running (contando), paused (pausado),
    removed (apagado: fica como marca por 10 min para o apagar chegar aos outros).
    Cada mudança leva `updated`; quando duas pontas discordam, vale a mais nova (overlay e site se sincronizam assim)."""

    def __init__(self, path, me="local"):
        import threading
        self.path = Path(path)
        self.me = me
        self.respawn_by_id = {}   # id do boss -> respawn em segundos (para iniciar entradas vindas do grupo)
        self.lock = threading.RLock()
        self.items = {}
        try:
            self.items = json.loads(self.path.read_text(encoding="utf-8"))
        except Exception:
            pass
        for v in self.items.values():          # arquivos de versões antigas
            v.setdefault("state", "running")
            v.setdefault("updated", v.get("died_at", time.time()))
            v.setdefault("src", "")
        self.prune()

    @staticmethod
    def key(map_name, boss_id):
        return f"{map_name}|{boss_id}"

    def prune(self, grace=1800):
        """Some sozinho: timer que nasceu há mais de 30 min e a marca de apagado depois de 10 min."""
        now = time.time()
        with self.lock:
            self.items = {k: v for k, v in self.items.items()
                          if not (v["state"] == "running" and v["respawn_at"] < now - grace)
                          and not (v["state"] == "removed" and v["updated"] < now - 600)}

    def _entry(self, boss, map_name, **kw):
        now = time.time()
        e = {"boss_id": boss["id"], "name": boss["name"], "map": map_name, "state": "seen", "respawn_s": boss["respawn_s"],
             "seen_at": now, "died_at": 0, "respawn_at": 0, "remaining": 0, "updated": now, "src": self.me}
        e.update(kw)
        return e

    def seen(self, boss, map_name):
        """Boss visto no mapa (painel de vida). Entra na lista; se já estava contando, não mexe."""
        k, now = self.key(map_name, boss["id"]), time.time()
        with self.lock:
            cur = self.items.get(k)
            if cur and cur["state"] != "removed" and (cur["state"] in ("paused", "seen") or
                                                      (cur["state"] == "running" and cur["respawn_at"] > now)):
                return False
            self.items[k] = self._entry(boss, map_name)   # novo, apagado, ou já nasceu de novo e está à vista
            self.save()
            return True

    def died(self, boss, map_name, when=None):
        when = when or time.time()
        k = self.key(map_name, boss["id"])
        with self.lock:
            cur = self.items.get(k)
            if cur and cur["state"] == "running" and cur["respawn_at"] > when:
                return False   # já está contando
            self.items[k] = self._entry(boss, map_name, state="running", died_at=when, respawn_at=when + boss["respawn_s"],
                                        seen_at=(cur or {}).get("seen_at", when))
            self.save()
            return True

    def play(self, k):
        now = time.time()
        with self.lock:
            e = self.items.get(k)
            if not e or e["state"] == "removed":
                return
            if e["state"] == "paused":
                e.update(state="running", respawn_at=now + e["remaining"], updated=now, src=self.me)
            else:   # avistado, ou já nasceu: começa a contar agora
                rs = e["respawn_s"] or self.respawn_by_id.get(e["boss_id"], 300)
                e.update(state="running", died_at=now, respawn_at=now + rs, respawn_s=rs, updated=now, src=self.me)
            self.save()

    def pause(self, k):
        now = time.time()
        with self.lock:
            e = self.items.get(k)
            if e and e["state"] == "running" and e["respawn_at"] > now:
                e.update(state="paused", remaining=e["respawn_at"] - now, updated=now, src=self.me)
                self.save()

    def remove(self, k):
        with self.lock:
            e = self.items.get(k)
            if e:
                e.update(state="removed", updated=time.time(), src=self.me)
                self.save()

    def apply_remote(self, entries):
        """Mescla o que veio da sala (ttempos em ms). Vale a mudança mais nova. Devolve True se algo mudou."""
        changed = False
        with self.lock:
            for t in entries or []:
                try:
                    if not t.get("boss_id"):
                        continue
                    k = self.key(t.get("map") or "", t["boss_id"])
                    e = {"boss_id": t["boss_id"], "name": t.get("name", "?"), "map": t.get("map") or "",
                         "state": t.get("state", "running"), "respawn_s": 0,
                         "seen_at": t.get("seen_at", 0) / 1000, "died_at": t.get("died_at", 0) / 1000,
                         "respawn_at": t.get("respawn_at", 0) / 1000, "remaining": t.get("remaining", 0),
                         "updated": (t.get("updated") or t.get("died_at") or 0) / 1000, "src": t.get("src", "")}
                except (TypeError, KeyError):
                    continue
                cur = self.items.get(k)
                if cur and (cur["updated"], cur["src"]) >= (e["updated"], e["src"]):
                    continue
                e["respawn_s"] = (cur or {}).get("respawn_s") or t.get("respawn_s") or 0
                self.items[k] = e
                changed = True
            if changed:
                self.save()
        return changed

    def save(self):
        self.path.write_text(json.dumps(self.items, ensure_ascii=False), encoding="utf-8")

    def snapshot(self):
        """Lista para mostrar (sem os apagados)."""
        self.prune()
        order = {"running": 0, "paused": 1, "seen": 2}
        with self.lock:
            return sorted((dict(v, key=k) for k, v in self.items.items() if v["state"] != "removed"),
                          key=lambda v: (order[v["state"]], v["respawn_at"] if v["state"] == "running" else v["seen_at"]))

    def wire(self):
        """Tudo, inclusive as marcas de apagado, para mandar à sala."""
        self.prune()
        with self.lock:
            return list(self.items.values())
