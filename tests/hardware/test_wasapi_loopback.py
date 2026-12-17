r"""Opt-in hardware test for the Windows WASAPI loopback vertical slice.

Run with::

    $env:SEMA_WASAPI_HARDWARE = "1"
    .venv-v2\Scripts\python.exe -m pytest tests\hardware\test_wasapi_loopback.py -q

The test plays a quiet 440 Hz tone through the default WASAPI output and
verifies that the default loopback endpoint captures it.  Audio stays in
memory; no captured samples are written to disk.
"""

from __future__ import annotations

import os
import unittest

@unittest.skipUnless(os.name == "nt" and os.environ.get("SEMA_WASAPI_HARDWARE") == "1", "opt-in Windows WASAPI hardware probe")
class WasapiLoopbackHardwareTests(unittest.TestCase):
    def test_default_loopback_captures_synthetic_tone(self) -> None:
        from app.audio.wasapi_probe import run_loopback_tone

        result = run_loopback_tone(seconds=0.5)
        self.assertTrue(result.get("ok"), result)
        self.assertTrue(result.get("tone_detected"), result)
        self.assertGreater(float(result["rms"]), 200.0)
        self.assertGreater(float(result["tone_power_ratio"]), 5.0)
        self.assertEqual(result["native_channels"], 2)
        self.assertGreaterEqual(result["captured_frames"], 1_000)

    def test_two_loopback_streams_share_one_pyaudio_instance(self) -> None:
        import time

        import pyaudiowpatch as pyaudio

        from app.audio.wasapi import WasapiBackend
        from app.audio.wasapi_probe import _tone_pcm

        first = WasapiBackend()
        second = WasapiBackend()
        first_frames: list[bytes] = []
        second_frames: list[bytes] = []
        try:
            loopback = first.default_loopback_device()
            first.open_stream(device=loopback.index, callback=first_frames.append)
            second.open_stream(device=loopback.index, callback=second_frames.append)
            self.assertIs(first._audio, second._audio)

            audio = first._ensure_audio()
            output = audio.get_default_wasapi_device(d_out=True)
            stream = audio.open(
                format=pyaudio.paInt16,
                channels=int(output["maxOutputChannels"]),
                rate=int(output["defaultSampleRate"]),
                output=True,
                output_device_index=int(output["index"]),
                frames_per_buffer=int(output["defaultSampleRate"] * 0.05),
            )
            tone = _tone_pcm(
                440.0,
                int(output["defaultSampleRate"]),
                int(output["maxOutputChannels"]),
                0.4,
                0.08,
            )
            step = (
                int(output["defaultSampleRate"] * 0.05)
                * int(output["maxOutputChannels"])
                * 2
            )
            try:
                for offset in range(0, len(tone), step):
                    stream.write(tone[offset : offset + step])
            finally:
                stream.stop_stream()
                stream.close()
            time.sleep(0.3)
        finally:
            first.close()
            second.close()

        self.assertTrue(first_frames)
        self.assertTrue(second_frames)
        self.assertEqual({len(frame) for frame in first_frames + second_frames}, {1_600})


if __name__ == "__main__":
    unittest.main()
