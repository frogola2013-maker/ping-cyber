"""
Стиль поля «Кібер-осцилограф / Неон»: сітка, жива хвиля по центру,
неонові ракетки, м'яч зі світінням і шлейфом.

Тема лише МАЛЮЄ поле (фон, ракетки, м'яч); рахунок і написи лишаються
в game.py / launcher.py. Однаково працює і в локальній, і в мережевій грі.

    theme.update(dt)                      # раз на кадр
    theme.pulse(x, strength)              # спалах хвилі при ударі/голі
    theme.draw_field(surface)             # фон + сітка + хвиля
    theme.draw_paddle(surface, rect, theme.left_neon)
    theme.draw_ball(surface, (x, y), speed)
    theme.reset_trail()                   # при подачі / стрибку м'яча
"""

import math

import pygame

from common import BALL_MAX_SPEED, BALL_R, FIELD_BOTTOM, FIELD_TOP, WIDTH

TRAIL_LEN = 14
TRAIL_STEP = 0.014


class OscilloscopeTheme:
    def __init__(self):
        self.bg = (7, 11, 20)
        self.grid_minor = (16, 29, 46)
        self.grid_major = (26, 52, 78)
        self.center_wave = (0, 229, 255)
        self.border_line = (0, 180, 216)
        self.left_neon = (0, 245, 212)
        self.right_neon = (255, 42, 133)
        self.ball_core = (230, 255, 255)
        self.ball_glow = (0, 229, 255)
        self.text_main = (224, 247, 255)
        self.text_dim = (110, 155, 180)

        self.time = 0.0
        self.pulse_amount = 0.0
        self.pulse_x = WIDTH / 2
        self.trail = []                      # (x, y, speed_ratio)
        self._accum = 0.0
        self._grid = None                    # статична сітка — малюємо один раз
        self._sprites = {}                   # кеш світіння (без Surface щокадру)

    # ------------------------------------------------------------ стан
    def reset_trail(self):
        self.trail.clear()
        self._accum = 0.0

    def pulse(self, x=WIDTH / 2, strength=1.0):
        self.pulse_amount = min(1.5, self.pulse_amount + strength)
        self.pulse_x = x

    def update(self, dt):
        self.time += dt
        if self.pulse_amount > 0:
            self.pulse_amount = max(0.0, self.pulse_amount - dt * 2.8)

    # ------------------------------------------------------------ поле
    def _build_grid(self):
        surf = pygame.Surface((WIDTH, FIELD_BOTTOM + 1))
        surf.fill(self.bg)
        for idx, x in enumerate(range(0, WIDTH + 1, 40)):
            color = self.grid_major if idx % 4 == 0 else self.grid_minor
            pygame.draw.line(surf, color, (x, FIELD_TOP), (x, FIELD_BOTTOM), 1)
        for idy, y in enumerate(range(FIELD_TOP, FIELD_BOTTOM + 1, 40)):
            color = self.grid_major if idy % 4 == 0 else self.grid_minor
            pygame.draw.line(surf, color, (0, y), (WIDTH, y), 1)
        return surf

    def draw_field(self, surface):
        if self._grid is None:
            self._grid = self._build_grid()
        surface.fill(self.bg)
        surface.blit(self._grid, (0, 0))

        mid_y = (FIELD_TOP + FIELD_BOTTOM) / 2
        amp_base = 5.0 + self.pulse_amount * 18.0
        points = []
        for px in range(0, WIDTH + 10, 10):
            near = math.exp(-((px - self.pulse_x) ** 2) / (2 * 140.0 ** 2))
            amp = amp_base * (0.35 + 0.85 * near)
            wave = (math.sin(px * 0.035 - self.time * 7.5)
                    + 0.4 * math.cos(px * 0.08 + self.time * 4.0))
            py = max(FIELD_TOP + 4, min(FIELD_BOTTOM - 4, mid_y + wave * amp))
            points.append((px, py))
        pygame.draw.lines(surface, self.center_wave, False, points, 2)

        pygame.draw.line(surface, self.border_line, (0, FIELD_TOP), (WIDTH, FIELD_TOP), 2)
        pygame.draw.line(surface, self.border_line, (0, FIELD_BOTTOM - 1),
                         (WIDTH, FIELD_BOTTOM - 1), 2)

    # ------------------------------------------------------------ спрайти
    def _glow(self, kind, size, color, alpha):
        key = (kind, size, color, alpha)
        spr = self._sprites.get(key)
        if spr is None:
            if kind == "circle":
                spr = pygame.Surface((size * 2, size * 2), pygame.SRCALPHA)
                pygame.draw.circle(spr, (*color, alpha), (size, size), size)
            else:                                    # ("rect", (w, h))
                spr = pygame.Surface(size, pygame.SRCALPHA)
                pygame.draw.rect(spr, (*color, alpha), spr.get_rect(), border_radius=10)
            self._sprites[key] = spr
        return spr

    def draw_paddle(self, surface, rect, color, radius=6):
        rect = pygame.Rect(rect)
        pad = 6
        glow = self._glow("rect", (rect.w + pad * 2, rect.h + pad * 2), color, 45)
        surface.blit(glow, (rect.x - pad, rect.y - pad))
        pygame.draw.rect(surface, color, rect, border_radius=radius)
        inner = rect.inflate(-4, -4)
        if inner.w > 0 and inner.h > 0:
            pygame.draw.rect(surface, (235, 255, 255), inner, width=1,
                             border_radius=max(2, radius - 2))

    def draw_ball(self, surface, pos, speed=0.0):
        x, y = pos
        ratio = min(1.0, max(0.0, speed / max(1.0, BALL_MAX_SPEED)))

        # шлейф (додаємо точку раз на ~14 мс реального часу)
        if self.time - self._accum >= TRAIL_STEP:
            self._accum = self.time
            self.trail.append((x, y, ratio))
            if len(self.trail) > TRAIL_LEN:
                self.trail.pop(0)
        n = len(self.trail)
        for i, (tx, ty, r_) in enumerate(self.trail):
            frac = (i + 1) / n
            alpha = int(18 + frac * (75 + 55 * r_)) // 8 * 8      # кваниз для кешу
            r = max(2, int(BALL_R * (0.45 + 0.5 * frac)))
            spr = self._glow("circle", r, self.ball_glow, alpha)
            surface.blit(spr, (int(tx - r), int(ty - r)))

        glow_r = int(BALL_R * (2.1 + ratio * 0.9))
        spr = self._glow("circle", glow_r, self.ball_glow, int(45 + ratio * 45) // 5 * 5)
        surface.blit(spr, (int(x - glow_r), int(y - glow_r)))
        pygame.draw.circle(surface, self.ball_core, (int(x), int(y)), BALL_R)


def ball_speed(ball: dict) -> float:
    """Швидкість м'яча: з поля speed (локально) або з vx/vy (мережа)."""
    if "speed" in ball:
        return ball["speed"]
    return math.hypot(ball.get("vx", 0.0), ball.get("vy", 0.0))
