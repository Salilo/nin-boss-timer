"""Registro de lojas móveis do jogo no site (só lê a tela; nada é injetado).

Funções puras (interpretam o texto do OCR e as respostas do servidor) + chamadas ao Supabase + ShopWatcher,
que procura na tela o título de uma loja de jogador ("Togata's Kumanin Store")."""
import json
import re
import threading
import time
import urllib.error
import urllib.request

from PIL import ImageGrab

from bosstimer import core, room

# mapas onde a loja móvel é aceita (id do jogo -> nome mostrado). O nome lido do mapa vira id por MAP_IDS.
ALLOWED_MAPS = {1: "Leaf Village", 100: "Mist Village", 51: "Sand Village", 114: "Takumi Village",
                296: "Asoki Village", 326: "Northern Asoki"}
MAP_IDS = {n.lower(): i for i, n in ALLOWED_MAPS.items()}
SHOP_MAPS_FILE = core.ROOT / "data" / "shop_maps.json"   # opcional: {"nome do mapa": id} (sobrescreve/estende MAP_IDS)


def reading_on(cfg):
    """Interruptor "Ler lojas do jogo e enviar ao site": padrão ligado só com a conta conectada. Desligado, nada é lido nem enviado."""
    v = cfg.get("shop_reading")
    return bool(cfg.get("shop_token")) if v is None else bool(v)


def map_id(name):
    """id do jogo do mapa se a loja móvel é permitida nele; senão None."""
    k = (name or "").strip().lower()
    ids = dict(MAP_IDS)
    try:
        ids.update({n.lower(): int(i) for n, i in json.loads(SHOP_MAPS_FILE.read_text(encoding="utf-8")).items()})
    except Exception:
        pass
    return ids.get(k) if ids.get(k) in ALLOWED_MAPS else None


def resolve_map(name):
    """Nome lido do mapa (OCR) -> id do jogo de um mapa permitido, tolerando erros de leitura; None se não é permitido."""
    import difflib
    mid = map_id(name)
    if mid:
        return mid
    k = (name or "").strip().lower()
    if len(k) < 4:
        return None
    hit = difflib.get_close_matches(k, list(MAP_IDS), n=1, cutoff=0.8)
    return MAP_IDS[hit[0]] if hit else None


# ---------- leitura do texto ----------
_APOS = "'’`´‘.,"
_TITLE = re.compile(r"^\W*(.+?)\s*[" + _APOS + r"]\s*s(?![A-Za-z])\W*(?:.*?)(store|shop)\W*$", re.I)
_CHAT = re.compile(r"^\W*(you |set |the |.*has leveled|.*sell price)", re.I)   # linhas do chat não são título
_TITLE_END = re.compile(r"(store|shop)\W*$", re.I)


def parse_title(text):
    """Título da janela de loja -> nome do dono, ou None. "Togata's Kumanin Store" -> "Togata".
    Tolera o que o OCR faz com o título: espaços comidos ("Togata's.KumaninStore"), apóstrofo virando ponto/vírgula."""
    m = _TITLE.match(text or "")
    if not m:
        return None
    owner = re.sub(r"[^A-Za-z0-9 _\-]", "", m.group(1)).strip()
    return owner if 2 <= len(owner) <= 24 else None


def looks_like_title(text):
    """Linha que termina em Store/Shop e tem cara de "Fulano's ... Store", mesmo sem dono legível."""
    t = (text or "").strip()
    return bool(_TITLE_END.search(t)) and len(t) >= 8 and any(c in t for c in _APOS)


def _digits(s):
    """Número de um trecho do OCR: aceita "1,200", "1.200", "4O" (O no lugar de 0) e "l5" (l no lugar de 1)."""
    s = s.translate(str.maketrans({"O": "0", "o": "0", "l": "1", "I": "1", "|": "1"}))
    s = re.sub(r"(?<=\d)[.,\s](?=\d{3}\b)", "", s)
    return int(s) if s.isdigit() else None


_PRICE = re.compile(r"([0-9OolI|][0-9OolI|.,]*)\s*Ryo\s*(?:each)?", re.I)
_STOCK = re.compile(r"Stock\s*[:;.]?\s*([0-9OolI|][0-9OolI|.,]*)", re.I)


