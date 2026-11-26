"""
Сервер пінг-понгу: авторитетна фізика на двох гравців.
Потребує лише стандартної бібліотеки + common.py (pygame НЕ потрібен).

Запуск:
    python3 server.py           # порт 8080
    python3 server.py 9000      # інший порт
"""

import math
import random
import socket
import sys
import threading
import time

from common import (
    BALL_MAX_ANGLE, BALL_MAX_SPEED, BALL_R, BALL_SPEED, BALL_SPEEDUP,
    COUNTDOWN_START, DEFAULT_HOST, DEFAULT_PORT, FIELD_BOTTOM, FIELD_TOP,
    PADDLE_H, PADDLE_LEFT_FACE, PADDLE_RIGHT_FACE, PADDLE_SPEED,
    SERVE_DELAY, TICK_HZ, WIDTH, WIN_SCORE, LineReader, clamp,
    encode_state, local_ip,
)

REMATCH_TIMEOUT = 15.0          # скільки чекаємо на «рестарт» після кінця партії
END_SCREEN_HOLD = 3.0           # результат висить щонайменше стільки


class Player:
    def __init__(self, pid, conn, addr):
        self.pid = pid
        self.conn = conn
        self.addr = addr
        self.reader = LineReader()
        self.up = False
        self.down = False
        self.rematch = False
        self.alive = True
        self.y = (FIELD_TOP + FIELD_BOTTOM) / 2 - PADDLE_H / 2
        self.vy = 0.0
        self.sock_lock = threading.Lock()

    def send(self, payload: bytes) -> bool:
        with self.sock_lock:
            try:
                self.conn.sendall(payload)
                return True
            except OSError:
                self.alive = False
                return False

    def close(self):
        self.alive = False
        try:
            self.conn.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
        try:
            self.conn.close()
        except OSError:
            pass


