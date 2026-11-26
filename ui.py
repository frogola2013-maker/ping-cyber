"""Дрібні UI-віджети для лаунчера: кнопка й текстове поле."""

import pygame

from common import ACCENT, ACCENT2, BALL_C, BALL_R, BG, DIM, FG, PANEL, PANEL_HI, mix

NEON = False  # перемикається з лаунчера (set_neon)


def set_neon(flag: bool):
    global NEON
    NEON = flag


class Button:
    def __init__(self, rect, label, action):
        self.rect = pygame.Rect(rect)
        self.label = label
        self.action = action
        self.hover = False

    def draw(self, surf, font):
        if NEON:
            self._draw_neon(surf, font)
            return
        bg = ACCENT if self.hover else PANEL
        fg = (52, 36, 24) if self.hover else FG
        shadow = self.rect.move(0, 4)
        pygame.draw.rect(surf, (32, 24, 20), shadow, border_radius=16)
        pygame.draw.rect(surf, bg, self.rect, border_radius=16)
        pygame.draw.rect(surf, ACCENT if self.hover else PANEL_HI, self.rect, 2,
                         border_radius=16)
        t = font.render(self.label, True, fg)
        surf.blit(t, (self.rect.centerx - t.get_width() // 2,
                      self.rect.centery - t.get_height() // 2))

    def _draw_neon(self, surf, font):
        cyan = (0, 229, 255)
        bg = cyan if self.hover else (9, 18, 32)
        fg = (7, 11, 20) if self.hover else (224, 247, 255)
        if self.hover:
            pygame.draw.rect(surf, (0, 70, 90), self.rect.inflate(10, 10), border_radius=14)
        pygame.draw.rect(surf, bg, self.rect, border_radius=10)
        pygame.draw.rect(surf, cyan if self.hover else (0, 150, 180), self.rect, 2,
                         border_radius=10)
        t = font.render(self.label, True, fg)
        surf.blit(t, (self.rect.centerx - t.get_width() // 2,
                      self.rect.centery - t.get_height() // 2))


class TextInput:
    def __init__(self, rect, text, font, numbers_only=False, max_len=40):
        self.rect = pygame.Rect(rect)
        self.text = text
        self.font = font
        self.numbers_only = numbers_only
        self.max_len = max_len
        self.caret = 0.0

    def handle_key(self, e):
        if e.key == pygame.K_BACKSPACE:
            self.text = self.text[:-1]
        elif len(self.text) < self.max_len:
            ch = e.unicode
            if not ch or not ch.isprintable():
                return
            if self.numbers_only and not ch.isdigit():
                return
            self.text += ch

    def draw(self, surf, active=False):
        border = ACCENT if active else DIM
        if NEON:
            border = (0, 229, 255) if active else (0, 120, 150)
        pygame.draw.rect(surf, (9, 18, 32) if NEON else PANEL, self.rect, border_radius=12)
        pygame.draw.rect(surf, border, self.rect, 2, border_radius=12)
        shown = self.text
        if active:
            self.caret = (self.caret + 0.03) % 1.0
            if self.caret < 0.5:
                shown += "|"
        t = self.font.render(shown, True, FG)
        surf.blit(t, (self.rect.x + 12, self.rect.centery - t.get_height() // 2))


def draw_ball_fx(screen, trail, pos, bg=BG):
    """М'яч зі світінням і шлейфом — для вайбу."""
    trail.append((pos[0], pos[1]))
    n = len(trail)
    for i, (x, y) in enumerate(trail):
        k = (i + 1) / n
        pygame.draw.circle(screen, mix(bg, ACCENT2, 0.55 * k), (int(x), int(y)),
                           max(2, int(BALL_R * (0.35 + 0.55 * k))))
    pygame.draw.circle(screen, mix(bg, ACCENT, 0.35), (int(pos[0]), int(pos[1])),
                       BALL_R + 7)
    pygame.draw.circle(screen, BALL_C, (int(pos[0]), int(pos[1])), BALL_R)