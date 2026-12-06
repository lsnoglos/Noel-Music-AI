"""Optional native RVC adapter and local, authorized checkpoint attachments."""
import json
import re
import shutil
import tempfile
import time
import urllib.request
import uuid
from pathlib import Path
from .voice_profiles import hash_file, reference, save_pcm
from .studio import write_json

REVISION="96367c9cb9d7484206d629ba92a8745af03499c6"
REPO="audio-cpp/audio.cpp-gguf"
FILE="RVC-GGUF/rvc-f16.gguf"
URL="https://huggingface.co/"+REPO+"/resolve/"+REVISION+"/"+FILE
METADATA="https://huggingface.co/api/models/"+REPO+"/tree/"+REVISION+"/RVC-GGUF"
MAX_WEIGHT=12*1024**3

def package_path(models):
    return Path(models)/"voice-models"/FILE

def package_metadata():
    with urllib.request.urlopen(METADATA,timeout=30) as response:
        entries=json.loads(response.read(1024*1024))
    entry=next((x for x in entries if x.get("path")==FILE),None)
    if not entry:
        raise ValueError("El archivo RVC no está disponible en la revisión fijada.")
    size=entry["size"]
    digest=entry["lfs"]["oid"]
    if not isinstance(size,int) or not 0<size<=MAX_WEIGHT or not re.fullmatch("[0-9a-f]{64}",digest):
        raise ValueError("Metadatos RVC inválidos.")
    return dict(revision=REVISION,size=size,sha256=digest)

def manifest_path(models):
    return package_path(models).with_suffix(".verified.json")

def ready(models,verify=True):
    try:
        meta=json.loads(manifest_path(models).read_text("utf-8"))
        path=package_path(models)
        return (meta["revision"]==REVISION and 0<meta["size"]<=MAX_WEIGHT and
                re.fullmatch("[0-9a-f]{64}",meta["sha256"]) is not None and
                path.stat().st_size==meta["size"] and
                (not verify or hash_file(path)==meta["sha256"]))
    except (OSError,ValueError,KeyError,TypeError):
        return False

def install(models,cancel,progress,source=None):
    from .voice_engine import download,copy_verified_weight
    meta=package_metadata()
    path=package_path(models)
    if source is None:
        download(URL,path,meta["size"],meta["sha256"],cancel,progress)
    else:
        if Path(source).resolve()==path.resolve():
            if hash_file(path)!=meta["sha256"] or path.stat().st_size!=meta["size"]:
                raise ValueError("El archivo local no coincide con la revisión RVC.")
        else:
            copy_verified_weight(source,path,meta["size"],meta["sha256"],cancel,
                                 lambda n:progress(path.name,n,meta["size"]))
    write_json(manifest_path(models),meta)

def attach(root,profile,checkpoint,index,authorized,cancel):
    if not authorized:
        raise ValueError("Se requiere autorización explícita de esta voz.")
    reference(root,profile)
    checkpoint=Path(checkpoint)
    index=Path(index) if index else None
    if checkpoint.suffix.lower() not in (".pth",".pt") or not checkpoint.is_file() or not 0<checkpoint.stat().st_size<=1024**3:
        raise ValueError("Selecciona un checkpoint RVC propio y compatible (.pth/.pt).")
    if index and (index.suffix.lower()!=".index" or not index.is_file() or not 0<index.stat().st_size<=2*1024**3):
        raise ValueError("Índice RVC inválido.")
    parent=Path(root)/profile["id"]
    target=parent/"rvc"
    if target.exists():
        raise ValueError("Este perfil ya tiene un modelo RVC. Usa otro perfil para una nueva versión.")
    stage=Path(tempfile.mkdtemp(prefix=".rvc-",dir=parent))
    try:
        files={"voice.pth":checkpoint}
        if index:
            files["voice.index"]=index
        hashes={}
        for name,src in files.items():
            dest=stage/name
            with src.open("rb") as inp,dest.open("xb") as out:
                while data:=inp.read(1024*1024):
                    if cancel.is_set():
                        raise InterruptedError("Copia cancelada")
                    out.write(data)
            hashes[name]=hash_file(dest)
        if cancel.is_set():
            raise InterruptedError("Copia cancelada")
        write_json(stage/"model.json",{"authorized":True,"profile_id":profile["id"],"sha256":hashes})
        stage.rename(target)
    finally:
        if stage.exists():
            shutil.rmtree(stage)

def attachment(reference_path,profile,verify=True):
    folder=Path(reference_path).parent/"rvc"
    meta=json.loads((folder/"model.json").read_text("utf-8"))
    hashes=meta["sha256"]
    if not meta.get("authorized") or meta["profile_id"]!=profile["id"] or set(hashes) not in ({"voice.pth"},{"voice.pth","voice.index"}):
        raise ValueError("Modelo vocal RVC no autorizado o inválido.")
    for name,digest in hashes.items():
        path=folder/name
        if not path.is_file() or (verify and hash_file(path)!=digest):
            raise ValueError("Archivo RVC modificado o ausente.")
    return folder/"voice.pth",folder/"voice.index" if "voice.index" in hashes else None

