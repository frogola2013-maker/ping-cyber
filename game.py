"""
Локальна гра проти AI (без мережі).
Фізика повторює серверну (той самий common.py).
"""

import collections
import random

import pygame

from oscilloscope_style import OscilloscopeTheme, ball_speed
from ui import draw_ball_fx
from common import (
    ACCENT, ACCENT2, LINE, LINE2, LEFT_C, RIGHT_C, BALL_C, BALL_MAX_ANGLE, BALL_MAX_SPEED, BALL_R, BALL_SPEED,
    BALL_SPEEDUP, BG, COUNTDOWN_START, mix, DIM, FG, FIELD_BOTTOM, FIELD_TOP,
    HEIGHT, PADDLE_H, PADDLE_LEFT_FACE, PADDLE_RIGHT_FACE, PADDLE_SPEED,
    PADDLE_W, PADDLE_X, SERVE_DELAY, WIDTH, WIN_SCORE, WIN_JOKES, LOSE_JOKES, PAUSE_JOKES, clamp,
)

AI_PROFILES = [
    (0.10, 0.78),      # легко: повільний, з похибкою
    (0.16, 0.94),      # нормально
    (0.24, 1.12),      # складно: швидший за гравця
]


class Paddle:
    def __init__(self, x):
        self.x = x
        self.y = (FIELD_TOP + FIELD_BOTTOM) / 2 - PADDLE_H / 2
        self.vy = 0.0

    def apply(self, dt):
        self.y = clamp(self.y + self.vy * dt, FIELD_TOP, FIELD_BOTTOM - PADDLE_H)

    @property
    def rect(self):
        return pygame.Rect(self.x, int(self.y), PADDLE_W, PADDLE_H)


