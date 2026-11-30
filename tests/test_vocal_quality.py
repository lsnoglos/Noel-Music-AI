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

    def test_half_coverage_rejected(self):
        original=array.array("h",[1000,-1000]*44100)
        converted=array.array("h",[1000,-1000]*22050+[0]*44100)
        with self.assertRaisesRegex(ValueError,"incompleta"):
            balance_vocals(original,converted)

    def test_phase_cancellation(self):
        from noel.voice_profiles import safe_mono
        self.assertEqual(list(safe_mono(array.array("h",[1000,-1000,-1000,1000]))),[1000,-1000])
        self.assertEqual(list(safe_mono(array.array("h",[1000,1000,-1000,-1000]))),[1000,-1000])

    def test_windows_cover_complete_source(self):
        from noel.voice_engine import svc_windows
        for seconds in (10,29,31,60,120,300):
            windows=list(svc_windows(seconds*44100))
            self.assertEqual(windows[0][0],0)
            self.assertEqual(windows[-1][1],seconds*44100)
            self.assertTrue(all(0<b-a<=22*44100 for a,b in windows))
            self.assertTrue(all(b-c==2*44100 for (_,b),(c,_) in zip(windows,windows[1:])))
