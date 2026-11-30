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

    def test_transcription_adapter(self):
        from pathlib import Path
        import tempfile
        import threading
        from unittest.mock import patch
        from noel.voice_engine import transcribe_lyrics
        from noel.voice_profiles import save_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            source=root/"source.wav"
            save_pcm(source,array.array("h",[1000,-1000]*16000*2),16000,2)
            def extract(root,models,mode,source,dest,kind,cancel):
                import shutil
                shutil.copyfile(source,dest)
                return dest
            # Stereo channels must not cancel when folded to mono.
            save_pcm(source,array.array("h",[1000,1000,-1000,-1000]*16000),16000,2)
            def cli(binary,args,cancel,log):
                Path(args[args.index("--text-out")+1]).write_text("Prueba de letra",encoding="utf-8")
                self.assertIn("qwen3_asr",args)
            with patch("noel.voice_engine.binary",return_value=root/"audio.exe"),patch("noel.voice_engine.model_ready",return_value=True),patch("noel.voice_engine.extract_stem",side_effect=extract),patch("noel.voice_engine.run_cli",side_effect=cli):
                result=transcribe_lyrics(root,root,"cpu",source,"es",threading.Event(),lambda s:None)
            self.assertEqual(result,[{"start":0.0,"end":2.0,"text":"Prueba de letra"}])

    def test_residual_recovers_missing_instrument(self):
        from noel.voice_engine import instrumental_residual
        original=array.array("h",[1700,-1500])
        vocal=array.array("h",[1500,-1500])
        self.assertEqual(list(instrumental_residual(original,vocal)),[200,0])

    def test_precise_transcription_routes_aligner(self):
        from pathlib import Path
        import json
        import tempfile
        import threading
        from unittest.mock import patch
        from noel.voice_engine import transcribe_lyrics
        from noel.voice_profiles import save_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            source=root/"source.wav"
            save_pcm(source,array.array("h",[1000,-1000]*16000),16000,1)
            def extract(root,models,mode,source,dest,kind,cancel):
                import shutil
                shutil.copyfile(source,dest)
            calls=[]
            def cli(binary,args,cancel,log):
                calls.append(args[args.index("--task")+1])
                if "--text-out" in args:
                    Path(args[args.index("--text-out")+1]).write_text("Hola mundo",encoding="utf-8")
                else:
                    self.assertIn("qwen3_forced_aligner",args)
                    self.assertEqual(args[args.index("--text")+1],"Hola mundo")
                    Path(args[args.index("--words-out")+1]).write_text(json.dumps([
                        {"word":"Hola","start_sample":1600,"end_sample":8000},
                        {"word":"mundo","start_sample":9600,"end_sample":16000}]),encoding="utf-8")
            with patch("noel.voice_engine.binary",return_value=root/"audio.exe"),patch("noel.voice_engine.model_ready",return_value=True),patch("noel.voice_engine.extract_stem",side_effect=extract),patch("noel.voice_engine.run_cli",side_effect=cli):
                result=transcribe_lyrics(root,root,"cpu",source,"es",threading.Event(),lambda s:None,precise=True)
            self.assertEqual(calls,["asr","align"])
            self.assertTrue(result[0]["aligned"])
            self.assertAlmostEqual(result[0]["start"],.1)

    def test_roformer_routes_two_stems_and_overlap(self):
        from pathlib import Path
        import tempfile
        import threading
        from unittest.mock import patch
        from noel.voice_engine import extract_stem
        from noel.voice_profiles import save_pcm,read_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            source=root/"source.wav"
            save_pcm(source,array.array("h",[1000,1000]*44100),44100,2)
            def cli(binary,args,cancel,log):
                self.assertIn("bs_roformer",args)
                self.assertIn("bs_roformer.num_overlap=2",args)
                out=Path(args[args.index("--out-dir")+1])
                save_pcm(out/"instrumental.wav",array.array("h",[321,321]*44100),44100,2)
                save_pcm(out/"vocals.wav",array.array("h",[679,679]*44100),44100,2)
            with patch("noel.voice_engine.binary",return_value=root/"audio.exe"),patch("noel.voice_engine.model_ready",return_value=True),patch("noel.voice_engine.run_cli",side_effect=cli):
                result=extract_stem(root,root,"cpu",source,root/"preview.wav","instrumental",threading.Event(),separator="roformer",overlap=2)
            pcm,rate,channels=read_pcm(result)
            self.assertEqual(pcm[0],321)
            self.assertEqual((rate,channels),(44100,2))