class LocalGame:
    def __init__(self, settings):
        self.settings = settings
        self.audio = settings.audio
        self.screen = pygame.display.get_surface()
        pygame.display.set_caption("Пінг-Понг — локальна гра")
        self.clock = pygame.time.Clock()
        self.font_big = pygame.font.SysFont("dejavusans", 96, bold=True)
        self.font_mid = pygame.font.SysFont("dejavusans", 36, bold=True)
        self.font_s = pygame.font.SysFont("dejavusans", 22)

        self.left = Paddle(PADDLE_X)
        self.right = Paddle(WIDTH - PADDLE_X - PADDLE_W)
        self.ball = {"x": WIDTH / 2, "y": (FIELD_TOP + FIELD_BOTTOM) / 2,
                     "vx": 0.0, "vy": 0.0, "speed": BALL_SPEED}
        self.prev_ball = dict(self.ball)
        self.running = True
        self.paused = False
        self.quip = ""
        self.theme = OscilloscopeTheme()
        self.trail = collections.deque(maxlen=9)
        self.restart()

    def restart(self):
        self.scores = [0, 0]
        self.countdown = float(COUNTDOWN_START)
        self.serving = SERVE_DELAY
        self.phase = "countdown"
        self.winner = None
        self.paused = False
        self.left.y = self.right.y = (FIELD_TOP + FIELD_BOTTOM) / 2 - PADDLE_H / 2
        self.serve()

    def serve(self, direction=None):
        if direction is None:
            direction = random.choice((-1, 1))
        angle = random.uniform(-0.35, 0.35)
        b = self.ball
        b["x"], b["y"] = WIDTH / 2, (FIELD_TOP + FIELD_BOTTOM) / 2
        b["speed"] = BALL_SPEED
        b["vx"] = BALL_SPEED * direction * (1 - abs(angle) * 0.55)
        b["vy"] = BALL_SPEED * angle
        self.prev_ball = dict(b)
        self.serving = SERVE_DELAY
        self.trail.clear()
        self.theme.reset_trail()

    def sfx(self, name):
        """Звук + спалах хвилі в неоновій темі."""
        self.audio.play(name)
        strength = {"wall_hit": 0.5, "platform_hit": 0.8, "score": 1.3}.get(name, 0.0)
        if strength:
            self.theme.pulse(self.ball["x"], strength)

    @property
    def neon(self):
        return self.settings.theme == "neon"

    def handle_events(self):
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                self.running = False
            elif e.type == pygame.KEYDOWN:
                if e.key == pygame.K_ESCAPE:
                    self.running = False
                elif e.key == pygame.K_p:
                    self.paused = not self.paused
                    self.quip = random.choice(PAUSE_JOKES)
                elif e.key == pygame.K_m:
                    self.settings.muted = not self.settings.muted
                    self.settings.apply_audio()
                elif e.key in (pygame.K_r, pygame.K_k):
                    self.restart()

    def update(self, dt):
        self.theme.update(dt)
        if self.paused:
            return

        if self.phase == "countdown":
            self.countdown -= dt
            if self.countdown <= 0:
                self.countdown = 0.0
                self.phase = "play"
            return
        if self.phase != "play":
            return

        self.update_paddles(dt)

        if self.serving > 0:
            self.serving -= dt
            return

        self.prev_ball = dict(self.ball)
        b = self.ball
        b["x"] += b["vx"] * dt
        b["y"] += b["vy"] * dt

        if b["y"] - BALL_R <= FIELD_TOP and b["vy"] < 0:
            b["y"] = FIELD_TOP + BALL_R
            b["vy"] = abs(b["vy"])
            self.sfx("wall_hit")
        elif b["y"] + BALL_R >= FIELD_BOTTOM and b["vy"] > 0:
            b["y"] = FIELD_BOTTOM - BALL_R
            b["vy"] = -abs(b["vy"])
            self.sfx("wall_hit")

        self.bounce(self.left, PADDLE_LEFT_FACE, 1)
        self.bounce(self.right, PADDLE_RIGHT_FACE, -1)

        if b["x"] < -BALL_R * 2:
            self.scores[1] += 1
            self.after_goal(0)
        elif b["x"] > WIDTH + BALL_R * 2:
            self.scores[0] += 1
            self.after_goal(1)

    def update_paddles(self, dt):
        keys = pygame.key.get_pressed()
        down = keys[pygame.K_s] or keys[pygame.K_DOWN]
        up = keys[pygame.K_w] or keys[pygame.K_UP]
        self.left.vy = (PADDLE_SPEED if down else 0) - (PADDLE_SPEED if up else 0)
        self.left.apply(dt)

        react, follow = AI_PROFILES[self.settings.difficulty]
        wobble = (FIELD_BOTTOM - FIELD_TOP) * 0.06 * (1.0 - react * 4)
        target = self.ball["y"] + random.uniform(-wobble, wobble)
        if self.ball["vx"] < 0:                    # м'яч летить від нього
            target = (FIELD_TOP + FIELD_BOTTOM) / 2
        center = self.right.y + PADDLE_H / 2
        self.right.vy = clamp((target - center) * 9.0,
                              -PADDLE_SPEED, PADDLE_SPEED) * follow
        self.right.apply(dt)

    def bounce(self, paddle, face, direction):
        b, prev = self.ball, self.prev_ball
        if direction > 0:
            if b["vx"] >= 0:
                return
            crossed = prev["x"] - BALL_R > face and b["x"] - BALL_R <= face
        else:
            if b["vx"] <= 0:
                return
            crossed = prev["x"] + BALL_R < face and b["x"] + BALL_R >= face
        if not crossed:
            return

        dx = b["x"] - prev["x"]
        plane = face + BALL_R if direction > 0 else face - BALL_R
        t = clamp((plane - prev["x"]) / dx, 0.0, 1.0) if dx else 1.0
        hit_y = prev["y"] + (b["y"] - prev["y"]) * t
        if not (paddle.y <= hit_y <= paddle.y + PADDLE_H):
            return

        b["x"] = plane
        b["y"] = hit_y
        offset = clamp((hit_y - (paddle.y + PADDLE_H / 2)) / (PADDLE_H / 2), -1.0, 1.0)
        if abs(offset) < 0.12:
            offset = 0.12 if offset >= 0 else -0.12
        angle = offset * BALL_MAX_ANGLE
        b["speed"] = min(BALL_MAX_SPEED, b["speed"] * BALL_SPEEDUP)
        b["vx"] = b["speed"] * (1 - abs(angle) * 0.55) * direction
        b["vy"] = b["speed"] * angle
        self.sfx("platform_hit")

    def after_goal(self, conceding):
        self.sfx("score")
        if max(self.scores) >= WIN_SCORE:
            self.phase = "over"
            self.winner = 0 if self.scores[0] >= WIN_SCORE else 1
            self.quip = random.choice(WIN_JOKES if self.winner == 0 else LOSE_JOKES)
            self.audio.play("win")
        else:
            self.serve(1 if conceding == 0 else -1)

    def draw(self):
        s = self.screen
        if self.neon:
            self.theme.draw_field(s)
            self.theme.draw_paddle(s, self.left.rect, self.theme.left_neon)
            self.theme.draw_paddle(s, self.right.rect, self.theme.right_neon)
            self.theme.draw_ball(s, (self.ball["x"], self.ball["y"]),
                                 ball_speed(self.ball))
        else:
            s.fill(BG)
            pygame.draw.rect(s, LINE, (0, FIELD_TOP, WIDTH, 2))
            for y in range(FIELD_TOP + 10, FIELD_BOTTOM, 30):
                pygame.draw.rect(s, LINE2, (WIDTH // 2 - 1, y, 2, 16))
            pygame.draw.rect(s, LEFT_C, self.left.rect, border_radius=4)
            pygame.draw.rect(s, RIGHT_C, self.right.rect, border_radius=4)
            draw_ball_fx(s, self.trail, (self.ball["x"], self.ball["y"]))

        left = self.font_mid.render(str(self.scores[0]), True, FG)
        right = self.font_mid.render(str(self.scores[1]), True, FG)
        s.blit(left, (WIDTH // 2 - 60 - left.get_width() // 2, 12))
        s.blit(right, (WIDTH // 2 + 60 - right.get_width() // 2, 12))

        hint = self.font_s.render("W/S/стрілки · P пауза · M звук · R рестарт · Esc меню",
                                  True, DIM)
        s.blit(hint, (WIDTH // 2 - hint.get_width() // 2, HEIGHT - 30))

        if self.phase == "countdown" and self.countdown > 0:
            t = self.font_big.render(str(int(self.countdown + 0.999)), True, FG)
            s.blit(t, (WIDTH // 2 - t.get_width() // 2, HEIGHT // 2 - 60))
        elif self.phase == "over":
            veil = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
            veil.fill((0, 0, 0, 190))
            s.blit(veil, (0, 0))
            text = "Ти переміг!" if self.winner == 0 else "AI переміг"
            t = self.font_big.render(text, True, FG)
            s.blit(t, (WIDTH // 2 - t.get_width() // 2, HEIGHT // 2 - 80))
            q = self.font_s.render(self.quip, True, FG)
            s.blit(q, (WIDTH // 2 - q.get_width() // 2, HEIGHT // 2 + 30))
            st = self.font_s.render("R — ще раз · Esc — меню", True, DIM)
            s.blit(st, (WIDTH // 2 - st.get_width() // 2, HEIGHT // 2 + 80))
        elif self.paused:
            veil = pygame.Surface((WIDTH, HEIGHT), pygame.SRCALPHA)
            veil.fill((0, 0, 0, 150))
            s.blit(veil, (0, 0))
            t = self.font_big.render("ПАУЗА", True, FG)
            s.blit(t, (WIDTH // 2 - t.get_width() // 2, HEIGHT // 2 - 60))
            q = self.font_s.render(self.quip, True, FG)
            s.blit(q, (WIDTH // 2 - q.get_width() // 2, HEIGHT // 2 + 40))

        pygame.display.flip()

    def run(self):
        self.audio.start_music()
        while self.running:
            dt = min(self.clock.tick(120) / 1000.0, 1 / 30)
            self.handle_events()
            self.update(dt)
            self.draw()
        self.audio.stop_music()
        return self.scores


def run_local(settings):
    if pygame.display.get_surface() is None:
        pygame.display.set_mode((WIDTH, HEIGHT))
    return LocalGame(settings).run()