def parse_price(text):
    """"40 Ryo each" -> 40."""
    m = _PRICE.search(text or "")
    return _digits(m.group(1)) if m else None


def parse_stock(text):
    """"Stock: 20" -> 20."""
    m = _STOCK.search(text or "")
    return _digits(m.group(1)) if m else None


def parse_panel(lines, index):
    """Linhas do OCR do painel do item selecionado -> {name, item, price, stock} ou None.
    O nome é a linha logo acima de "N Ryo each" que casa com um item; sem casar, vale a linha anterior (item=None)."""
    order = sorted(range(len(lines)), key=lambda i: "each" not in lines[i].lower())   # linha "N Ryo each" primeiro
    for i in order:
        ln = lines[i]
        price = parse_price(ln)
        if price is None or "ryo" not in ln.lower():
            continue
        near = lines[i:i + 3] + lines[:i] + lines[i + 3:]   # o OCR nem sempre deixa "Stock:" colado ao preço: vale o mais próximo
        stock = next((s for s in (parse_stock(x) for x in near) if s is not None), None)
        if stock is None:
            continue
        cand = [x for x in lines[max(0, i - 3):i] if x.strip()]
        for x in reversed(cand):
            it = match_loose(index, x)
            if it:
                return {"name": it["en"], "item": it, "price": price, "stock": stock, "raw": x.strip()}
        raw = cand[-1].strip() if cand else "?"
        return {"name": raw, "item": None, "price": price, "stock": stock, "raw": raw}
    return None


_words = {}


def _known_words(index):
    """Palavras que aparecem nos nomes do banco (para saber o que é ruído do OCR e o que é parte de um nome)."""
    if id(index) not in _words:
        _words[id(index)] = {t for it in index.items for n in (it["en"], it["pt"]) for t in items_norm(n).split()}
    return _words[id(index)]


def match_loose(index, text):
    """Casa o nome lido com o banco de itens, tolerando lixo do OCR: tenta a linha toda; depois sem as palavras iniciais curtas que
    não existem em nome nenhum ("Sf Brown Bear Paw"); por fim o maior nome do banco contido na linha (cobrindo >= 60% dela)."""
    it = index.match(text)
    if it:
        return it
    words = items_norm(text).split()
    known = _known_words(index)
    w = list(words)
    for _ in range(3):
        if len(w) < 2 or not (len(w[0]) <= 2 or (len(w[0]) <= 3 and w[0] not in known)):
            break
        w = w[1:]
        it = index.match(" ".join(w))
        if it:
            return it
    k = " ".join(words)
    best = None
    for name, cand in index.by_name.items():
        if len(name) >= 6 and (" " + name + " ") in (" " + k + " ") and len(name) >= 0.6 * len(k):
            if best is None or len(name) > len(best[0]):
                best = (name, cand)
    return best[1] if best else None


def read_key(read):
    """Chave estável de uma leitura do painel (texto bruto normalizado + preço + estoque): identifica "o mesmo item" entre leituras."""
    return (items_norm(read.get("raw") or read.get("name")), read["price"], read["stock"])


def find_title(lines):
    """Primeira linha que é título de loja -> (dono, linha)."""
    for ln in lines:
        o = parse_title(ln)
        if o:
            return o, ln
    return None, ""


# ---------- servidor ----------
class ShopError(Exception):
    def __init__(self, msg, code=None):
        super().__init__(msg)
        self.code = code


def server_error(code, body):
    """Mensagem em português para uma resposta de erro do servidor."""
    if code == 404:
        return "O site ainda não ativou o registro de lojas."
    msg = ""
    try:
        d = json.loads(body)
        msg = d.get("message") or d.get("hint") or d.get("error_description") or "" if isinstance(d, dict) else ""
    except Exception:
        pass
    if code == 400 and msg:
        return msg
    return f"Erro do servidor ({code}){': ' + msg if msg else ''}."


