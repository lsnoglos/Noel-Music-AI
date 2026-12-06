import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
import array
from noel import rvc_engine
from noel.voice_profiles import create_profile,save_pcm,reference,read_pcm

class RVCTests(unittest.TestCase):
    def test_attachment_integrity_and_routing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            sample=root/"sample.wav"
            save_pcm(sample,array.array("h",[1000,-1000]*44100*3),44100,1)
            profile=create_profile(root/"voices",sample,"Own",True,"Cantada")
            ref=reference(root/"voices",profile)
            ck=root/"model.pth"
            ck.write_bytes(b"fixture only")
            index=root/"model.index"
            index.write_bytes(b"index fixture")
            cancel=threading.Event()
            with self.assertRaises(ValueError):
                rvc_engine.attach(root/"voices",profile,ck,index,False,cancel)
            rvc_engine.attach(root/"voices",profile,ck,index,True,cancel)
            self.assertEqual(rvc_engine.attachment(ref,profile)[0].name,"voice.pth")
            def simulated(cli,args,cancel,log):
                self.assertIn("rvc",args)
                self.assertIn("retrieval_blend=0.5",args)
                self.assertIn("semitone_shift=0",args)
                import shutil
                shutil.copyfile(sample,args[args.index("--out")+1])
            with patch("noel.rvc_engine.ready",return_value=True),patch("noel.voice_engine.run_cli",side_effect=simulated):
                result=rvc_engine.convert_vocal(root/"audio.exe",root,"cpu",sample,ref,profile,root/"out.wav",root,cancel,lambda _:None)
            self.assertEqual(result["engine"],"rvc")
            self.assertEqual(read_pcm(root/"out.wav")[2],2)
            (ref.parent/"rvc"/"voice.pth").write_bytes(b"changed")
            with self.assertRaises(ValueError):
                rvc_engine.attachment(ref,profile)

    def test_manifest_wrong_revision_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            path=rvc_engine.package_path(root)
            path.parent.mkdir(parents=True)
            path.write_bytes(b"foo")
            rvc_engine.manifest_path(root).write_text('{"revision":"other","size":3,"sha256":"'+("a"*64)+'"}')
            self.assertFalse(rvc_engine.ready(root))