class GameServer:
    def __init__(self, host: str = "0.0.0.0", port: int = DEFAULT_PORT):
        self.server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self.server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.server.bind((host, port))
        self.server.listen(4)
        self.server.settimeout(0.5)

        self.players = {}                 # pid -> Player
        self.lock = threading.RLock()
        self.phase = "wait"               # wait | countdown | play | over
        self.reset_state()

        print("🎮 Сервер запущено")
        print(f"   для сусідів у мережі: {local_ip()}:{port}")
        print(f"   локально:             {DEFAULT_HOST}:{port}")
        print("   Ctrl+C — вихід\n")

    # ---------------------------------------------------------- стан
    def reset_state(self):
        self.ball = {"x": WIDTH / 2, "y": (FIELD_TOP + FIELD_BOTTOM) / 2,
                     "vx": 0.0, "vy": 0.0, "speed": BALL_SPEED}
        self.prev_ball = dict(self.ball)
        self.scores = [0, 0]
        self.countdown = float(COUNTDOWN_START)
        self.serving = SERVE_DELAY
        self.winner = None
        self.events = []

    def alive_pids(self):
        return [pid for pid, p in self.players.items() if p.alive]

    def reset_paddles(self):
        mid = (FIELD_TOP + FIELD_BOTTOM) / 2 - PADDLE_H / 2
        for p in self.players.values():
            p.y = mid
            p.vy = 0.0
            p.up = p.down = p.rematch = False

    def serve(self, direction=None):
        b = self.ball
        if direction is None:
            direction = random.choice((-1, 1))
        angle = random.uniform(-0.35, 0.35)
        b["x"] = WIDTH / 2
        b["y"] = (FIELD_TOP + FIELD_BOTTOM) / 2
        b["speed"] = BALL_SPEED
        b["vx"] = BALL_SPEED * direction * (1 - abs(angle) * 0.55)
        b["vy"] = BALL_SPEED * angle
        self.prev_ball = dict(b)
        self.serving = SERVE_DELAY

    # ---------------------------------------------------------- прийом
    def wait_for_players(self) -> bool:
        """Блокується, доки не буде двох живих гравців. False — сервер зупинено."""
        with self.lock:
            for p in list(self.players.values()):
                if not p.alive:
                    self.players.pop(p.pid, None)
            self.reset_state()

        while True:
            with self.lock:
                for p in list(self.players.values()):
                    if not p.alive:             # хто вийшов у очікуванні — звільняє місце
                        self.players.pop(p.pid, None)
                        p.close()
                if len(self.alive_pids()) >= 2:
                    self.reset_paddles()
                    return True
                free = [pid for pid in (0, 1) if pid not in self.players]

            try:
                conn, addr = self.server.accept()
            except socket.timeout:
                continue
            except OSError:
                return False

            with self.lock:
                if not free:                     # вже двоє — зайвий іде геть
                    try:
                        conn.close()
                    except OSError:
                        pass
                    continue
                pid = free[0]
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                player = Player(pid, conn, addr)
                self.players[pid] = player
                player.send(f"HELLO {pid}\n".encode())
                threading.Thread(target=self.read_client, args=(player,),
                                 daemon=True).start()
            print(f"👤 Гравець {pid} приєднався з {addr[0]}:{addr[1]}")

    def read_client(self, player: Player):
        """
        Команди — по одному рядку:
            IN <up> <down>   — повний стан клавіш (основний протокол)
            UP / DOWN        — сумісність зі старим клієнтом
            REMATCH          — прохання про реванш
            BYE              — вихід у меню
        """
        try:
            while player.alive:
                try:
                    chunk = player.conn.recv(1024)
                except OSError:
                    break
                if not chunk:                   # нормальне закриття сокета
                    break
                for line in player.reader.feed(chunk):
                    self.handle_command(player, line)
        finally:
            player.alive = False
            player.up = player.down = False
            with self.lock:
                still_playing = self.phase in ("countdown", "play")
                if still_playing and len(self.alive_pids()) < 2:
                    self.phase = "over"
                    self.winner = 1 - player.pid
                    self.events.append("win")
                    self.ball["vx"] = self.ball["vy"] = 0.0
                    print(f"⚠️  Гравець {player.pid} відключився — "
                          f"переміг гравець {self.winner}")
                else:
                    print(f"👋 Гравець {player.pid} відключився")

    def handle_command(self, player: Player, line: str):
        with self.lock:
            if line.startswith("IN "):
                parts = line.split()
                if len(parts) >= 3:
                    try:
                        player.up = bool(int(parts[1]))
                        player.down = bool(int(parts[2]))
                    except ValueError:
                        pass
            elif line == "UP":
                player.up, player.down = True, False
            elif line == "DOWN":
                player.up, player.down = False, True
            elif line == "REMATCH":
                player.rematch = True
            elif line == "BYE":
                player.alive = False

    # ---------------------------------------------------------- фізика
    def step(self, dt: float):
        with self.lock:
            if self.phase == "countdown":
                self.countdown -= dt
                if self.countdown <= 0:
                    self.countdown = 0.0
                    self.phase = "play"
                    self.serve()
                return
            if self.phase != "play":
                return

            self.move_paddles(dt)

            if self.serving > 0:
                self.serving -= dt
                return

            self.prev_ball = dict(self.ball)
            b = self.ball
            b["x"] += b["vx"] * dt
            b["y"] += b["vy"] * dt

            self.hit_walls()
            self.hit_paddles()
            self.check_goal()

    def move_paddles(self, dt: float):
        top = FIELD_TOP
        bottom = FIELD_BOTTOM - PADDLE_H
        for p in self.players.values():
            p.vy = (PADDLE_SPEED if p.down else 0.0) - (PADDLE_SPEED if p.up else 0.0)
            p.y = clamp(p.y + p.vy * dt, top, bottom)

    def hit_walls(self):
        b = self.ball
        if b["y"] - BALL_R <= FIELD_TOP and b["vy"] < 0:
            b["y"] = FIELD_TOP + BALL_R
            b["vy"] = abs(b["vy"])
            self.events.append("wall_hit")
        elif b["y"] + BALL_R >= FIELD_BOTTOM and b["vy"] > 0:
            b["y"] = FIELD_BOTTOM - BALL_R
            b["vy"] = -abs(b["vy"])
            self.events.append("wall_hit")

    def hit_paddles(self):
        """
        Перевіряємо ПЕРЕТИН площини ракетки за тік, а не «мʼяч десь за нею».
        Інакше на швидкості 900 px/с (15 px за кадр) мʼяч пролітає наскрізь,
        а якщо вже за ракеткою — тремтить на місці.
        """
        b, prev = self.ball, self.prev_ball
        for pid, face, direction in ((0, PADDLE_LEFT_FACE, 1),
                                     (1, PADDLE_RIGHT_FACE, -1)):
            p = self.players.get(pid)
            if p is None or not p.alive:
                continue

            if direction > 0:
                if b["vx"] >= 0:
                    continue
                was_front = prev["x"] - BALL_R > face
                now_behind = b["x"] - BALL_R <= face
            else:
                if b["vx"] <= 0:
                    continue
                was_front = prev["x"] + BALL_R < face
                now_behind = b["x"] + BALL_R >= face

            if not (was_front and now_behind):
                continue

            plane = face + BALL_R if direction > 0 else face - BALL_R
            dx = b["x"] - prev["x"]
            t = clamp((plane - prev["x"]) / dx, 0.0, 1.0) if dx else 1.0
            hit_y = prev["y"] + (b["y"] - prev["y"]) * t

            if not (p.y <= hit_y <= p.y + PADDLE_H):
                continue

            b["x"] = plane
            b["y"] = hit_y

            offset = clamp((hit_y - (p.y + PADDLE_H / 2)) / (PADDLE_H / 2), -1.0, 1.0)
            if abs(offset) < 0.12:              # не даємо мʼячу летіти рівно
                offset = 0.12 if offset >= 0 else -0.12
            angle = offset * BALL_MAX_ANGLE

            b["speed"] = min(BALL_MAX_SPEED, b["speed"] * BALL_SPEEDUP)
            b["vx"] = b["speed"] * (1 - abs(angle) * 0.55) * direction
            b["vy"] = b["speed"] * angle
            self.events.append("platform_hit")

    def check_goal(self):
        b = self.ball
        if b["x"] < -BALL_R * 2:
            self.scores[1] += 1
            self.events.append("score")
            self.after_goal(0)
        elif b["x"] > WIDTH + BALL_R * 2:
            self.scores[0] += 1
            self.events.append("score")
            self.after_goal(1)

    def after_goal(self, conceding_pid):
        if max(self.scores) >= WIN_SCORE:
            self.phase = "over"
            self.winner = 0 if self.scores[0] >= WIN_SCORE else 1
            self.ball["vx"] = self.ball["vy"] = 0.0
            self.events.append("win")
            print(f"🏆 Переміг гравець {self.winner} "
                  f"({self.scores[0]}:{self.scores[1]})")
        else:
            self.serve(1 if conceding_pid == 0 else -1)

    # ---------------------------------------------------------- розсилка
    def snapshot(self):
        # Швидкість м'яча шлемо, щоб клієнт міг плавно екстраполювати.
        # Під час подачі/відліку м'яч стоїть — тому там 0.
        moving = self.phase == "play" and self.serving <= 0
        return {
            "paddles": {str(pid): round(p.y, 1) for pid, p in self.players.items()},
            "ball": {"x": round(self.ball["x"], 1), "y": round(self.ball["y"], 1),
                     "vx": round(self.ball["vx"], 1) if moving else 0.0,
                     "vy": round(self.ball["vy"], 1) if moving else 0.0},
            "scores": list(self.scores),
            "countdown": (int(math.ceil(self.countdown))
                          if self.phase == "countdown" else 0),
            "winner": self.winner if self.phase == "over" else None,
            "sound_event": self.events[-1] if self.events else None,
            "events": list(self.events),
            "phase": self.phase,
        }

    def broadcast(self):
        with self.lock:
            payload = encode_state(self.snapshot())
            self.events.clear()
            targets = [p for p in self.players.values() if p.alive]
        for p in targets:
            p.send(payload)

    # ---------------------------------------------------------- цикли
    def game_loop(self):
        period = 1.0 / TICK_HZ
        next_tick = time.perf_counter() + period
        with self.lock:
            self.phase = "countdown"
            self.countdown = float(COUNTDOWN_START)

        while True:
            with self.lock:
                if self.phase == "over":
                    break
                if len(self.alive_pids()) < 2:
                    self.phase = "over"
                    self.winner = 0 if self.alive_pids() == [0] else 1
                    self.events.append("win")
                    break

            now = time.perf_counter()
            if now < next_tick:
                time.sleep(next_tick - now)
                continue
            dt = min(now - next_tick + period, 0.05)   # захист від ривків
            next_tick += period
            if next_tick < now - period:               # відстали — ресинк
                next_tick = now + period

            self.step(dt)
            self.broadcast()

        self.broadcast()

    def wait_for_rematch(self) -> bool:
        """True — обидва гравці натиснули рестарт."""
        deadline = time.time() + REMATCH_TIMEOUT
        hold_until = time.time() + END_SCREEN_HOLD
        while time.time() < deadline:
            time.sleep(0.2)
            self.broadcast()                    # щоб клієнт бачив екран результату
            with self.lock:
                if len(self.alive_pids()) < 2:
                    return False
                if time.time() < hold_until:
                    continue
                if all(p.rematch for p in self.players.values() if p.alive):
                    return True
        return False

    def play_match(self):
        """Партії йдуть циклом (а не рекурсією) — реваншів може бути скільки завгодно."""
        while True:
            self.reset_state()
            self.reset_paddles()
            self.game_loop()
            print(f"   рахунок {self.scores[0]}:{self.scores[1]}")
            self.broadcast()

            if not self.wait_for_rematch():
                break
            print("🔁 Реванш!\n")
        print("⏹  Партію завершено, чекаємо нових гравців...\n")
        self.close_players()

    def close_players(self):
        with self.lock:
            players = list(self.players.values())
            self.players.clear()
            self.phase = "wait"
        for p in players:
            p.send(encode_state({"bye": True}))
            p.close()

    def run(self):
        try:
            while True:
                if not self.wait_for_players():
                    break
                print("✅ Обидва гравці на місці — почали!\n")
                self.play_match()
        except KeyboardInterrupt:
            print("\n⏹  Сервер зупинено")
        finally:
            self.close_players()
            try:
                self.server.close()
            except OSError:
                pass


def main():
    port = DEFAULT_PORT
    if len(sys.argv) > 1:
        try:
            port = int(sys.argv[1])
        except ValueError:
            print(f"Порт має бути числом, отримав {sys.argv[1]!r}")
            return
    GameServer(port=port).run()


if __name__ == "__main__":
    main()
