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

    def test_long_conversion_reconstructs_every_window(self):
        import threading
        from unittest.mock import patch
        from noel.voice_engine import convert_svc_chunks
        from noel.voice_profiles import save_pcm,read_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            original=array.array("h")
            for n in (500,900,1500):
                original.extend(array.array("h",[n,n,-n,-n])* (44100*11//2))
            source=root/"source.wav"
            save_pcm(source,original,44100,2)
            ref=root/"reference.wav"
            save_pcm(ref,original[:44100*2],44100,2)
            calls=[]
            def simulated(cli,args,cancel,log):
                path=args[args.index("--audio")+1]
                pcm,rate,channels=read_pcm(path)
                self.assertEqual(channels,1)
                calls.append(len(pcm)/rate)
                stereo=array.array("h")
                for s in pcm:
                    stereo.extend((s,s))
                save_pcm(args[args.index("--out")+1],stereo,rate,2)
            with patch("noel.voice_engine.run_cli",side_effect=simulated):
                report=convert_svc_chunks(root/"cli.exe",root,"cpu",source,ref,root/"out.wav",root,threading.Event(),lambda _:None)
            self.assertEqual(len(calls),2)
            self.assertTrue(all(1<=n<=22 for n in calls))
            actual,rate,channels=read_pcm(root/"out.wav")
            self.assertEqual(actual,original)
            self.assertEqual(report[-1]["end_s"],33)

    def test_silence_gate_preserves_short_voice(self):
        from noel.voice_engine import svc_signal_stats
        self.assertTrue(svc_signal_stats(array.array("h",[12,-12]*1600),16000)["near_silent"])
        self.assertFalse(svc_signal_stats(array.array("h",[0]*16000+[120,-120]*160),16000)["near_silent"])

    def test_instrumental_tail_bypasses_svc(self):
        import threading
        from unittest.mock import patch
        from noel.voice_engine import convert_svc_chunks
        from noel.voice_profiles import save_pcm,read_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            source=root/"source.wav"
            ref=root/"ref.wav"
            save_pcm(source,array.array("h",[1000,1000,-1000,-1000]* (44100*18//2)+[12,-12]*44100*12),44100,2)
            save_pcm(ref,array.array("h",[1000,-1000]*8000),16000,1)
            calls=[]
            def simulated(cli,args,cancel,log):
                pcm,rate,channels=read_pcm(args[args.index("--audio")+1])
                calls.append(len(pcm))
                save_pcm(args[args.index("--out")+1],pcm,rate,1)
            with patch("noel.voice_engine.run_cli",side_effect=simulated):
                report=convert_svc_chunks(root/"cli.exe",root,"cpu",source,ref,root/"out.wav",root,threading.Event(),lambda _:None)
            self.assertEqual(len(calls),1)
            self.assertEqual(report[1]["status"],"skipped_near_silence")
            pcm,rate,channels=read_pcm(root/"out.wav")
            self.assertEqual(len(pcm),30*44100*2)
            self.assertFalse(any(pcm[22*44100*2:]))

    def test_active_f0_failure_not_silently_ignored(self):
        import threading
        import json
        from unittest.mock import patch
        from noel.voice_engine import convert_svc_chunks
        from noel.voice_profiles import save_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            source=root/"source.wav"
            save_pcm(source,array.array("h",[1000,-1000]*44100),44100,1)
            def fail(cli,args,cancel,log):
                log.write_text("Seed-VC V1 f0 adjustment requires voiced F0 values")
                raise RuntimeError("Falló audio.cpp")
            with patch("noel.voice_engine.run_cli",side_effect=fail):
                with self.assertRaisesRegex(RuntimeError,"no detectó F0"):
                    convert_svc_chunks(root/"cli.exe",root,"cpu",source,source,root/"out.wav",root,threading.Event(),lambda _:None)
            self.assertFalse((root/"out.wav").exists())
            report=json.loads((root/"svc-chunks"/"windows.json").read_text())
            self.assertEqual(report[0]["status"],"failed_f0")

    def test_quality_presets_keep_pitch_conditioning(self):
        from noel.voice_engine import SVC_QUALITY
        self.assertEqual(SVC_QUALITY["Equilibrada"],(50,.7))
        self.assertEqual(SVC_QUALITY["Suave (experimental)"],(50,.5))
        self.assertEqual(SVC_QUALITY["Detallada (experimental)"],(70,.7))

    def test_f16_presets_select_correct_weight(self):
        from noel.voice_engine import svc_model_key,singing_keys,SVC_QUALITY
        self.assertEqual(singing_keys("Equilibrada"),("demucs","seed"))
        self.assertEqual(svc_model_key("Alta fidelidad F16 (prueba C)"),"seed_f16")
        self.assertEqual(SVC_QUALITY["Máxima fidelidad F16 (prueba D)"],(70,.7))

    def test_word_alignment_offsets_and_phrases(self):
        from noel.voice_engine import group_aligned_words
        words=[{"word":"Hola","start_sample":1600,"end_sample":4800},
               {"word":"mundo","start_sample":5000,"end_sample":8000},
               {"word":"Canto","start_sample":20000,"end_sample":24000}]
        result=group_aligned_words(words,10.,2.)
        self.assertEqual(len(result),2)
        self.assertEqual(result[0]["text"],"Hola mundo")
        self.assertAlmostEqual(result[0]["start"],10.1)
        self.assertAlmostEqual(result[1]["end"],11.5)
        with self.assertRaises(ValueError):
            group_aligned_words(words,10.,1.)

    def test_f16_route_uses_correct_model_and_steps(self):
        import threading
        from unittest.mock import patch
        from noel.voice_engine import convert_svc_chunks
        from noel.voice_profiles import save_pcm,read_pcm
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            source=root/"source.wav"
            save_pcm(source,array.array("h",[1000,-1000]*44100),44100,1)
            calls=[]
            def simulated(cli,args,cancel,log):
                calls.append(args)
                pcm,rate,ch=read_pcm(args[args.index("--audio")+1])
                save_pcm(args[args.index("--out")+1],pcm,rate,ch)
            with patch("noel.voice_engine.run_cli",side_effect=simulated):
                report=convert_svc_chunks(root/"cli.exe",root,"cpu",source,source,root/"out.wav",root,threading.Event(),lambda _:None,"Máxima fidelidad F16 (prueba D)")
            self.assertEqual(len(calls),1)
            self.assertTrue(str(calls[0][calls[0].index("--model")+1]).endswith("seed-vc-mlx-f16.gguf"))
            self.assertEqual(calls[0][calls[0].index("--num-inference-steps")+1],"70")
            self.assertIn("f0_condition=true",calls[0])
            self.assertEqual(report[0]["model"],"seed_f16")
