import array
import math
import tempfile
import unittest
from pathlib import Path
from noel.voice_profiles import save_pcm,read_pcm
from noel.voice_engine import normalize_reference

class ReferenceTests(unittest.TestCase):
    def test_weak_signal(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b=Path(tmp)/"a.wav",Path(tmp)/"b.wav"
            save_pcm(a,array.array("h",[int(400*math.sin(i*.1)) for i in range(48000)]),48000)
            before=a.read_bytes()
            report=normalize_reference(a,b)
            pcm,_,_=read_pcm(b)
            self.assertGreater(report["gain_db"],0)
            self.assertLessEqual(max(abs(min(pcm)),abs(max(pcm))),26029)
            self.assertEqual(a.read_bytes(),before)
    def test_silence(self):
        with tempfile.TemporaryDirectory() as tmp:
            a,b=Path(tmp)/"a.wav",Path(tmp)/"b.wav"
            save_pcm(a,array.array("h",[0]*48000),48000)
            with self.assertRaises(ValueError):
                normalize_reference(a,b)
            self.assertFalse(b.exists())
