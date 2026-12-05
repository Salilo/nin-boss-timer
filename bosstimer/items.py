"""Itens do site (data/items.json) e leitura do item sob o mouse: o tooltip do jogo é lido por OCR na tela."""
import difflib
import json
import re
import threading
import time

from PIL import ImageGrab

from bosstimer import core


def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


class ItemIndex:
    def __init__(self, path=None):
        path = path or core.ROOT / "data" / "items.json"
        try:
            self.items = json.loads(path.read_text(encoding="utf-8"))
        except Exception:
            self.items = []
        self.by_name = {}
        for it in self.items:
            for n in (it["en"], it["pt"]):
                k = norm(n)
                if len(k) >= 4 and k not in self.by_name:
                    self.by_name[k] = it
        self.by_len = {}
        for k in self.by_name:
            self.by_len.setdefault(len(k), []).append(k)

    def match(self, line):
        k = norm(line)
        k = re.sub(r"^(x\d+|\d+x)\s+", "", k)
        if len(k) < 4 or len(k) > 60:
            return None
        if k in self.by_name:
            return self.by_name[k]
        pool = [n for L in range(len(k) - 2, len(k) + 3) for n in self.by_len.get(L, [])]
        hit = difflib.get_close_matches(k, pool, n=1, cutoff=0.9)
        return self.by_name[hit[0]] if hit else None

    def find(self, lines, limit=8):
        """Primeira linha (de cima para baixo) que é nome de item: o título do tooltip."""
        for ln in lines[:limit]:
            it = self.match(ln)
            if it:
                return it
        return None


class ItemWatcher(threading.Thread):
    """Enquanto a tecla está apertada e o mouse está sobre o jogo, lê o tooltip ao redor do cursor e acha o item."""

    def __init__(self, index, get_title):
        super().__init__(daemon=True)
        self.index, self.get_title = index, get_title
        self.request = None          # (x, y) do cursor na tela, ou None
        self.result = None           # (item, (x, y), instante)
        self.status = ""

    def run(self):
        last = None
        while True:
            time.sleep(0.3)
            req = self.request
            if not req:
                last = None
                continue
            if last and abs(req[0] - last[0]) < 6 and abs(req[1] - last[1]) < 6 and self.result:
                continue   # cursor parado: o resultado de antes ainda vale
            last = req
            try:
                hwnd = core.find_window(self.get_title())
                rect = core.client_rect(hwnd)
                if not rect:
                    self.status = "jogo não encontrado"
                    continue
                x0, y0, x1, y1 = rect
                cx, cy = req
                if not (x0 <= cx < x1 and y0 <= cy < y1):
                    self.result = None
                    continue
                box = (max(x0, cx - 60), max(y0, cy - 80), min(x1, cx + 560), min(y1, cy + 460))
                img = core.apply_masks(ImageGrab.grab(bbox=box, all_screens=True).convert("RGB"), (box[0], box[1]))
                item = self.index.find(core.ocr_lines(img, 2))
                self.result = (item, req, time.time()) if item else None
                self.status = "item lido" if item else "sem item"
            except Exception as e:
                self.status = f"erro: {e.__class__.__name__}"