def rpc(fn, payload, opener=urllib.request.urlopen):
    req = urllib.request.Request(f"{room.URL}/rest/v1/rpc/{fn}", data=json.dumps(payload).encode(), method="POST",
                                 headers={"apikey": room.KEY, "Content-Type": "application/json"})
    try:
        return json.loads(opener(req, timeout=20).read().decode() or "null")
    except urllib.error.HTTPError as e:
        try:
            body = e.read().decode("utf-8", "replace")
        except Exception:
            body = ""
        raise ShopError(server_error(e.code, body), e.code) from None
    except (urllib.error.URLError, OSError):
        raise ShopError("Sem conexão com o site. Tente de novo.") from None


def claim_code(code, label, opener=urllib.request.urlopen):
    """Troca o código de 8 caracteres do site pelo token. Devolve o token."""
    code = re.sub(r"[^A-Za-z0-9]", "", code or "").upper()
    if len(code) != 8:
        raise ShopError("O código tem 8 letras/números (Meu perfil > Overlay no site).")
    tok = rpc("claim_overlay_code", {"p_code": code, "p_label": label}, opener)
    if isinstance(tok, dict):
        tok = tok.get("token")
    if not isinstance(tok, str) or not tok:
        raise ShopError("Resposta inesperada do site ao conectar.")
    return tok


def report_shop(token, owner, map_id_, items, x=None, y=None, opener=urllib.request.urlopen, enabled=True):
    """items: lista de {game_item_id, name, quantity, price}. Com ponto (x, y em 0..1) tenta report_shop_at; se o site ainda não
    tem essa função (404), usa report_shop sem o ponto. Devolve (status, mensagem em português, shop_id)."""
    if not enabled:
        raise ShopError("A leitura de lojas está desligada nas Configurações: nada foi enviado.")
    body = {"p_token": token, "p_owner_name": owner, "p_map_id": map_id_, "p_items": items}
    r = None
    if x is not None and y is not None:
        try:
            r = rpc("report_shop_at", dict(body, p_x=round(x, 4), p_y=round(y, 4)), opener)
        except ShopError as e:
            if e.code != 404:
                raise
    if r is None:
        r = rpc("report_shop", body, opener)
    st, msg = result_message(r)
    return st, msg, (r.get("shop_id") if isinstance(r, dict) else None)


def result_message(r):
    st = r.get("status") if isinstance(r, dict) else None
    msgs = {"created": "Loja registrada no site. Obrigado!",
            "updated": "Loja atualizada no site.",
            "duplicate": "Esta loja já estava registrada igual. Nada mudou.",
            "owned_by_player": "O dono tem conta no site e cuida da própria loja. Nada mudou."}
    return st, msgs.get(st, f"Resposta inesperada do site ({st}).")


def add_unmatched(items, read):
    """Item cujo nome não casou: entra sem id (aparece em âmbar até o usuário escolher o item ou remover)."""
    for x in items:
        if x["game_item_id"] is None and x["name"] == read["name"]:
            x.update(quantity=read["stock"], price=read["price"], key=read_key(read))
            return
    items.append({"game_item_id": None, "name": read["name"], "quantity": read["stock"], "price": read["price"], "key": read_key(read)})


def add_item(items, read):
    """Acrescenta a leitura (de parse_panel) à lista; mesmo item substitui o anterior. False se o nome não casou."""
    it = read.get("item")
    if not it or not it.get("g"):
        return False
    row = {"game_item_id": it["g"], "name": it["en"], "quantity": read["stock"], "price": read["price"], "key": read_key(read)}
    for i, x in enumerate(items):
        if x["game_item_id"] == row["game_item_id"]:
            items[i] = row
            return True
    items.append(row)
    return True


# ---------- tela ----------
# A janela da loja sempre abre no mesmo lugar (canto superior esquerdo). ROIs em frações da janela do jogo: x, y, largura, altura.
DEFAULT_TITLE_ROI = (0.030, 0.058, 0.220, 0.025)   # só o texto da barra (sem a borda e sem o botão X)
DEFAULT_PANEL_ROI = (0.040, 0.343, 0.180, 0.080)


