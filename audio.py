"""
Звук: фонова музика + ефекти. Усе синтезується numpy — жодних mp3/wav.

Якщо аудіо-пристрою немає (сервер, CI, SDL_AUDIODRIVER=dummy) — модуль
тихо вимикається, гра працює далі.
"""

import os
import time

import numpy as np
import pygame

SAMPLE_RATE = 44100
SOUNDS_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "sounds")
SOUND_EXTS = (".wav", ".ogg", ".mp3")


def _envelope(n: int, attack: float, release: float) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    a = min(max(1, int(attack * SAMPLE_RATE)), n)
    r = min(max(1, int(release * SAMPLE_RATE)), n)
    env[:a] = np.linspace(0.0, 1.0, a, dtype=np.float32)
    env[-r:] *= np.linspace(1.0, 0.0, r, dtype=np.float32)
    return env


def _to_sound(samples: np.ndarray, volume: float = 1.0) -> pygame.mixer.Sound:
    data = np.clip(samples * volume, -1.0, 1.0)
    pcm = (data * 32767).astype(np.int16)
    stereo = np.column_stack((pcm, pcm))
    return pygame.sndarray.make_sound(np.ascontiguousarray(stereo))


def _tone(freq_from, freq_to, dur, wave="sine", vol=0.5, attack=0.005, release=0.05):
    n = int(dur * SAMPLE_RATE)
    if n <= 0:
        return np.zeros(1, dtype=np.float32)
    freq = (np.linspace(freq_from, freq_to, n, dtype=np.float32)
            if freq_to != freq_from else np.full(n, float(freq_from), dtype=np.float32))
    phase = 2 * np.pi * np.cumsum(freq) / SAMPLE_RATE
    if wave == "sine":
        s = np.sin(phase)
    elif wave == "square":
        s = np.sign(np.sin(phase)) * 0.6
    elif wave == "tri":
        s = 2 * np.abs(2 * ((phase / (2 * np.pi)) % 1) - 1) - 1
    else:
        s = 2 * ((phase / (2 * np.pi)) % 1) - 1
    return (s * _envelope(n, attack, release) * vol).astype(np.float32)


def _mix(*parts):
    out = np.zeros(max(len(p) for p in parts), dtype=np.float32)
    for p in parts:
        out[: len(p)] += p
    return np.clip(out, -1.0, 1.0)


def _silence(dur):
    return np.zeros(max(1, int(dur * SAMPLE_RATE)), dtype=np.float32)


