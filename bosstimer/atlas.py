"""Dados do jogo vindos do site (mapas, mobs, drops, minérios) em índices prontos para o overlay do mapa-múndi.
Tudo é baixado de https://nin-trade.pages.dev e guardado em cache local; nenhum dado vem do jogo."""
import difflib, io, json, re, threading, time, urllib.request

from PIL import Image

from bosstimer import core

SITE = "https://nin-trade.pages.dev"
TTL = 24 * 3600
ORE_ICON = {22: 1800, 23: 1801, 24: 1802, 25: 1803, 26: 1804, 27: 1798}   # id do recurso -> item de ícone
RARITY_COLOR = {"Common": "#cfcfd6", "Uncommon": "#62d36e", "Rare": "#4aa8ff", "Unique": "#c77dff", "Legendary": "#ff9a3d", "Premium": "#ffd166", "Events": "#ff7eb6", "Enchanted": "#7ee0d0"}   # cor do nome pela raridade
ORE_NAME = {22: "Cobre", 23: "Ferro", 24: "Prata", 25: "Ouro", 26: "Obsidiana", 27: "Ametista"}
CACHE = core.USER / "oremap-cache"


def _get(path):
    req = urllib.request.Request(f"{SITE}/{path}", headers={"User-Agent": "Mozilla/5.0"})
    return urllib.request.urlopen(req, timeout=20).read()


