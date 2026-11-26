"""
Спільне для сервера, клієнта й локальної гри:
геометрія, фізика, протокол, налаштування.

Головне правило проєкту: всі швидкості — в px ЗА СЕКУНДУ, а не за кадр.
Сервер множить їх на реальний dt, тому гра не залежить від FPS і від
того, як часто клієнт надсилає пакети.
"""

import json
import socket

# ---------------------------------------------------------------- геометрія
WIDTH, HEIGHT = 800, 600
FIELD_TOP = 60                       # граємо під смугою з рахунком
FIELD_BOTTOM = HEIGHT
PADDLE_W, PADDLE_H = 20, 100
PADDLE_X = 20                        # відступ ракетки від краю
BALL_R = 10

PADDLE_LEFT_FACE = PADDLE_X + PADDLE_W                     # 40
PADDLE_RIGHT_FACE = WIDTH - PADDLE_X - PADDLE_W            # 760

# ---------------------------------------------------------------- фізика
PADDLE_SPEED = 520.0                 # px/с
BALL_SPEED = 330.0                   # px/с
BALL_MAX_SPEED = 900.0
BALL_SPEEDUP = 1.045                 # прискорення на кожен удар ракетки
BALL_MAX_ANGLE = 0.9                 # ~52° від горизонталі
WIN_SCORE = 10
COUNTDOWN_START = 3
SERVE_DELAY = 0.9                    # пауза після гола
TICK_HZ = 60

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 8080

# ---------------------------------------------------------------- кольори
# «Домашня» палітра: тепле дерево, крем, глина, шавлія, мед.
BG = (43, 33, 28)                    # поле: темний горіх
BG_MENU = (52, 39, 32)               # меню: тепле дерево
LINE = (74, 58, 48)                  # лінії поля
LINE2 = (88, 70, 58)
PANEL = (72, 55, 45)                 # кнопки, поля вводу
PANEL_HI = (92, 71, 58)
FG = (250, 238, 220)                 # крем
DIM = (178, 156, 134)                # какао
LEFT_C = (143, 188, 143)             # шавлія
RIGHT_C = (232, 93, 117)             # полуничка
STRAWBERRY = RIGHT_C
BALL_C = (255, 244, 224)
GOLD = (240, 190, 90)                # мед
ACCENT = (240, 178, 96)              # теплий бурштин
ACCENT2 = (214, 150, 120)            # персик


# ---------------------------------------------------------------- домашні жарти
MENU_JOKES = [
    "Чай заварено, печиво на столі — можна грати.",
    "М'яч швидкий, а тапочки ще швидші.",
    "Мама сказала: «Ще одну партію — і за стіл».",
    "Ракетка легка, пульт від телевізора — важчий.",
    "Бабуся б уже виграла. Але вона на кухні.",
    "Кіт вважає, що м'яч — це його м'яч.",
    "Грай чесно: борщ усе бачить.",
    "Сусіди чують кожен удар. Вони вболівають.",
    "Плед — обов'язковий. Правила — необов'язкові.",
    "Тут навіть програти — затишно.",
]
WIN_JOKES = [
    "Печиво — переможцю!",
    "Чайник свистить на твою честь.",
    "Кіт вражений. Майже.",
    "Тепер можна й пиріжок.",
    "Бабуся пишається. Тихо.",
]
LOSE_JOKES = [
    "Нічого, чай усе одно смачний.",
    "М'яч просто образився на тапочки.",
    "Реванш? Печиво на кону.",
    "Це все килим, він слизький.",
    "Борщ не засуджує. Ну майже.",
]
PAUSE_JOKES = [
    "Пауза: підлий кіт ліг на клавіатуру.",
    "Пауза: чайник закипів.",
    "Пауза: хтось дзвонить у двері.",
    "Пауза: пиріжки не чекають.",
]


# ---------------------------------------------------------------- утиліти
def mix(c1, c2, k):
    """Змішує два кольори: k=0 -> c1, k=1 -> c2 (для шлейфу й світіння без альфи)."""
    return tuple(int(a + (b - a) * k) for a, b in zip(c1, c2))


def clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def predict_ball(ball: dict, age: float, max_age: float = 0.1):
    """
    Де м'яч зараз, якщо останній пакет прийшов `age` секунд тому.
    Не екстраполюємо довше max_age (при лагу краще зупинитись, ніж полетіти
    крізь стіну) і не виходимо за верх/низ поля.
    """
    age = clamp(age, 0.0, max_age)
    x = ball.get("x", WIDTH / 2) + ball.get("vx", 0.0) * age
    y = ball.get("y", HEIGHT / 2) + ball.get("vy", 0.0) * age
    return x, clamp(y, FIELD_TOP + BALL_R, FIELD_BOTTOM - BALL_R)


def parse_address(text: str, default_port: int = DEFAULT_PORT):
    """'192.168.0.5' / '192.168.0.5:9000' -> (host, port)."""
    text = (text or "").strip()
    if not text:
        return DEFAULT_HOST, default_port
    if ":" in text:
        host, _, port = text.rpartition(":")
        try:
            return (host or DEFAULT_HOST), int(port)
        except ValueError:
            return text, default_port
    return text, default_port


def local_ip() -> str:
    """IP цієї машини в локальній мережі (щоб друг міг підключитись)."""
    s = None
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))       # UDP: пакет не надсилається
        return s.getsockname()[0]
    except OSError:
        return "127.0.0.1"
    finally:
        if s:
            s.close()


class LineReader:
    """
    Розбирає потік байтів на рядки.

    TCP — це потік, а не черга повідомлень. Один recv(1024) може віддати
    пів пакета або півтора. Без такого буфера `data == "UP"` не працює надійно.
    """

    def __init__(self):
        self._buf = ""

    def feed(self, chunk: bytes):
        self._buf += chunk.decode("utf-8", "replace")
        lines = []
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            line = line.strip()
            if line:
                lines.append(line)
        if len(self._buf) > 65536:       # захист від сміття
            self._buf = ""
        return lines


def encode_state(state) -> bytes:
    return (json.dumps(state, separators=(",", ":")) + "\n").encode()


def encode_cmd(cmd: str) -> bytes:
    return (cmd + "\n").encode()


# ---------------------------------------------------------------- налаштування
class Settings:
    """Спільний стан між лаунчером, локальною грою й мережевою."""

    def __init__(self):
        self.volume = 0.8
        self.muted = False
        self.theme = "home"             # home | neon (стиль поля)
        self.difficulty = 1              # 0 легко, 1 нормально, 2 складно
        self.port = DEFAULT_PORT
        self.host_text = DEFAULT_HOST
        self.audio = None

    def apply_audio(self):
        if self.audio:
            self.audio.set_volume(0.0 if self.muted else self.volume)
