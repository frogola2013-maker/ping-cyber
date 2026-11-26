"""
Лаунчер + мережевий клієнт в одному файлі:
меню → локальна гра / хостинг / підключення.

Запуск (з папки проєкту):
    python3 launcher.py
    python3 launcher.py join 192.168.0.5      # відразу підключитись
    python3 launcher.py host 8080             # відразу підняти сервер
"""

import collections
import json
import math
import os
import random
import socket
import subprocess
import sys
import threading
import time

import pygame

from audio import Audio
from common import (
    ACCENT, ACCENT2, BALL_C, BG, BG_MENU, BALL_R, LINE, LINE2, PANEL_HI, DEFAULT_PORT, DIM, FG, FIELD_BOTTOM,
    FIELD_TOP, GOLD, HEIGHT, LEFT_C, PADDLE_H, PADDLE_W, PADDLE_X, PANEL,
    RIGHT_C, WIDTH, mix, LineReader, Settings, MENU_JOKES, WIN_JOKES, LOSE_JOKES, encode_cmd, local_ip,
    parse_address, predict_ball,
)
from game import run_local
from oscilloscope_style import OscilloscopeTheme, ball_speed
import ui
from ui import Button, TextInput, draw_ball_fx

DIFF_NAMES = ["Легко", "Нормально", "Складно"]
HERE = os.path.dirname(os.path.abspath(__file__))


class NetClient:
    """Тонка обгортка над сокетом: один потік-читач, безпечний send."""

    def __init__(self, host: str, port: int):
        self.host = host
        self.port = port
        self.sock = None
        self.reader = LineReader()
        self.my_id = None
        self.state = {}
        self.state_time = 0.0
        self.pending_events = []
        self._ev_lock = threading.Lock()
        self.connected = False
        self.bye = False
        self.error = None
        self._send_lock = threading.Lock()
        self._stop = threading.Event()

    def connect(self) -> bool:
        try:
            sock = socket.create_connection((self.host, self.port), timeout=5.0)
            sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(None)
        except OSError as e:
            self.error = str(e)
            return False
        self.sock = sock
        self.connected = True
        self.error = None
        threading.Thread(target=self._reader, daemon=True).start()
        return True

    def _reader(self):
        while not self._stop.is_set():
            try:
                chunk = self.sock.recv(4096)
            except OSError:
                break
            if not chunk:
                break
            for line in self.reader.feed(chunk):
                if line.startswith("HELLO"):
                    parts = line.split()
                    if len(parts) >= 2 and parts[1].isdigit():
                        self.my_id = int(parts[1])
                    continue
                try:
                    data = json.loads(line)
                except json.JSONDecodeError:
                    continue
                if data.get("bye"):
                    self.bye = True
                    break
                with self._ev_lock:
                    self.pending_events.extend(data.get("events") or [])
                self.state_time = time.perf_counter()
                self.state = data
        self.connected = False

    def pop_events(self):
        with self._ev_lock:
            ev, self.pending_events = self.pending_events, []
        return ev

    def send(self, text: str):
        if not self.connected or not self.sock:
            return
        with self._send_lock:
            try:
                self.sock.sendall(encode_cmd(text))
            except OSError:
                self.connected = False

    def close(self):
        self._stop.set()
        self.connected = False
        if self.sock:
            try:
                self.sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None


