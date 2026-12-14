"""Generate the original Danau Toba development score as mono PCM."""

import math
import random
import sys
import wave
from array import array

RATE = 44100
samples = [0.0] * (66 * RATE)
rng = random.Random(346)  # noqa: S311 - reproducible percussion noise


def strike(start, frequency, duration, volume, noise=0.0, sweep=0.0):
    offset = round(start * RATE)
    for index in range(min(round(duration * RATE), len(samples) - offset)):
        t = index / RATE
        angle = math.tau * t * (frequency + sweep * t / 2)
        envelope = min(1, t * 250) * math.exp(-5 * t / duration)
        sound = math.sin(angle) + 0.3 * math.sin(2.01 * angle) + noise * rng.uniform(-1, 1)
        samples[offset + index] += volume * envelope * sound


for i in range(165):
    root = [0, -5, -3, -7][i // 8 % 4]
    if i % 4 == 0:
        strike(i * 0.4, 110 * 2 ** (root / 12), 2, 0.32)
    if i % 8 != 7:
        strike(
            i * 0.4,
            440
            * 2 ** (([0, 3, 7, 10, 12, 7, 3, 0, 7, 12, 15, 10, 7, 3, 0, 3][i % 16] + root) / 12),
            1.25,
            0.15,
        )
    if 39 < i * 0.4 < 54:
        strike(i * 0.4, 82, 0.4, 0.22, 0.24, -65)
peak = max(map(abs, samples))
with wave.open(sys.argv[1], "wb") as output:
    output.setparams((1, 2, RATE, 0, "NONE", ""))
    output.writeframes(array("h", (int(24500 * x / peak) for x in samples)).tobytes())