def fetch(name):
    """JSON do site com cópia local (vale 24 h; se o site não responde, usa a cópia velha)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / name.replace("/", "_")
    if f.is_file() and time.time() - f.stat().st_mtime < TTL:
        return json.loads(f.read_text(encoding="utf-8"))
    try:
        data = _get(name)
        f.write_bytes(data)
        return json.loads(data.decode("utf-8"))
    except Exception:
        if f.is_file():
            return json.loads(f.read_text(encoding="utf-8"))
        raise


def fetch_file(name):
    """Arquivo do site em cache local, sem vencimento (imagens quase não mudam)."""
    CACHE.mkdir(parents=True, exist_ok=True)
    f = CACHE / name.replace("/", "_")
    if not f.is_file():
        f.write_bytes(_get(name))
    return f


_img_cache = {}


def fit(im, size):
    """Cabe a imagem em size sem deformar: mantém a proporção e centraliza num quadro transparente."""
    w, h = im.size
    k = min(size[0] / w, size[1] / h)
    nw, nh = max(1, round(w * k)), max(1, round(h * k))
    im = im.resize((nw, nh), Image.NEAREST if k >= 1 or max(w, h) <= 64 else Image.LANCZOS)
    out = Image.new("RGBA", size, (0, 0, 0, 0))
    out.alpha_composite(im, ((size[0] - nw) // 2, (size[1] - nh) // 2))
    return out


def image(path, size=None):
    """Imagem do site (PIL RGBA) ou None. Mantém cópia em memória; size = (w, h) redimensiona sem suavizar."""
    k = (path, size)
    if k not in _img_cache:
        try:
            im = Image.open(fetch_file(path)).convert("RGBA")
            if size:
                im = fit(im, size)
        except Exception:
            im = None
        _img_cache[k] = im
    return _img_cache[k]


def mob_image(npc_id, size=None):
    return image(f"assets/game/bestiary/mobs/{npc_id}.png", size) if npc_id else None


def item_image(game_id, size=None):
    return image(f"assets/game/items/{game_id}.png", size) if game_id else None


def norm(s):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ()\-]", " ", (s or "").lower())).strip(" '-")


class Atlas:
    """Índices em memória. `ready` vira True quando todas as tabelas carregaram."""

    def __init__(self):
        self.ready = False
        self.error = ""
        self.world = {}        # mundo.json
        self.world_maps = {}   # id do jogo -> mapa do mundo (X, Y, tilesW, tilesH, image, name)
        self.maps = {}         # id do jogo -> {name, zone, uuid, mobs [...], ores {rid: n}}
        self.by_name = {}      # nome normalizado -> id do jogo (primeiro)
        self.mobs = []         # {id, name, level, hp, npc, boss, maps [(game_id, qtd)], drops [...]}
        self.items = {}        # uuid -> item
        self.connections = {}  # id do jogo -> [(direção, nome do destino)]
        self.fish = []         # pesca.json: {i (item do jogo), t, min, max, w (peso), mapas?}
        self._fish_cache = {}
        threading.Thread(target=self._load, daemon=True).start()

    def _load(self):
        try:
            self.world = fetch("mundo/mundo.json")
            self.world_maps = {m["Id"]: m for m in self.world["maps"]}
            tm, tmon, tmm = fetch("dados/db/t-maps.json"), fetch("dados/db/t-monsters.json"), fetch("dados/db/t-monsterMaps.json")
            tdrops, titems = fetch("dados/db/t-drops.json"), fetch("dados/db/t-items.json")
            res = fetch("dados/jogo/recursos.json")
            try:
                self.fish = fetch("dados/jogo/pesca.json")
            except Exception:
                self.fish = []
            uuid_to_gid = {m["id"]: m["game_map_id"] for m in tm if m.get("game_map_id") is not None}
            for m in tm:
                gid = m.get("game_map_id")
                if gid is None:
                    continue
                self.maps[gid] = {"id": gid, "name": m["name"], "zone": m.get("zone_type") or "", "uuid": m["id"], "mobs": [], "ores": {}}
                self.by_name.setdefault(norm(m["name"]), gid)
            self.items = {i["id"]: i for i in titems}
            mon = {m["id"]: m for m in tmon}
            drops_by = {}
            for d in tdrops:
                it = self.items.get(d["item_id"])
                if it:
                    drops_by.setdefault(d["monster_id"], []).append((d.get("drop_order") or 0, it, d.get("drop_chance"), d.get("drop_quantity")))
            self.mobs = []
            by_uuid = {}
            for m in tmon:
                o = {"id": m["id"], "name": m["name"], "level": m.get("level") or 0, "hp": m.get("hp") or 0, "npc": m.get("game_npc_id"),
                     "boss": bool(m.get("boss_hp_bar")), "maps": [], "drops": [(it, ch, q) for _, it, ch, q in sorted(drops_by.get(m["id"], []), key=lambda t: t[0])]}
                by_uuid[m["id"]] = o
                self.mobs.append(o)
            for r in tmm:
                gid, mob = uuid_to_gid.get(r["map_id"]), by_uuid.get(r["monster_id"])
                if gid is None or mob is None:
                    continue
                mob["maps"].append((gid, r.get("quantity") or 1))
                self.maps[gid]["mobs"].append((mob, r.get("quantity") or 1))
            for gid_s, scan in res.items():
                gid = int(gid_s)
                if gid not in self.maps:
                    self.maps[gid] = {"id": gid, "name": scan.get("n") or str(gid), "zone": "", "uuid": None, "mobs": [], "ores": {}}
                    self.by_name.setdefault(norm(self.maps[gid]["name"]), gid)
                self.maps[gid]["ores"] = {int(rid): len(lst) for rid, lst in scan["r"].items() if int(rid) in ORE_ICON}
                self.maps[gid]["ore_pos"] = {int(rid): lst for rid, lst in scan["r"].items() if int(rid) in ORE_ICON}
            for m in self.maps.values():
                m["mobs"].sort(key=lambda t: (-t[1], -t[0]["level"]))
            self.ready = True
        except Exception as e:
            self.error = f"{e.__class__.__name__}: {e}"

    # ---------- consultas ----------
    def map_by_title(self, lines):
        """Mapa pelo título lido do painel (1 a 2 linhas; mapas de nome longo quebram em duas)."""
        names = list(self.by_name)
        cands = []
        if lines:
            cands.append(" ".join(lines[:2]))
            cands.append(lines[0])
            if len(lines) > 2:
                cands.append(" ".join(lines[:3]))
        best = None
        for c in cands:
            t = norm(c)
            if t in self.by_name:
                return self.maps[self.by_name[t]]
            hit = difflib.get_close_matches(t, names, n=1, cutoff=0.82)
            if hit:
                sc = difflib.SequenceMatcher(None, t, hit[0]).ratio()
                if not best or sc > best[0]:
                    best = (sc, hit[0])
        return self.maps[self.by_name[best[1]]] if best else None

    def search(self, q, limit=12):
        """Resultados: lista de dicts {kind, label, sub, ref}. Procura em mapas, mobs, minérios e itens."""
        t = norm(q)
        if len(t) < 2:
            return []
        out = []

        def score(name):
            n = norm(name)
            if n == t:
                return 0
            if n.startswith(t):
                return 1
            if any(w.startswith(t) for w in n.split()):
                return 2
            return 3 if t in n else None
        for o, nm in ((o, o["name"]) for o in self.mobs):
            s = score(nm)
            if s is not None:
                out.append((s, 0, {"kind": "mob", "label": nm, "sub": f"Mob nv {o['level']}" + (" · Boss" if o["boss"] else ""), "ref": o}))
        for rid, nm in ORE_NAME.items():
            s = score(nm) if score(nm) is not None else score({22: "copper", 23: "iron", 24: "silver", 25: "gold", 26: "obsidian", 27: "amethyst"}[rid])
            if s is not None:
                out.append((s, 1, {"kind": "ore", "label": nm, "sub": "Minério", "ref": rid}))
        for m in self.maps.values():
            s = score(m["name"])
            if s is not None:
                out.append((s, 2, {"kind": "map", "label": m["name"], "sub": "Mapa", "ref": m}))
        seen = set()
        for it in self.items.values():
            if not it.get("game_item_id"):
                continue
            for nm in (it.get("game_name") or it.get("item_name"), it.get("game_name_pt")):
                s = score(nm) if nm and "�" not in nm else None
                if s is not None and it["id"] not in seen:
                    seen.add(it["id"])
                    out.append((s, 3, {"kind": "item", "label": nm, "sub": f"Item · {it.get('game_type_name') or it.get('category') or ''}", "ref": it}))
        out.sort(key=lambda r: (r[0], r[1], len(r[2]["label"])))
        return [r[2] for r in out[:limit]]

    def fish_for(self, gid):
        """Peixes que se pescam num mapa e a chance média de cada um (mesma conta da página de Pesca do site).
        Só vale para mapas que têm peixe cadastrado para eles; cada peixe tem faixa de pontuação (min..max) e peso, e a
        pontuação do lance (1 a 255) é tratada como uniforme. Lista vazia = não há pesca cadastrada ali."""
        if gid in self._fish_cache:
            return self._fish_cache[gid]
        g = str(gid)
        res = []
        if any(f.get("mapas") and g in map(str, f["mapas"]) for f in self.fish):
            ok = [f for f in self.fish if not f.get("mapas") or g in map(str, f["mapas"])]
            acc = {id(f): 0.0 for f in ok}
            for sc in range(1, 256):
                pool = [f for f in ok if (f.get("min") or 0) <= sc <= f["max"]]
                tot = sum(f["w"] for f in pool)
                for f in pool:
                    acc[id(f)] += f["w"] / tot * 100
            by_gid = {i.get("game_item_id"): i for i in self.items.values() if i.get("game_item_id")}
            for f in ok:
                it = by_gid.get(f["i"])
                name = (it.get("game_name") or it.get("item_name")) if it else (f.get("t") or f"Item {f['i']}")
                res.append({"gid": f["i"], "name": name, "avg": acc[id(f)] / 255, "min": f.get("min") or 0, "max": f["max"], "w": f["w"],
                            "rar": (it.get("rarity") or it.get("game_rarity_name") or "Common") if it else "Common"})
            res.sort(key=lambda r: -r["avg"])
        self._fish_cache[gid] = res
        return res

    def mobs_dropping(self, item):
        res = []
        for o in self.mobs:
            for it, ch, q in o["drops"]:
                if it["id"] == item["id"]:
                    res.append((o, ch, q))
        return sorted(res, key=lambda r: -(r[1] or 0))

    def ore_maps(self, rid):
        return sorted(((m["name"], m["ores"][rid]) for m in self.maps.values() if rid in m["ores"]), key=lambda t: -t[1])
