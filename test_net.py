"""
Інтеграційний тест: справжній сервер + справжні клієнти на сокетах.

Запуск (з папки проєкту): python3 test_net.py
"""

import json
import os
import select
import socket
import subprocess
import sys
import time

from common import FIELD_BOTTOM, FIELD_TOP, BALL_R, LineReader, encode_cmd, predict_ball

HERE = os.path.dirname(os.path.abspath(__file__))
HOST = "127.0.0.1"
PORT = 8099


class TestClient:
    def __init__(self):
        self.sock = socket.create_connection((HOST, PORT), timeout=5)
        self.sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        self.reader = LineReader()
        self.pid = None
        self.state = {}
        self.events_seen = []
        self.states_seen = 0

    def pump(self, timeout=0.05):
        """Читає пакети до дедлайну (select, бо сервер шле кожні 16 мс)."""
        deadline = time.time() + timeout
        while True:
            left = deadline - time.time()
            if left <= 0:
                return True
            ready, _, _ = select.select([self.sock], [], [], left)
            if not ready:
                return True
            chunk = self.sock.recv(65536)
            if not chunk:
                return False
            for line in self.reader.feed(chunk):
                if line.startswith("HELLO"):
                    self.pid = int(line.split()[1])
                else:
                    try:
                        self.state = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    self.states_seen += 1
                    self.events_seen.extend(self.state.get("events") or [])

    def send(self, text):
        self.sock.sendall(encode_cmd(text))

    def close(self):
        try:
            self.sock.close()
        except OSError:
            pass


def fail(msg):
    print(f"  ❌ {msg}")
    return 1


def ok(msg):
    print(f"  ✅ {msg}")
    return 0


def track_ball(client, dead_zone=12):
    """Ставить IN так, щоб ракетка йшла за м'ячем."""
    st = client.state
    if not st or "ball" not in st:
        return
    me = str(client.pid)
    py = st["paddles"].get(me)
    if py is None:
        return
    by = st["ball"]["y"]
    center = py + 50
    up = 1 if by < center - dead_zone else 0
    down = 1 if by > center + dead_zone else 0
    client.send(f"IN {up} {down}")


