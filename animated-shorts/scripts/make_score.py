"""Write the original music-box score for The Sleepy Moon, using only Python's standard library."""

import array
import math
import sys
import wave

SAMPLE_RATE = 44100
LENGTH_SECONDS = 25

# (start second, pitch in Hz, loudness 0-1, ring time in seconds)
MELODY = [(0.0, 659, .5, 1.2), (0.5, 523, .45, 1.2), (1.0, 392, .45, 1.6), (2.0, 440, .4, 1.4), (2.5, 392, .4, 1.4),
          (3.0, 330, .4, 1.8), (4.2, 294, .4, 1.6), (4.9, 262, .4, 1.6), (5.6, 220, .4, 2.2), (6.8, 196, .35, 2.4),
          (8.8, 392, .3, 1.2), (9.6, 440, .3, 1.2), (10.2, 494, .3, .6), (10.9, 494, .3, .6), (11.6, 587, .35, 1.0)]
BRIGHT = [(13.9, 523), (14.2, 659), (14.5, 784), (14.8, 1047), (15.6, 784), (16.1, 880), (16.6, 784),
          (17.6, 523), (18.0, 659), (18.4, 784), (18.8, 1047), (19.5, 988), (20.0, 784), (20.5, 1047)]
ENDING = [(21.5, 392, .45, 1.2), (21.9, 523, .45, 1.2), (22.3, 659, .45, 1.6), (23.4, 1319, .5, .3), (23.55, 1245, .5, 1.3)]
BASS = [(0, 131), (2, 110), (4.2, 98), (6.5, 82), (8.8, 98), (11.6, 98), (13.9, 131), (15.8, 110), (17.6, 131), (19.5, 98), (21.5, 131)]


def add_note(samples, start, pitch, loudness, ring):
    """Mix one bell-like note into the samples list. Times are seconds; the list is changed in place."""
    first = int(start * SAMPLE_RATE)
    last = min(len(samples), first + int(ring * 2.5 * SAMPLE_RATE))
    for index in range(first, last):
        time = (index - first) / SAMPLE_RATE
        attack = min(1.0, time / 0.006)
        angle = 2 * math.pi * pitch * time
        tone = math.sin(angle) + 0.35 * math.sin(2 * angle) * math.exp(-3 * time) + 0.15 * math.sin(4 * angle) * math.exp(-8 * time)
        samples[index] += tone * loudness * attack * math.exp(-time / (ring * 0.45))


def build_samples():
    """Return the whole score as a list of numbers between -1 and 1, one per sample."""
    samples = [0.0] * (LENGTH_SECONDS * SAMPLE_RATE)
    for note in MELODY + ENDING:
        add_note(samples, *note)
    for start, pitch in BRIGHT:
        add_note(samples, start, pitch, 0.42, 1.0)
    for start, pitch in BASS:
        add_note(samples, start, pitch, 0.32, 2.2)
    loudest = max(abs(value) for value in samples)
    fade_start = len(samples) - SAMPLE_RATE // 2
    for index in range(len(samples)):
        fade = min(1.0, (len(samples) - index) / (len(samples) - fade_start))
        samples[index] = samples[index] / loudest * 0.85 * fade
    return samples


def write_score(path):
    """Save the score as a mono 16-bit WAV at path and return path."""
    numbers = array.array("h", [int(value * 32767) for value in build_samples()])
    if sys.byteorder == "big":
        numbers.byteswap()
    with wave.open(str(path), "wb") as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(SAMPLE_RATE)
        output.writeframes(numbers.tobytes())
    return path


if __name__ == "__main__":
    write_score(sys.argv[1])
