"""Write a ten-second original chase score to a mono WAV for the local preview."""

import math
import random
import sys
import wave
from array import array

RATE = 44100
samples = [0.0] * (10 * RATE)
rng = random.Random(346)  # noqa: S311 - reproducible percussion noise


def strike(start, frequency, duration, volume, noise=0.0, sweep=0.0):
    offset = round(start * RATE)
    for index in range(min(round(duration * RATE), len(samples) - offset)):
        t = index / RATE
        angle = math.tau * t * (frequency + sweep * t / 2)
        envelope = min(1, t * 250) * math.exp(-5 * t / duration)
        sound = math.sin(angle) + 0.3 * math.sin(2.01 * angle) + noise * rng.uniform(-1, 1)
        samples[offset + index] += volume * envelope * sound


melody = [0, 7, 3, 10, 7, 12, 10, 7, 5, 12, 7, 14, 10, 7, 5, 3]
for beat in range(40):
    note = melody[beat % len(melody)] + (5 if 16 <= beat < 32 else 0)
    strike(beat / 4, 293.66 * 2 ** (note / 12), 0.38, 0.15)
    if beat % 2 == 0:
        strike(beat / 4, 98 if beat % 8 >= 4 else 73.42, 0.45, 0.26)
    strike(beat / 4 + 0.025, 188, 0.095, 0.105, 1.1, -1100)
for step in range(28):
    strike(step / 2.8, 93, 0.24, 0.32, 0.23, -260)
strike(2.25, 1200, 0.4, 0.07, 0.48, -2100)
for offset, pitch in enumerate([880, 1174.66, 1760]):
    strike(5.85 + offset * 0.105, pitch, 0.85, 0.19)
peak = max(map(abs, samples))
with wave.open(sys.argv[1], "wb") as output:
    output.setparams((1, 2, RATE, 0, "NONE", ""))
    output.writeframes(array("h", (int(24500 * x / peak) for x in samples)).tobytes())