def title_variants(img):
    """Variantes do recorte do título para o OCR: a barra é verde (janela com foco) ou azul escura (sem foco) e o chat
    pode sobrepor; cada pré-processamento isola o texto claro de um jeito."""
    import cv2
    import numpy as np
    from PIL import Image
    a = np.asarray(img.convert("RGB"))
    out = []
    for k in (3, 4, 5):
        big = cv2.resize(a, None, fx=k, fy=k, interpolation=cv2.INTER_CUBIC)
        g = cv2.cvtColor(big, cv2.COLOR_RGB2GRAY)
        v = cv2.cvtColor(big, cv2.COLOR_RGB2HSV)[:, :, 2]
        mats = [big, g, v, cv2.createCLAHE(3, (4, 4)).apply(g)]
        for th in (120, 135, 150, 165, 180):
            mats.append((g > th).astype(np.uint8) * 255)
        for m in mats:
            m = cv2.cvtColor(m, cv2.COLOR_GRAY2RGB) if m.ndim == 2 else m
            out.append(Image.fromarray(cv2.copyMakeBorder(m, 20, 20, 20, 20, cv2.BORDER_REPLICATE)))
    return out


def clean_owner(o):
    o = re.sub(r"[^A-Za-z0-9 ]", "", o or "").strip()
    o = re.sub(r"^(?:\w\s+)+", "", o)   # letras soltas antes do nome ("a Togata"): lixo do OCR
    return o


def read_title(img, known=""):
    """OCR do recorte do título -> (dono, seguro, texto). Roda todas as variantes e vota; `known` (último dono confirmado)
    desempata nomes parecidos. seguro=False pede confirmação ao usuário."""
    import difflib
    votes, raws = [], []
    for v in title_variants(img):
        try:
            lines = core.ocr_lines(v, 1)
        except Exception:
            continue
        for t in lines:
            o = clean_owner(parse_title(t) or "")
            if len(o) >= 2 and not _CHAT.match(t):
                votes.append(o)
                raws.append(t)
    if not votes:
        return None, False, ""
    if known:
        close = [o for o in votes if difflib.SequenceMatcher(None, o.lower(), known.lower()).ratio() >= 0.7]
        if close:
            return known, True, raws[votes.index(close[0])]
    clusters = []
    for o in votes:
        for c in clusters:
            if difflib.SequenceMatcher(None, o.lower(), c[0].lower()).ratio() >= 0.8:
                c.append(o)
                break
        else:
            clusters.append([o])
    best = max(clusters, key=len)
    name = max(set(best), key=best.count)
    return name, len(best) >= 2, raws[votes.index(best[0])]


def read_fixed(frame, cfg, index, owner=None):
    """Atalho principal: lê só os recortes fixos (painel do item e barra de título). None se o painel não está lá."""
    if not reading_on(cfg):
        return None
    p_roi = cfg.get("shop_panel_roi") or DEFAULT_PANEL_ROI
    t_roi = cfg.get("shop_title_roi") or DEFAULT_TITLE_ROI
    plines = core.ocr_lines(core.crop_rel(frame, p_roi), 4)
    panel = parse_panel(plines, index)
    if panel is None:
        return None
    if owner:   # dono já confirmado nesta loja: não precisa reler o título
        name, sure, raw = owner, True, owner
    else:
        name, sure, raw = read_title(core.crop_rel(frame, t_roi), cfg.get("shop_last_owner", ""))
    W, H = frame.size
    return {"found": True, "owner": name, "owner_sure": sure, "title": raw or "",
            "last_text": raw or "(título ilegível, provavelmente coberto pelo chat)", "panel": panel,
            "anchor": ((p_roi[0] + p_roi[2]) * W, p_roi[1] * H), "lines": plines,
            "reason": (f"loja detectada: {name}" if sure else f"loja detectada (dono incerto: {name or '?'})")}


