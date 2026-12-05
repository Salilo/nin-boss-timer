"""Grupo (sala) dos dois lados: envia e recebe a lista de bosses pelo Supabase Realtime Broadcast.
Sem conta: o link do grupo é o segredo. Quem tem o link vê e edita a lista (a mudança mais nova vence)."""
import json
import threading
import time
import urllib.request
import uuid

REF = "gixbhxlnwxmpzbpztkvu"
URL = f"https://{REF}.supabase.co"
WS = f"wss://{REF}.supabase.co/realtime/v1/websocket"
KEY = "sb_publishable_41ZOPXye35mNRibpIhQT8Q_vshg_OLB"


TTL = 24 * 3600          # grupo vale 24 h a partir da criação (a hora vai dentro do código)
LEGACY_EXPIRES = 1796569200   # códigos antigos de 12 caracteres (sem hora): valem até 2026-12-06 15:00 UTC
_B36 = "0123456789abcdefghijklmnopqrstuvwxyz"


def new_code():
    """12 caracteres aleatórios + hora de criação em segundos (base 36). Igual ao site."""
    import secrets
    n, t = int(time.time()), ""
    while n:
        n, r = divmod(n, 36)
        t = _B36[r] + t
    return "".join(secrets.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(12)) + t.rjust(6, "0")


def expires_at(code):
    if len(code) == 18:
        try:
            return int(code[12:], 36) + TTL
        except ValueError:
            pass
    return LEGACY_EXPIRES


def active(code):
    """O código se o grupo ainda vale; senão vazio (o programa para de enviar e receber)."""
    return code if code and expires_at(code) > time.time() else ""


def left_text(sec):
    m = max(0, int(sec // 60))
    return f"{m // 60} h {m % 60:02d} min" if m >= 60 else f"{m} min"


def parse_room(text):
    """Aceita o link do grupo ou só o código."""
    text = (text or "").strip()
    return text.rstrip("/").split("/")[-1].split("?")[0].lower() if text else ""


def to_wire(e):
    """Entrada do Timers -> mensagem (tempos em ms)."""
    return {"boss_id": e["boss_id"], "name": e["name"], "map": e["map"], "state": e["state"], "respawn_s": e.get("respawn_s", 0),
            "died_at": int(e["died_at"] * 1000), "respawn_at": int(e["respawn_at"] * 1000), "remaining": int(e["remaining"]),
            "seen_at": int(e["seen_at"] * 1000), "updated": int(e["updated"] * 1000), "src": e.get("src", "")}


def send(room, entries):
    body = json.dumps({"messages": [{"topic": f"boss-room-{room}", "event": "state", "private": False,
                                     "payload": {"timers": entries, "sent_at": int(time.time() * 1000)}}]}).encode()
    req = urllib.request.Request(URL + "/realtime/v1/api/broadcast", data=body, method="POST",
                                 headers={"apikey": KEY, "Authorization": "Bearer " + KEY, "Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=15).read()


class Publisher(threading.Thread):
    """Manda a lista inteira a cada 10 s (quem entra depois recebe tudo) e logo após mudanças."""

    def __init__(self, get_room, get_wire):
        super().__init__(daemon=True)
        self.get_room, self.get_wire = get_room, get_wire
        self.kick = threading.Event()
        self.status = "sem grupo"

    def run(self):
        while True:
            self.kick.wait(10)
            self.kick.clear()
            room = self.get_room()
            if not room:
                self.status = "sem grupo"
                continue
            try:
                send(room, [to_wire(e) for e in self.get_wire()])
                self.status = "grupo ok"
            except Exception as e:
                self.status = f"grupo: erro ao enviar ({e.__class__.__name__})"


class Receiver(threading.Thread):
    """Escuta o grupo (WebSocket do Realtime) e entrega as listas recebidas a on_state(entries)."""

    def __init__(self, get_room, on_state):
        super().__init__(daemon=True)
        self.get_room, self.on_state = get_room, on_state
        self.status = ""
        self._ws = None
        self._room = None

    def run(self):
        import websocket
        while True:
            room = self.get_room()
            if not room:
                self.status = ""
                time.sleep(1)
                continue
            self._room = room
            try:
                ws = websocket.create_connection(f"{WS}?apikey={KEY}&vsn=1.0.0", timeout=30)
                self._ws = ws
                ws.settimeout(15)
                topic = f"realtime:boss-room-{room}"
                ws.send(json.dumps({"topic": topic, "event": "phx_join", "ref": "1", "join_ref": "1",
                                    "payload": {"config": {"broadcast": {"self": False}, "presence": {"key": ""},
                                                           "postgres_changes": [], "private": False}}}))
                last_beat = time.time()
                self.status = "recebendo"
                while self.get_room() == room:
                    try:
                        raw = ws.recv()
                    except websocket.WebSocketTimeoutException:
                        raw = None
                    if time.time() - last_beat > 20:
                        ws.send(json.dumps({"topic": "phoenix", "event": "heartbeat", "payload": {}, "ref": str(uuid.uuid4())[:6]}))
                        last_beat = time.time()
                    if not raw:
                        continue
                    msg = json.loads(raw)
                    if msg.get("event") == "broadcast":
                        inner = msg.get("payload", {})
                        if inner.get("event") == "state":
                            self.on_state((inner.get("payload") or {}).get("timers") or [])
                ws.close()
            except Exception as e:
                self.status = f"grupo: sem conexão ({e.__class__.__name__}), tentando de novo"
                time.sleep(3)
