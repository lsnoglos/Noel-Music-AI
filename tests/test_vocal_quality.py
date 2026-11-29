import array
import hashlib
import tempfile
import unittest
from pathlib import Path
from noel.voice_engine import balance_vocals,weight_hash

class QualityTests(unittest.TestCase):
    def test_quiet_vocal_is_raised(self):
        original=array.array("h",[1000,-1000]*44100)
        converted=array.array("h",[400,-400]*44100)
        result,report=balance_vocals(original,converted)
        self.assertEqual(len(result),len(converted))
        self.assertGreater(result[0],1000)
        self.assertEqual(report["active_window_coverage"],1)
        self.assertEqual(converted[0],400)
    def test_silence_is_not_amplified(self):
        with self.assertRaisesRegex(ValueError,"incompleta"):
            balance_vocals(array.array("h",[1000,-1000]*44100),array.array("h",[0]*88200))
    def test_blob_digest(self):
        data=b"model"
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)/"model"
            p.write_bytes(data)
            expected="git:"+hashlib.sha1(b"blob 5\0"+data).hexdigest()
            self.assertEqual(weight_hash(p,expected,len(data)),expected)