def read_frame(frame, cfg, index, owner=None):
    """Lê a janela do jogo e devolve um dict: found (loja aberta), owner (None se ilegível), title (texto lido),
    panel (item selecionado), anchor (x, y da janela do jogo logo acima do painel do item), reason, lines.
    Primeiro tenta os recortes fixos (read_fixed); se o painel não está no lugar, procura na janela inteira:
    loja aberta = título "X's ... Store/Shop" OU painel com "N Ryo each" + "Stock: N"."""
    if not reading_on(cfg):   # interruptor desligado: nenhum OCR da janela da loja
        return {"found": False, "owner": None, "owner_sure": False, "title": "", "last_text": "", "panel": None, "anchor": None,
                "lines": [], "reason": "leitura de lojas desligada"}
    fixed = read_fixed(frame, cfg, index, owner)
    if fixed:
        return fixed
    t_roi, p_roi = None, None
    ox = oy = 0
    img = frame
    if t_roi and not p_roi:
        img = core.crop_rel(frame, t_roi)
    boxes = core.ocr_boxes(img, 2)
    lines = [t for t, _ in boxes]
    title = next((t for t in lines if parse_title(t) and not _CHAT.match(t)), None)
    owner = parse_title(title) if title else None
    panel = parse_panel(lines, index)
    anchor = None
    for t, (x, y, w, h) in boxes:
        if re.search(r"Stock\s*[:;.]", t, re.I):
            anchor = (x + w, y)   # canto direito do "Stock: N": o botão Registrar fica logo acima
            break
    if anchor is None and title:
        tb = next(b for t, b in boxes if t == title)
        anchor = (tb[0] + tb[2], tb[1] + tb[3])
    found = bool(title) or panel is not None
    last = title or next((t for t in lines if _TITLE_END.search(t) and not _CHAT.match(t)), "")
    if panel and not title:
        last = "(título ilegível, provavelmente coberto pelo chat)"
    if found:
        reason = f"loja detectada: {owner}" if owner else "loja detectada (dono não lido: vou perguntar)"
    elif not lines:
        reason = "OCR não leu nada na janela do jogo"
    else:
        reason = "procurando loja… (sem título “… Store/Shop” nem painel “Ryo each / Stock”)"
    return {"found": found, "owner": owner, "owner_sure": bool(owner), "title": title or "", "last_text": last, "panel": panel,
            "anchor": anchor, "reason": reason, "lines": lines}


class ShopWatcher(threading.Thread):
    """Vigia a tela a cada ~1,5 s enquanto `active()` for verdade. `detected` = (dono ou "", título) da loja aberta ou None;
    `panel` = leitura do item selecionado; `anchor` = ponto (tela) acima do painel; `reason`/`last_text` para diagnóstico."""

    def __init__(self, cfg, index, active, collecting, log=None):
        super().__init__(daemon=True)
        self.cfg, self.index, self.active, self.collecting, self.log = cfg, index, active, collecting, log
        self.detected, self.panel, self.anchor, self.status = None, None, None, ""
        self.owner, self.owner_sure = "", False
        self.reason, self.last_text, self.misses, self._logged = "conta não conectada", "", 0, None

    def run(self):
        if self.log:
            self.log("loja: vigia iniciado")
        while True:
            time.sleep(1.5 if not self.collecting() else 0.8)
            if not self.active() or not reading_on(self.cfg):
                self.detected, self.panel, self.anchor, self.misses = None, None, None, 0
                self.reason = "leitura de lojas desligada" if self.cfg.get("shop_token") and not reading_on(self.cfg) else "conta não conectada"
                continue
            try:
                hwnd = core.find_window(self.cfg["window_title"])
                rect = core.client_rect(hwnd)
                frame = core.grab_client(hwnd)
                if frame is None:
                    self.detected, self.anchor, self.reason = None, None, "jogo não encontrado ou minimizado"
                    continue
                r = read_frame(frame, self.cfg, self.index, self.owner if self.owner_sure else None)
                self.reason, self.last_text = r["reason"], r["last_text"]
                if r["found"]:
                    if r["owner"] and (r["owner_sure"] or not self.owner_sure):
                        self.owner, self.owner_sure = r["owner"], r["owner_sure"]
                    self.detected, self.panel, self.misses = (self.owner or "", r["title"] or "?"), r["panel"], 0
                    a = r["anchor"]
                    self.anchor = (rect[0] + int(a[0]), rect[1] + int(a[1])) if a else None
                else:
                    self.misses += 1
                    if self.misses >= 2:   # um quadro sem título não esconde o botão
                        self.detected, self.panel, self.anchor, self.owner, self.owner_sure = None, None, None, "", False
                if self.log and self.last_text != self._logged:
                    self._logged = self.last_text
                    self.log(f"loja: título lido {self.last_text!r} -> {self.reason}")
            except Exception as e:
                self.status = f"erro: {e.__class__.__name__}"
                self.reason = f"erro ao ler a tela ({e.__class__.__name__})"
                if self.log:
                    self.log(f"loja: erro na leitura: {e!r}")