class PongClient:
    def __init__(self, settings, host: str, port: int, hosting: bool = False):
        self.settings = settings
        self.audio: Audio = settings.audio
        self.host, self.port = host, port
        self.net = NetClient(host, port)
        self.screen = pygame.display.get_surface()
        self.hosting = hosting
        self.end_reason = ""
        pygame.display.set_caption(f"Пінг-Понг — {host}:{port}")
        self.clock = pygame.time.Clock()

        self.font_big = pygame.font.SysFont("dejavusans", 72, bold=True)
        self.font_res = pygame.font.SysFont("dejavusans", 46, bold=True)
        self.font_mid = pygame.font.SysFont("dejavusans", 36, bold=True)
        self.font_s = pygame.font.SysFont("dejavusans", 22)

        self.running = True
        self.rematch_sent = False
        self.you_winner = None
        self.smooth = {}
        self.quip = ""
        self.ball_vis = None
        self.theme = OscilloscopeTheme()
        self.trail = collections.deque(maxlen=9)

    # ---------------------------------------------------------- цикл
    def connect(self, server_proc=None) -> bool:
        """Підключається; для власного сервера повторює спроби, доки він стартує."""
        tries = 10 if self.hosting else 1
        for _ in range(tries):
            if self.net.connect():
                return True
            if server_proc is not None and server_proc.poll() is not None:
                self.net.error = "сервер не запустився (порт зайнятий?)"
                break
            pygame.event.pump()
            time.sleep(0.3)
        return False

    def run(self):
        """Повертає текст причини завершення ('' — вийшли самі)."""
        self.audio.start_music()
        while self.running:
            dt = min(self.clock.tick(120) / 1000.0, 0.1)    # завжди, без continue
            self.handle_events()
            self.send_input()
            self.play_sounds()
            self.draw(dt)
        self.net.send("BYE")
        self.net.close()
        self.audio.stop_music()
        return self.end_reason

    def handle_events(self):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    self.running = False
                elif e.key in (pygame.K_k, pygame.K_r, pygame.K_RETURN):
                    if self.net.state.get("winner") is not None:
                        self.net.send("REMATCH")
                        self.rematch_sent = True
                        self.audio.play("click")
                elif e.key == pygame.K_m:
                    self.settings.muted = not self.settings.muted
                    self.settings.apply_audio()

        if not self.net.connected and not self.net.bye:
            if self.net.state.get("winner") is None:
                self.end_reason = "З'єднання з сервером втрачено"
            self.running = False

    def send_input(self):
        keys = pygame.key.get_pressed()
        up = 1 if (keys[pygame.K_w] or keys[pygame.K_UP]) else 0
        down = 1 if (keys[pygame.K_s] or keys[pygame.K_DOWN]) else 0
        self.net.send(f"IN {up} {down}")

    def play_sounds(self):
        for ev in self.net.pop_events():
            if ev in ("wall_hit", "platform_hit", "score", "win"):
                self.audio.play(ev)
                strength = {"wall_hit": 0.5, "platform_hit": 0.8, "score": 1.3}.get(ev)
                if strength and self.ball_vis:
                    self.theme.pulse(self.ball_vis[0], strength)

    # ---------------------------------------------------------- рендер
    def draw(self, dt):
        s = self.screen
        state = self.net.state
        self.theme.update(dt)
        if not state:
            self.draw_waiting()
            pygame.display.flip()
            return
        if self.neon:
            self.theme.draw_field(s)
        else:
            s.fill(BG)

        if state.get("winner") is None:        # новий раунд / реванш
            self.you_winner = None
            self.rematch_sent = False

        if not self.neon:
            self.draw_field()
        self.draw_paddles(state, dt)
        self.draw_ball(state, dt)
        self.draw_score(state)

        phase = state.get("phase")
        if state.get("countdown"):
            self._overlay_countdown(str(state["countdown"]))
        elif phase == "wait":
            self._center_text("Очікування гравців...", self.font_mid, FG, HEIGHT // 2)
        elif state.get("winner") is not None:
            self.draw_result(state)
        elif self.net.bye:
            self._center_text("Гру завершено сервером", self.font_mid, FG, HEIGHT // 2)

        pygame.display.flip()

    @property
    def neon(self):
        return self.settings.theme == "neon"

    def draw_waiting(self):
        """Екран до першого пакета стану: підключення / очікування суперника."""
        s = self.screen
        s.fill(BG_MENU)
        title = ("Очікування суперника..." if self.net.my_id is not None
                 else "Підключення...")
        t = self.font_mid.render(title, True, FG)
        s.blit(t, (WIDTH // 2 - t.get_width() // 2, HEIGHT // 2 - 40))
        if self.net.my_id is not None:
            info = f"Сервер: {self.host}:{self.port}"
            if self.hosting:
                info += f"   ·   друг підключається на {local_ip()}:{self.port}"
            i = self.font_s.render(info, True, ACCENT)
            s.blit(i, (WIDTH // 2 - i.get_width() // 2, HEIGHT // 2 + 20))
        tip = self.font_s.render("Esc — вийти", True, DIM)
        s.blit(tip, (WIDTH // 2 - tip.get_width() // 2, HEIGHT - 50))

    def draw_field(self):
        s = self.screen
        pygame.draw.rect(s, LINE, (0, FIELD_TOP, WIDTH, 2))
        for y in range(FIELD_TOP + 10, FIELD_BOTTOM, 30):
            pygame.draw.rect(s, LINE2, (WIDTH // 2 - 1, y, 2, 16))

    def draw_paddles(self, state, dt):
        s = self.screen
        paddles = state.get("paddles", {})
        for pid, x, color in (("0", PADDLE_X, LEFT_C),
                              ("1", WIDTH - PADDLE_X - PADDLE_W, RIGHT_C)):
            if pid not in paddles:
                continue
            target = paddles[pid]
            cur = self.smooth.get(pid, target)
            cur += (target - cur) * min(1.0, dt * 22.0)
            self.smooth[pid] = cur
            rect = (x, int(cur), PADDLE_W, PADDLE_H)
            if self.neon:
                self.theme.draw_paddle(s, rect, self.theme.left_neon if pid == "0"
                                       else self.theme.right_neon)
            else:
                pygame.draw.rect(s, color, rect, border_radius=4)

    def draw_ball(self, state, dt):
        ball = state.get("ball") or {}
        age = time.perf_counter() - self.net.state_time
        tx, ty = predict_ball(ball, age)

        if self.ball_vis is None:
            self.ball_vis = [tx, ty]
        else:
            vx, vy = self.ball_vis
            # великий стрибок — гол або подача: не тягнемо м'яч через поле
            if abs(tx - vx) > 80 or abs(ty - vy) > 80:
                self.ball_vis = [tx, ty]
                self.trail.clear()
                self.theme.reset_trail()
            else:
                k = min(1.0, dt * 30.0)
                self.ball_vis = [vx + (tx - vx) * k, vy + (ty - vy) * k]

        if self.neon:
            self.theme.draw_ball(self.screen, self.ball_vis, ball_speed(ball))
        else:
            draw_ball_fx(self.screen, self.trail, self.ball_vis)

    def draw_score(self, state):
        scores = state.get("scores", [0, 0])
        me = self.net.my_id
        left = self.font_mid.render(str(scores[0]), True, FG)
        right = self.font_mid.render(str(scores[1]), True, FG)
        self.screen.blit(left, (WIDTH // 2 - 60 - left.get_width() // 2, 12))
        self.screen.blit(right, (WIDTH // 2 + 60 - right.get_width() // 2, 12))
        if me is not None:
            tag = "ти зліва" if me == 0 else "ти справа"
            t = self.font_s.render(tag, True, DIM)
            self.screen.blit(t, (WIDTH // 2 - t.get_width() // 2, 34))

    def _center_text(self, text, font, color, y):
        t = font.render(text, True, color)
        self.screen.blit(t, (WIDTH // 2 - t.get_width() // 2, y - t.get_height() // 2))

    def _overlay_countdown(self, text):
        veil = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        veil.fill((0, 0, 0, 120))
        self.screen.blit(veil, (0, 0))
        self._center_text(text, self.font_big, FG, HEIGHT // 2)

    def draw_result(self, state):
        veil = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        veil.fill((0, 0, 0, 190))
        self.screen.blit(veil, (0, 0))

        if self.you_winner is None:
            self.you_winner = state["winner"] == self.net.my_id
            self.quip = random.choice(WIN_JOKES if self.you_winner else LOSE_JOKES)

        if self.you_winner:
            self._center_text("Ти переміг!", self.font_big, GOLD, HEIGHT // 2 - 40)
        else:
            self._center_text("Пощастить наступним разом!", self.font_res, GOLD,
                              HEIGHT // 2 - 40)

        q = self.font_s.render(self.quip, True, FG)
        self.screen.blit(q, (WIDTH // 2 - q.get_width() // 2, HEIGHT // 2 + 40))

        if self.net.bye or not self.net.connected:
            hint = "Сервер закрив партію · Esc — вихід"
        elif self.rematch_sent:
            hint = "Чекаємо на суперника..."
        else:
            hint = "К — рестарт · Esc — вихід"
        self._center_text(hint, self.font_s, GOLD, HEIGHT // 2 + 100)


class Launcher:
    def __init__(self):
        pygame.init()
        self.screen = pygame.display.set_mode((WIDTH, HEIGHT))
        pygame.display.set_caption("Пінг-Понг — вдома")
        self.clock = pygame.time.Clock()
        self.font_big = pygame.font.SysFont("dejavusans", 84, bold=True)
        self.font_mid = pygame.font.SysFont("dejavusans", 34, bold=True)
        self.font_s = pygame.font.SysFont("dejavusans", 22)
        self.font_xs = pygame.font.SysFont("dejavusans", 18)

        self.settings = Settings()
        self.settings.audio = Audio()
        self.settings.apply_audio()

        self.running = True
        self.page = "menu"
        self.server_proc = None
        self.hosting = False
        self.status = ""
        self.backdrop = None
        self.menu_theme = OscilloscopeTheme()
        rnd = random.Random(7)
        self.floaters = [(rnd.random(), rnd.random(), rnd.uniform(0.6, 1.6),
                          rnd.randint(8, 22), i % 3 == 2) for i in range(16)]
        self.joke = random.choice(MENU_JOKES)
        self.joke_t = time.time()

        self.host_input = TextInput((0, 0, 0, 0), "127.0.0.1", self.font_s)
        self.port_input = TextInput((0, 0, 0, 0), str(DEFAULT_PORT), self.font_s,
                                    numbers_only=True)
        self.focus = "host"
        self.build()

    def build(self):
        bx, bw, bh = WIDTH // 2 - 170, 340, 54
        y = 268
        self.menu_buttons = [
            Button((bx, y, bw, bh), "Грати проти AI", self.start_local),
            Button((bx, y + 68, bw, bh), "Створити гру (хостинг)", self.start_host),
            Button((bx, y + 136, bw, bh), "Підключитись", self.open_join),
            Button((bx, y + 204, bw, bh), "Налаштування", self.open_settings),
            Button((bx, y + 272, bw, bh), "Вихід", self.quit),
        ]
        self.back_button = Button((30, HEIGHT - 74, 140, 46), "Назад", self.back)

        self.host_input.rect = pygame.Rect(WIDTH // 2 - 170, 210, 250, 46)
        self.port_input.rect = pygame.Rect(WIDTH // 2 + 100, 210, 90, 46)

        self.join_buttons = [
            Button((WIDTH // 2 - 170, 300, 340, 54), "Підключитись", self.start_join),
        ]

        self.settings_buttons = [
            Button((WIDTH // 2 - 200, 250, 56, 48), "−", lambda: self.volume(-0.1)),
            Button((WIDTH // 2 + 144, 250, 56, 48), "+", lambda: self.volume(0.1)),
            Button((WIDTH // 2 - 200, 350, 200, 48), "Звук", self.toggle_mute),
            Button((WIDTH // 2, 350, 200, 48), "Складність", self.cycle_difficulty),
            Button((WIDTH // 2 - 200, 420, 400, 48), "Стиль поля", self.cycle_theme),
        ]

    def volume(self, delta):
        s = self.settings
        s.volume = max(0.0, min(1.0, round(s.volume + delta, 2)))
        s.apply_audio()
        self.settings.audio.play("click")

    def toggle_mute(self):
        self.settings.muted = not self.settings.muted
        self.settings.apply_audio()
        self.settings.audio.play("click")

    def cycle_difficulty(self):
        self.settings.difficulty = (self.settings.difficulty + 1) % 3
        self.settings.audio.play("click")

    @property
    def neon(self):
        return self.settings.theme == "neon"

    def cycle_theme(self):
        self.settings.theme = "neon" if self.settings.theme == "home" else "home"
        ui.set_neon(self.neon)
        self.settings.audio.play("click")

    def open_settings(self):
        self.page = "settings"
        self.settings.audio.play("click")

    def open_join(self):
        self.page = "join"
        self.settings.audio.play("click")

    def back(self):
        self.page = "menu"
        self.status = ""
        self.settings.audio.play("click")

    def quit(self):
        self.running = False

    def start_local(self):
        self.settings.audio.play("click")
        self.settings.audio.stop_music(300)
        run_local(self.settings)
        self.restore_window()

    def restore_window(self):
        self.screen = pygame.display.get_surface() or pygame.display.set_mode((WIDTH, HEIGHT))
        pygame.display.set_caption("Пінг-Понг — вдома")
        self.page = "menu"
        self.settings.audio.start_music()

    def start_host(self):
        """Піднімає server.py окремим процесом і сам підключається до нього."""
        self.settings.audio.play("click")
        port = self.settings.port
        if self.server_proc is None or self.server_proc.poll() is not None:
            try:
                self.server_proc = subprocess.Popen(
                    [sys.executable, os.path.join(HERE, "server.py"), str(port)],
                    cwd=HERE,
                )
            except OSError as e:
                self.status = f"Не вдалось запустити сервер: {e}"
                return
        self.hosting = True
        self.open_client(f"127.0.0.1:{port}")

    def open_client(self, address):
        host, port = parse_address(address, self.settings.port)
        self.settings.audio.stop_music(300)

        client = PongClient(self.settings, host, port, hosting=self.hosting)
        # перший кадр одразу, щоб не висіти чорним на час підключення
        client.draw_waiting()
        pygame.display.flip()

        if client.connect(self.server_proc):
            self.status = client.run()
        else:
            self.status = (f"Не підключився до {host}:{port}: "
                           f"{client.net.error or 'сервер недоступний'}")
            if self.hosting:
                self.stop_server()
        self.restore_window()

    def start_join(self):
        addr = self.host_input.text.strip() or "127.0.0.1"
        try:
            port = int(self.port_input.text.strip() or DEFAULT_PORT)
        except ValueError:
            self.status = "Порт має бути числом"
            return
        self.settings.audio.play("click")
        self.hosting = False
        # якщо порт вписали в поле адреси ("1.2.3.4:9000") — він важливіший
        self.open_client(addr if ":" in addr else f"{addr}:{port}")

    def draw(self):
        self.draw_backdrop()
        if self.page == "menu":
            self.draw_menu()
        elif self.page == "join":
            self.draw_join()
        else:
            self.draw_settings()
        pygame.display.flip()

    def make_backdrop(self):
        """Тепле дерево з ледь помітною «пледовою» клітинкою й віньєткою."""
        surf = pygame.Surface((WIDTH, HEIGHT))
        surf.fill(BG_MENU)
        for x in range(0, WIDTH, 40):
            pygame.draw.rect(surf, (57, 43, 35), (x, 0, 18, HEIGHT))
        for y in range(0, HEIGHT, 40):
            pygame.draw.rect(surf, (57, 43, 35), (0, y, WIDTH, 18))
        veil = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
        for i in range(10):                      # віньєтка по краях
            pygame.draw.rect(veil, (20, 12, 8, 14), (i * 12, i * 9, WIDTH - i * 24,
                                                     HEIGHT - i * 18), 12)
        surf.blit(veil, (0, 0))
        return surf

    def draw_backdrop(self):
        if self.neon:                      # неон: сітка + жива хвиля на весь екран
            self.menu_theme.update(1 / 60)
            self.menu_theme.draw_field(self.screen)
            return
        if self.backdrop is None:
            self.backdrop = self.make_backdrop()
        self.screen.blit(self.backdrop, (0, 0))
        # вайб: повільно пливуть м'ячики й ракетки
        t = time.time()
        for i, (fx, fy, sp, r, kind) in enumerate(self.floaters):
            x = (fx * WIDTH + t * sp * 18) % (WIDTH + 80) - 40
            y = fy * HEIGHT + math.sin(t * sp * 0.6 + i) * 22
            if kind == 0:
                pygame.draw.circle(self.screen, mix(BG_MENU, ACCENT, 0.16), (int(x), int(y)), r)
            else:
                pygame.draw.rect(self.screen, mix(BG_MENU, RIGHT_C, 0.16),
                                 (int(x), int(y), 10, r * 3), border_radius=5)

    def draw_rally(self):
        """Маленький м'ячик, що ліниво літає між двома ракетками над заголовком."""
        s = self.screen
        t = time.time()
        span = 300
        phase = (t * 0.45) % 2.0
        k = phase if phase <= 1 else 2 - phase
        bx = WIDTH // 2 - span // 2 + span * k
        by = 46 + 9 * abs(((t * 1.3) % 2) - 1)
        lc, rc = ((self.menu_theme.left_neon, self.menu_theme.right_neon)
                  if self.neon else (LEFT_C, RIGHT_C))
        for x, col in ((WIDTH // 2 - span // 2 - 24, lc),
                       (WIDTH // 2 + span // 2 + 10, rc)):
            pygame.draw.rect(s, col, (x, 26, 14, 44), border_radius=6)
        pygame.draw.circle(s, BALL_C, (int(bx), int(by)), 7)

    def draw_joke(self):
        now = time.time()
        if now - self.joke_t > 8.0:
            self.joke_t = now
            self.joke = random.choice([j for j in MENU_JOKES if j != self.joke])
        j = self.font_xs.render(self.joke, True, DIM)
        self.screen.blit(j, (WIDTH // 2 - j.get_width() // 2, 232))

    def draw_snacks(self):
        """Чашка чаю з парком (ліворуч) і печиво (праворуч), намальовані примітивами."""
        s = self.screen
        t = time.time()
        # чашка
        cx, cy = 112, 470
        pygame.draw.ellipse(s, (36, 27, 22), (cx - 52, cy + 38, 104, 18))     # тінь
        pygame.draw.rect(s, FG, (cx - 34, cy - 6, 68, 50), border_bottom_left_radius=26,
                         border_bottom_right_radius=26)
        pygame.draw.ellipse(s, (150, 96, 56), (cx - 34, cy - 14, 68, 16))     # чай
        pygame.draw.ellipse(s, DIM, (cx - 34, cy - 14, 68, 16), 2)
        pygame.draw.arc(s, FG, (cx + 22, cy + 2, 34, 30), -1.57, 1.57, 5)     # ручка
        pygame.draw.rect(s, ACCENT2, (cx - 34, cy + 16, 68, 6))
        for i in range(3):                                                      # пара
            x0 = cx - 16 + i * 16
            pts = [(x0 + math.sin(t * 2 + i + k * 0.7) * 5, cy - 24 - k * 9)
                   for k in range(5)]
            pygame.draw.lines(s, DIM, False, pts, 2)
        # печиво
        kx, ky = WIDTH - 112, 480 + math.sin(t * 1.5) * 3
        pygame.draw.circle(s, (36, 27, 22), (kx + 3, int(ky) + 6), 40)
        pygame.draw.circle(s, (214, 160, 92), (kx, int(ky)), 40)
        pygame.draw.circle(s, (232, 184, 116), (kx, int(ky)), 40, 3)
        for dx, dy in ((-16, -14), (12, -20), (18, 6), (-10, 12), (2, -2), (-26, 6)):
            pygame.draw.circle(s, (84, 52, 36), (kx + dx, int(ky) + dy), 5)

    def draw_menu(self):
        s = self.screen
        self.draw_rally()
        mt = self.menu_theme
        shadow = self.font_big.render("PONG", True, (0, 80, 100) if self.neon else (30, 22, 18))
        title = self.font_big.render("PONG", True, mt.text_main if self.neon else FG)
        tx = WIDTH // 2 - title.get_width() // 2
        s.blit(shadow, (tx + 4, 96 + 5))
        s.blit(title, (tx, 96))
        sub = self.font_s.render("затишна партійка", True,
                                 mt.center_wave if self.neon else ACCENT)
        s.blit(sub, (WIDTH // 2 - sub.get_width() // 2, 196))
        self.draw_joke()
        if not self.neon:
            self.draw_snacks()

        mx, my = pygame.mouse.get_pos()
        for b in self.menu_buttons:
            b.hover = b.rect.collidepoint(mx, my)
            b.draw(s, self.font_s)

        if self.status:
            st = self.font_xs.render(self.status, True, ACCENT2)
            s.blit(st, (WIDTH // 2 - st.get_width() // 2, HEIGHT - 40))

    def draw_join(self):
        s = self.screen
        head = self.font_mid.render("Підключення до сервера", True, FG)
        s.blit(head, (WIDTH // 2 - head.get_width() // 2, 110))

        s.blit(self.font_s.render("Адреса", True, DIM), (WIDTH // 2 - 170, 182))
        s.blit(self.font_s.render("Порт", True, DIM), (WIDTH // 2 + 100, 182))

        self.host_input.draw(s, active=self.focus == "host")
        self.port_input.draw(s, active=self.focus == "port")

        mx, my = pygame.mouse.get_pos()
        for b in self.join_buttons:
            b.hover = b.rect.collidepoint(mx, my)
            b.draw(s, self.font_s)

        hint = self.font_xs.render(
            "Tab — перемикання полів · Enter — підключитись · Esc — назад",
            True, DIM)
        s.blit(hint, (WIDTH // 2 - hint.get_width() // 2, 380))

        if self.status:
            st = self.font_s.render(self.status, True, (240, 130, 110))
            s.blit(st, (WIDTH // 2 - st.get_width() // 2, 440))

        self.back_button.hover = self.back_button.rect.collidepoint(mx, my)
        self.back_button.draw(s, self.font_s)

    def draw_settings(self):
        s = self.screen
        head = self.font_mid.render("Налаштування", True, FG)
        s.blit(head, (WIDTH // 2 - head.get_width() // 2, 110))

        s.blit(self.font_s.render("Гучність", True, DIM), (WIDTH // 2 - 200, 205))

        bar = pygame.Rect(WIDTH // 2 - 130, 258, 264, 32)
        pygame.draw.rect(s, PANEL, bar, border_radius=8)
        fill = bar.copy()
        fill.width = int(bar.width * self.settings.volume)
        pygame.draw.rect(s, ACCENT, fill, border_radius=8)
        pct = self.font_s.render(f"{int(self.settings.volume * 100)}%", True, FG)
        s.blit(pct, (WIDTH // 2 - pct.get_width() // 2, 262))

        mx, my = pygame.mouse.get_pos()
        for b in self.settings_buttons:
            if b.label.startswith("Звук"):
                b.label = "Звук: вимк." if self.settings.muted else "Звук: увімк."
            elif b.label.startswith("Стиль"):
                b.label = ("Стиль поля: неон-осцилограф" if self.settings.theme == "neon"
                           else "Стиль поля: домашній")
            elif b.label.startswith("Складність"):
                b.label = f"Складність: {DIFF_NAMES[self.settings.difficulty]}"
            b.hover = b.rect.collidepoint(mx, my)
            b.draw(s, self.font_s)

        self.back_button.hover = self.back_button.rect.collidepoint(mx, my)
        self.back_button.draw(s, self.font_s)

    def handle_click(self, pos):
        if self.page == "menu":
            for b in self.menu_buttons:
                if b.rect.collidepoint(pos):
                    b.action()
                    return
        elif self.page == "join":
            if self.host_input.rect.collidepoint(pos):
                self.focus = "host"
            elif self.port_input.rect.collidepoint(pos):
                self.focus = "port"
            if self.back_button.rect.collidepoint(pos):
                self.back()
                return
            for b in self.join_buttons:
                if b.rect.collidepoint(pos):
                    b.action()
                    return
        else:
            if self.back_button.rect.collidepoint(pos):
                self.back()
                return
            for b in self.settings_buttons:
                if b.rect.collidepoint(pos):
                    b.action()
                    return

    def handle_key(self, e):
        if e.key == pygame.K_ESCAPE:
            if self.page == "menu":
                self.running = False
            else:
                self.back()
            return
        if self.page != "join":
            return
        if e.key == pygame.K_TAB:
            self.focus = "port" if self.focus == "host" else "host"
        elif e.key == pygame.K_RETURN:
            self.start_join()
        else:
            target = self.host_input if self.focus == "host" else self.port_input
            target.handle_key(e)

    def run(self):
        self.settings.audio.start_music()
        while self.running:
            self.clock.tick(60)
            for e in pygame.event.get():
                if e.type == pygame.QUIT:
                    self.running = False
                elif e.type == pygame.KEYDOWN:
                    self.handle_key(e)
                elif e.type == pygame.MOUSEBUTTONDOWN and e.button == 1:
                    self.handle_click(e.pos)
            self.draw()
        self.settings.audio.stop_music()
        self.stop_server()
        pygame.quit()

    def stop_server(self):
        if self.server_proc and self.server_proc.poll() is None:
            self.server_proc.terminate()
            try:
                self.server_proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.server_proc.kill()
        self.server_proc = None


def main():
    launcher = Launcher()
    if len(sys.argv) >= 3 and sys.argv[1] == "join":
        launcher.open_client(sys.argv[2])
    elif len(sys.argv) >= 2 and sys.argv[1] == "host":
        if len(sys.argv) >= 3:
            try:
                launcher.settings.port = int(sys.argv[2])
            except ValueError:
                pass
        launcher.start_host()
    launcher.run()


if __name__ == "__main__":
    main()