def main():
    server = subprocess.Popen(
        [sys.executable, "-u", "server.py", str(PORT)],
        cwd=HERE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )
    time.sleep(1.0)
    errors = 0
    a = b = None
    try:
        print("\n1) Підключення двох клієнтів")
        a = TestClient(); a.pump(1.0)
        b = TestClient(); b.pump(1.0)
        e = 0
        e += 0 if a.pid == 0 else fail(f"pid першого = {a.pid}, чекали 0")
        e += 0 if b.pid == 1 else fail(f"pid другого = {b.pid}, чекали 1")
        if not e:
            ok(f"HELLO: pid {a.pid} і {b.pid}")
        errors += e

        print("\n2) Відлік і старт гри")
        ball_in_countdown = None
        deadline = time.time() + 8
        while time.time() < deadline and a.state.get("phase") != "play":
            a.pump(0.05); b.pump(0.01)
            if a.state.get("phase") == "countdown":
                ball_in_countdown = a.state.get("ball")
        if a.state.get("phase") == "play":
            ok(f"відлік завершився, phase={a.state['phase']}")
        else:
            errors += fail("гра не почалась")

        print("\n3) Швидкість м'яча в пакеті (для плавного руху)")
        e = 0
        b0 = ball_in_countdown or {}
        e += 0 if ("vx" in b0 and "vy" in b0) else fail("в пакеті немає vx/vy")
        e += 0 if (b0.get("vx") == 0.0 and b0.get("vy") == 0.0) else fail(
            f"під час відліку швидкість має бути 0, а це {b0}")
        # під час подачі (serving) м'яч теж стоїть; після неї — рухається
        seen_still, seen_moving = False, False
        t_end = time.time() + 3
        while time.time() < t_end:
            a.pump(0.03); b.pump(0.005)
            bl = a.state["ball"]
            if bl["vx"] == 0.0 and bl["vy"] == 0.0:
                seen_still = True
            elif abs(bl["vx"]) > 100:
                seen_moving = True
        e += 0 if seen_moving else fail("м'яч не набрав швидкість у пакеті")
        if not e:
            ok("vx/vy є; 0 під час відліку, ненульові під час гри")
        errors += e

        print("\n4) Ракетка слухається вводу")
        start_y = a.state["paddles"]["0"]
        a.send("IN 1 0")
        for _ in range(20):
            a.pump(0.05); b.pump(0.01)
        up_y = a.state["paddles"]["0"]
        a.send("IN 0 0")
        for _ in range(10):
            a.pump(0.05); b.pump(0.01)
        stop_y = a.state["paddles"]["0"]
        e = 0
        e += 0 if up_y < start_y else fail(f"вгору не поїхала: {start_y}→{up_y}")
        e += 0 if abs(stop_y - up_y) < 3 else fail(f"не зупинилась: {up_y}→{stop_y}")
        if not e:
            ok(f"вгору {start_y:.0f}→{up_y:.0f}, зупинка {stop_y:.0f}")
        errors += e

        print("\n5) Межа поля: тримаємо вгору 3 секунди")
        a.send("IN 1 0")
        t_end = time.time() + 3
        while time.time() < t_end:
            a.pump(0.03); b.pump(0.005)
        a.send("IN 0 0")
        top_y = a.state["paddles"]["0"]
        if top_y >= 59.5:
            ok(f"вперлась у верх і стоїть: y={top_y:.1f}")
        else:
            errors += fail(f"вилетіла за верх: {top_y}")

        print("\n6) Ввід, склеєний в один TCP-пакет")
        a.send("IN 0 1"); a.send("IN 1 0"); a.send("IN 0 0")
        for _ in range(10):
            a.pump(0.03); b.pump(0.005)
        if a.state["paddles"]["0"] == top_y:
            ok("три команди підряд розібрались коректно")
        else:
            errors += fail("ввід зламався")

        print("\n7) Відбиття від ракеток (обидва гравці слідкують за м'ячем)")
        a.events_seen.clear()
        t_end = time.time() + 25
        while time.time() < t_end:
            a.pump(0.016); b.pump(0.004)
            track_ball(a); track_ball(b)
            if a.events_seen.count("platform_hit") >= 6:
                break
        hits = a.events_seen.count("platform_hit")
        walls = a.events_seen.count("wall_hit")
        if hits >= 4:
            ok(f"відбиттів від ракеток: {hits}, від стін: {walls}")
        else:
            errors += fail(f"лише {hits} відбиттів від ракеток за 25 с")

        print("\n8) М'яч завжди в межах поля по Y")
        bad = 0
        for _ in range(200):
            a.pump(0.016); b.pump(0.004)
            track_ball(a); track_ball(b)
            y = a.state["ball"]["y"]
            if not (FIELD_TOP <= y <= FIELD_BOTTOM):
                bad += 1
        if bad == 0:
            ok("200 пакетів, жодного виходу за верх/низ")
        else:
            errors += fail(f"{bad} пакетів із м'ячем за межами поля")

        print("\n9) Гол зараховується (ракетки стоять)")
        a.send("IN 0 0"); b.send("IN 0 0")
        before = list(a.state["scores"])
        deadline = time.time() + 40
        while time.time() < deadline:
            a.pump(0.03); b.pump(0.005)
            if a.state["scores"] != before:
                break
        if a.state["scores"] != before:
            ok(f"рахунок {before} → {a.state['scores']}")
        else:
            errors += fail("за 40 с жодного гола")

        print("\n10) Відключення гравця не вішає сервер")
        b.close()
        deadline = time.time() + 6
        while time.time() < deadline:
            a.pump(0.05)
            if a.state.get("winner") is not None:
                break
        if a.state.get("winner") == 0:
            ok("гравець 0 отримав перемогу, сервер живий")
        else:
            errors += fail(f"winner={a.state.get('winner')}, чекали 0")

        print("\n11) Сервер повернувся в режим очікування")
        time.sleep(1.5)
        c = TestClient(); c.pump(1.0)
        if c.pid == 0:
            ok("новий клієнт прийнятий як гравець 0")
        else:
            errors += fail(f"новий клієнт отримав pid={c.pid}")
        c.close()
        time.sleep(0.4)

        print("\n11b) Той, хто вийшов у очікуванні, не блокує слот")
        d = TestClient(); d.pump(0.5)
        f = TestClient(); f.pump(1.0); d.pump(0.5)
        if d.pid == 0 and f.pid == 1 and f.state.get("phase") in ("countdown", "play"):
            ok("двоє нових гравців — гра стартувала")
        else:
            errors += fail(f"pid={d.pid},{f.pid}, phase={f.state.get('phase')}")
        d.close(); f.close()

    finally:
        for cl in (a, b):
            if cl:
                cl.close()
        server.terminate()
        try:
            out = server.communicate(timeout=3)[0]
        except subprocess.TimeoutExpired:
            server.kill()
            out = server.communicate()[0]

    print("\n12) predict_ball (екстраполяція на клієнті)")
    e = 0
    x, y = predict_ball({"x": 100, "y": 300, "vx": 400, "vy": -100}, 0.05)
    e += 0 if (abs(x - 120) < 1e-6 and abs(y - 295) < 1e-6) else fail(f"0.05 с: {x},{y}")
    x, y = predict_ball({"x": 100, "y": 300, "vx": 400, "vy": 0}, 5.0)
    e += 0 if abs(x - 140) < 1e-6 else fail(f"ліміт 0.1 с не спрацював: x={x}")
    _, y = predict_ball({"x": 100, "y": FIELD_TOP + BALL_R + 1, "vx": 0, "vy": -900}, 0.1)
    e += 0 if y == FIELD_TOP + BALL_R else fail(f"вийшов за верх: y={y}")
    x, y = predict_ball({"x": 400, "y": 330, "vx": 0.0, "vy": 0.0}, 0.1)
    e += 0 if (x, y) == (400, 330) else fail("під час подачі м'яч не повинен дрейфувати")
    if not e:
        ok("зсув, ліміт 0.1 с, клемп по Y, нерухомий м'яч")
    errors += e

    print("\n--- лог сервера ---")
    print(out.strip()[-1200:])
    print("\n" + ("🎉 ВСІ ТЕСТИ ПРОЙШЛИ" if errors == 0 else f"⚠️  ПРОВАЛІВ: {errors}"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