# ---------- posição pelo minimapa ----------
MINIMAP_ROI = (0.879, 0.004, 0.113, 0.200)   # minimapa redondo (canto superior direito), em frações da janela do jogo
MIN_SCORE = 0.6                              # abaixo disso a posição não é enviada
_map_gray = {}


def _map_image(map_id_):
    """Imagem do mapa do site (1 px por tile) em tons de cinza; cache local em oremap-cache."""
    if map_id_ not in _map_gray:
        import cv2
        import numpy as np
        from PIL import Image
        from bosstimer import oremap
        im = Image.open(oremap._fetch_file(f"mundo/mapas/{map_id_}.webp")).convert("RGBA")
        bg = Image.new("RGBA", im.size, (0, 0, 0, 255))
        bg.alpha_composite(im)
        _map_gray[map_id_] = cv2.cvtColor(np.asarray(bg.convert("RGB")), cv2.COLOR_RGB2GRAY)
    return _map_gray[map_id_]


def locate_minimap(mini, map_id_, scales=(0.8, 0.9, 1.0, 1.1, 1.25), debug=None):
    """Posição do jogador (centro do minimapa) no mapa `map_id_`: casa o disco interno do minimapa (PIL) com a imagem do mapa em
    várias escalas (TM_CCOEFF_NORMED com máscara circular). Devolve (x, y, score) com x, y em 0..1, ou None."""
    import cv2
    import numpy as np
    M = _map_image(map_id_)
    g = cv2.cvtColor(np.asarray(mini.convert("RGB")), cv2.COLOR_RGB2GRAY)
    h, w = g.shape
    R = int(min(h, w) * 0.42)   # só o disco interno: sem a borda, o botão World e o relógio
    cy, cx = h // 2, w // 2
    crop = g[cy - R:cy + R, cx - R:cx + R]
    yy, xx = np.mgrid[-R:R, -R:R]
    mask = ((xx ** 2 + yy ** 2) <= R * R).astype(np.uint8)
    best = None
    for s in scales:
        t = cv2.resize(crop, None, fx=1 / s, fy=1 / s, interpolation=cv2.INTER_AREA)
        m = cv2.resize(mask, (t.shape[1], t.shape[0]), interpolation=cv2.INTER_NEAREST)
        if t.shape[0] >= M.shape[0] or t.shape[1] >= M.shape[1]:
            continue
        res = cv2.matchTemplate(M, t, cv2.TM_CCOEFF_NORMED, mask=m)
        res[~np.isfinite(res)] = 0
        _, mx, _, loc = cv2.minMaxLoc(res)
        if best is None or mx > best[0]:
            best = (mx, loc, t.shape, s)
    if best is None:
        return None
    mx, (lx, ly), (th, tw), s = best
    px, py = lx + tw / 2, ly + th / 2
    if debug:
        out = cv2.cvtColor(M, cv2.COLOR_GRAY2BGR)
        cv2.rectangle(out, (lx, ly), (lx + tw, ly + th), (0, 0, 255), 3)
        cv2.circle(out, (int(px), int(py)), 8, (0, 255, 255), -1)
        cv2.imwrite(str(debug), out)
    return px / M.shape[1], py / M.shape[0], float(mx)


def search_items(index, text, limit=30):
    """Itens do índice cujo nome (en/pt) contém o texto, ou parecidos; para o usuário escolher quando o OCR não casou."""
    import difflib
    k = items_norm(text)
    if not k:
        return []
    hits = [it for it in index.items if k in items_norm(it["en"]) or k in items_norm(it["pt"])]
    if len(hits) < limit:
        names = {items_norm(it["en"]): it for it in index.items}
        for n in difflib.get_close_matches(k, list(names), n=limit, cutoff=0.6):
            if names[n] not in hits:
                hits.append(names[n])
    return [it for it in hits if it.get("g")][:limit]


def items_norm(t):
    return re.sub(r"[^a-z0-9]+", " ", (t or "").lower()).strip()


def payload_items(items):
    """Itens como o site espera (sem os campos internos, como a chave de leitura)."""
    return [{k: x[k] for k in ("game_item_id", "name", "quantity", "price")} for x in items]