def convert_vocal(cli,models,backend,source,reference_path,profile,output,folder,cancel,stage):
    from .voice_engine import run_cli,load_stereo
    if not ready(models):
        raise ValueError("Instala y verifica RVC F16 desde Modelos.")
    checkpoint,index=attachment(reference_path,profile)
    args=["--task","vc","--family","rvc","--model",package_path(models),"--backend",backend,
          "--audio",source,"--out",output,"--out-format","pcm16",
          "--request-option",f"voice_model_path={checkpoint}","--request-option","pitch_extractor=rmvpe",
          "--request-option","semitone_shift=0","--request-option","pitch_filter_radius=3",
          "--request-option","rms_mix_rate=0.25","--request-option","unvoiced_protection=0.33",
          "--request-option","output_sample_rate=44100",
          "--session-option","rvc.weight_type=f16"]
    if index:
        args.extend(["--request-option",f"retrieval_index_file={index}","--request-option","retrieval_blend=0.5"])
    else:
        args.extend(["--request-option","retrieval_blend=0"])
    stage("Convirtiendo canto con RVC · procesamiento nativo")
    start=time.perf_counter()
    run_cli(cli,args,cancel,Path(folder)/"rvc.log")
    if cancel.is_set():
        raise InterruptedError("Conversión cancelada")
    original=load_stereo(source)
    converted=load_stereo(output)
    delta=len(converted)-len(original)
    if abs(delta)>8820:
        raise ValueError("RVC devolvió una duración incompatible.")
    if delta<0:
        converted.extend([0]*(-delta))
    save_pcm(output,converted[:len(original)],44100,2)
    return {"engine":"rvc","seconds":time.perf_counter()-start,"duration_delta_s":delta/88200,
            "checkpoint_sha256":hash_file(checkpoint),"retrieval_blend":0.5 if index else 0}

def envelope_alignment(original,converted,rate=44100):
    """Coarse RMS correlation; diagnostic only, not proof of phonetic alignment."""
    import math
    block=max(1,round(rate*.02))*2
    def env(pcm):
        return [math.sqrt(sum(x*x for x in pcm[i:i+block])/len(pcm[i:i+block]))
                for i in range(0,len(pcm),block)]
    a,b=env(original),env(converted)
    scores=[]
    for shift in range(-10,11):
        pairs=[(x,b[i+shift]) for i,x in enumerate(a) if 0<=i+shift<len(b)]
        if len(pairs)<20:
            continue
        mx=sum(x for x,y in pairs)/len(pairs)
        my=sum(y for x,y in pairs)/len(pairs)
        xx=sum((x-mx)**2 for x,y in pairs)
        yy=sum((y-my)**2 for x,y in pairs)
        if xx>0 and yy>0:
            scores.append((sum((x-mx)*(y-my) for x,y in pairs)/math.sqrt(xx*yy),shift))
    if not scores:
        return {"estimated_delay_ms":None,"correlation":None}
    score,shift=max(scores,key=lambda item:(item[0],-abs(item[1])))
    return {"estimated_delay_ms":shift*20,"correlation":round(score,4),"method":"RMS envelope, ±200 ms, no correction"}

def laboratory(root,models,folder,source,reference_path,profile,mode,separator,overlap,variants,cancel,stage,on_result):
    from . import voice_engine as ve
    from .voice_profiles import read_pcm,resample
    from .diagnostics import PeakMonitor
    cli=ve.binary(root,mode)
    if not cli:
        raise ValueError("Instala audio.cpp en Modelos.")
    if not profile.get("authorized") or hash_file(reference_path)!=profile["sha256"]:
        raise ValueError("Referencia inválida.")
    folder=Path(folder)
    folder.mkdir(parents=True,exist_ok=False)
    pcm,rate,ch=read_pcm(source)
    pcm=pcm[:20*rate*ch]
    clip=folder/"original.wav"
    save_pcm(clip,pcm,rate,ch)
    del pcm
    vocal=folder/"original-vocal.wav"
    stage("Separando la misma muestra para todas las pruebas")
    ve.extract_stem(root,models,mode,clip,vocal,"vocals",cancel,separator=separator,overlap=overlap)
    backing=ve.instrumental_residual(ve.load_stereo(clip),ve.load_stereo(vocal))
    save_pcm(folder/"instrumental.wav",backing,44100,2)
    original=ve.load_stereo(vocal)
    ref=folder/"reference.wav"
    ve.normalize_reference(reference_path,ref)
    report=[]
    backend="cpu" if mode=="cpu" else "cuda"
    for i,label in enumerate(variants):
        if cancel.is_set():
            raise InterruptedError("Laboratorio cancelado")
        sub=folder/f"test-{i+1}"
        sub.mkdir()
        start=time.perf_counter()
        item={"variant":label,"separator":separator,"status":"failed"}
        stage(f"Prueba {i+1}/{len(variants)} · {label}")
        try:
            with PeakMonitor() as monitor:
                out=sub/"raw.wav"
                if label=="RVC personalizado":
                    detail=convert_vocal(cli,models,backend,vocal,reference_path,profile,out,sub,cancel,stage)
                else:
                    key=ve.svc_model_key(label)
                    if not ve.model_ready(models,key):
                        raise ValueError("Modelo no instalado: "+key)
                    detail=ve.convert_svc_chunks(cli,models,backend,vocal,ref,out,sub,cancel,stage,label,seed=2026)
                converted=ve.load_stereo(out)
                alignment=envelope_alignment(original,converted)
                balanced,quality=ve.balance_vocals(original,converted)
                save_pcm(sub/"voice.wav",balanced,44100,2)
                save_pcm(sub/"mix.wav",ve.mix_stems(backing,balanced),44100,2)
            item.update(status="ok",detail=detail,quality=quality,alignment_diagnostic=alignment,peak_system_gpu_mib=monitor.peak_gpu_mib,
                        peak_system_ram_bytes=monitor.peak_ram_bytes)
        except InterruptedError:
            raise
        except Exception as exc:
            item["error"]=str(exc)
        item["elapsed_s"]=time.perf_counter()-start
        report.append(item)
        write_json(folder/"report.json",report)
        on_result(label,sub,item)
    return report
