import array
import unittest
from noel.voice_engine import replace_vocal_pcm,interval_frames

class IntervalVoiceTests(unittest.TestCase):
    def test_exact_outside(self):
        rate=8000
        source=array.array("h",[1000,-1000]*rate*4)
        old=array.array("h",[500,-500]*rate*4)
        new=array.array("h",[800,-800]*rate*2)
        output,report=replace_vocal_pcm(source,old,new,rate,2,1,3)
        self.assertEqual(output[:rate*2],source[:rate*2])
        self.assertEqual(output[rate*6:],source[rate*6:])
        self.assertEqual(output[rate*4],1300)
        self.assertEqual(len(output),len(source))
        self.assertTrue(report["pcm_outside_exact"])
    def test_invalid_duration(self):
        with self.assertRaises(ValueError):
            interval_frames(0,.5,8000,8000)
        with self.assertRaises(ValueError):
            interval_frames(0,2,8000,8000)
    def test_bad_alignment(self):
        a=array.array("h",[100]*24000)
        with self.assertRaises(ValueError):
            replace_vocal_pcm(a,a,array.array("h",[100]*10),8000,1,0,2)