def build_music(bpm: float = 96.0, bars: int = 8) -> np.ndarray:
    """Синт-луп ~20 с: бас + пэд + арпеджіо, Am–F–C–G. Ноти гаснуть в нуль."""
    beat = 60.0 / bpm
    total = beat * 4 * bars
    track = np.zeros(int(total * SAMPLE_RATE) + 1, dtype=np.float32)

    def add(signal, at_sec):
        i = int(at_sec * SAMPLE_RATE)
        end = min(i + len(signal), len(track))
        if end > i:
            track[i:end] += signal[: end - i]

    prog = [
        (110.00, [220.00, 261.63, 329.63]),   # Am
        (87.31, [174.61, 220.00, 261.63]),    # F
        (130.81, [261.63, 329.63, 392.00]),   # C
        (98.00, [196.00, 246.94, 293.66]),    # G
    ]
    for b in range(bars):
        root, chord = prog[(b // 2) % len(prog)]
        bar_start = b * 4 * beat

        add(_tone(root, root, beat * 1.6, "tri", vol=0.30, attack=0.02, release=0.35),
            bar_start)
        add(_tone(root * 1.5, root * 1.5, beat * 1.4, "tri", vol=0.18,
                  attack=0.02, release=0.30), bar_start + 2 * beat)

        pad = _silence(4 * beat)
        for f in chord:
            pad = _mix(pad, _tone(f, f, 4 * beat, "sine", vol=0.075,
                                  attack=0.25, release=0.8))
        add(pad, bar_start)

        step = beat / 4
        for i in range(8):
            f = chord[i % len(chord)] * (2 if i % 3 == 1 else 1)
            add(_tone(f, f, step * 1.4, "sine", vol=0.10,
                      attack=0.004, release=step * 0.9), bar_start + i * step * 2)

        for i in (1, 3):
            add(_tone(6000, 3000, 0.035, "sine", vol=0.045,
                      attack=0.001, release=0.03), bar_start + i * beat)

    return track[: int(total * SAMPLE_RATE)] * 0.9


class Audio:
    def __init__(self):
        self.enabled = False
        self.sounds = {}
        self.music_channel = None
        self.music_sound = None
        self.volume = 1.0
        self._fade_end = 0.0
        try:
            if pygame.mixer.get_init() is None:
                pygame.mixer.init(SAMPLE_RATE, -16, 2, 512)
            pygame.mixer.set_num_channels(16)
            self.enabled = True
        except pygame.error as e:
            print(f"[audio] звук недоступний: {e}")
            return
        try:
            self._build()
        except Exception as e:                      # noqa: BLE001
            print(f"[audio] не вдалось згенерувати звуки: {e}")
            self.enabled = False

    def _build(self):
        self.sounds["platform_hit"] = _to_sound(
            _mix(_tone(880, 520, 0.07, "square", vol=0.55),
                 _tone(1760, 1040, 0.05, "sine", vol=0.20)), 0.7)
        self.sounds["wall_hit"] = _to_sound(
            _tone(420, 300, 0.055, "square", vol=0.45), 0.55)
        self.sounds["score"] = _to_sound(
            np.concatenate([_tone(520, 520, 0.10, "tri", vol=0.45),
                            _silence(0.02),
                            _tone(349, 349, 0.20, "tri", vol=0.45)]), 0.7)
        self.sounds["click"] = _to_sound(_tone(1250, 1100, 0.035, "square", vol=0.35), 0.5)
        self.sounds["win"] = _to_sound(np.concatenate([
            _tone(523, 523, 0.12, "tri", vol=0.40), _silence(0.02),
            _tone(659, 659, 0.12, "tri", vol=0.40), _silence(0.02),
            _tone(784, 784, 0.14, "tri", vol=0.40), _silence(0.02),
            _tone(1046, 1046, 0.45, "tri", vol=0.45),
        ]), 0.75)
        self.music_sound = _to_sound(build_music(), 0.5)
        self._load_overrides()

    def _load_overrides(self):
        """Якщо в папці sounds/ лежить <назва>.wav/.ogg/.mp3 — вона замінює синтез.
        Назви: platform_hit, wall_hit, score, click, win, music."""
        for name in (*self.sounds.keys(), "music"):
            for ext in SOUND_EXTS:
                path = os.path.join(SOUNDS_DIR, name + ext)
                if not os.path.isfile(path):
                    continue
                try:
                    snd = pygame.mixer.Sound(path)
                except pygame.error as e:
                    print(f"[audio] не вдалось завантажити {path}: {e}")
                    continue
                if name == "music":
                    self.music_sound = snd
                else:
                    self.sounds[name] = snd
                break

    def play(self, name):
        if not self.enabled:
            return
        s = self.sounds.get(name)
        if s:
            s.set_volume(self.volume)
            s.play()

    def set_volume(self, v: float):
        self.volume = max(0.0, min(1.0, v))
        if not self.enabled:
            return
        for s in self.sounds.values():
            s.set_volume(self.volume)
        if self.music_sound is not None:
            self.music_sound.set_volume(self.volume * 0.55)

    def start_music(self, loops: int = -1, fade_ms: int = 1200):
        if not self.enabled or self.music_sound is None:
            return
        if self.music_channel is None:
            self.music_channel = pygame.mixer.Channel(0)
        if self.music_channel.get_busy():
            if time.monotonic() >= self._fade_end:
                return                      # вже грає нормально
            self.music_channel.stop()       # зараз згасає — перезапускаємо
        self.music_sound.set_volume(self.volume * 0.55)
        self.music_channel.play(self.music_sound, loops=loops, fade_ms=fade_ms)

    def stop_music(self, fade_ms: int = 400):
        if self.music_channel and self.music_channel.get_busy():
            self._fade_end = time.monotonic() + fade_ms / 1000.0
            self.music_channel.fadeout(fade_ms)

    def shutdown(self):
        if self.enabled:
            try:
                pygame.mixer.quit()
            except pygame.error:
                pass
