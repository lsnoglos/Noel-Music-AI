"""Optional audio.cpp v0.9.6: verified downloads and sequential local SVC pipeline."""
import array
import hashlib
import json
import math
import os
import shutil
import subprocess
import tempfile
import time
import urllib.request
import uuid
import zipfile
import wave
from pathlib import Path
from .voice_profiles import read_pcm,resample,save_pcm,hash_file,save_phrase
from .studio import write_json

TAG="v0.9.6"
RELEASE="https://github.com/0xShug0/audio.cpp/releases/download/"+TAG+"/"
HF="https://huggingface.co/audio-cpp/audio.cpp-gguf/resolve/"
SINGING_KEYS=("demucs","seed")
SVC_QUALITY={"Equilibrada":(50,.7),"Suave (experimental)":(50,.5),"Detallada (experimental)":(70,.7),
             "Alta fidelidad F16 (prueba C)":(50,.7),"Máxima fidelidad F16 (prueba D)":(70,.7)}
SEPARATORS={"HTDemucs Q8":"demucs","BS-RoFormer Q8 (experimental)":"roformer"}
ROFORMER_PRECISION={"Rápida (1)":1,"Equilibrada (2)":2,"Alta (4)":4}

def svc_model_key(quality):
    if quality not in SVC_QUALITY:
        raise ValueError("Calidad vocal desconocida.")
    return "seed_f16" if "F16" in quality else "seed"

def singing_keys(quality):
    return ("demucs",svc_model_key(quality))

MODELS={
    "seed_f16":("SeedVC-MLX-GGUF/seed-vc-mlx-f16.gguf",3629186560,"03740be5b4b55ae677c34d63514ff879aaedd6a77fd31773938166fb84debf93","4c9a3098d552a0f3d9b2adc11638a11022c07d7e"),
    "aligner":("Qwen3-ForcedAligner-0.6B-GGUF/qwen3-forced-aligner-0.6b-q8_0.gguf",1129966496,"75209490b11cec2b0db749ca5f4ff92266f58efd30f7fd04d9eb2a3ac9cc929f","09fe073ba154561f4474162e8bd4ab233a848eca"),
    "roformer":("BS-RoFormer-ep368-GGUF/bs-roformer-ep368-q8_0.gguf",172533760,"c3d3fc0ebf20a21f6dec38df66f919c892efed680dd006de367ec462611200bc","6f45df32f8fb283e4cfce3d3e1cb7688986fcbe6"),
    "asr":("Qwen3-ASR-0.6B-GGUF/qwen3-asr-0.6b-q8_0.gguf",1151279968,"5c53bbb9a6b2ade85c16c290c560658ca18b78a23c323378528f1f945683fcbe","6f45df32f8fb283e4cfce3d3e1cb7688986fcbe6"),
    "denoise":("DeepFilterNet2/deepfilternet2.safetensors",9368328,"git:d2a4fe4e5dbb1a51f9ec41162460ce82ca4667a6","04a37f2e80ff2dbcdd84cc67848a970bd02a73e0"),
    "tts":("Qwen3-TTS-12Hz-0.6B-Base-GGUF/qwen3-tts-12hz-0.6b-base-q8_0.gguf",1991217728,"c7d0e6c9485a25ae1f6a4c0796f0023230a0051c44cbd2bd05d73770f2cce637","6f45df32f8fb283e4cfce3d3e1cb7688986fcbe6"),
    "demucs":("HTDemucs-GGUF/htdemucs-q8_0.gguf",61940768,"b0f532ac6e5f373aeb11fa0df73253251e133832d9c8b9942dc58f50bc5b4388","4c9a3098d552a0f3d9b2adc11638a11022c07d7e"),
    "seed":("SeedVC-MLX-GGUF/seed-vc-mlx-q8_0.gguf",3120809440,"17aaccb16e230a5b105187b7bccf3a67ec9899047cddac255c335c73091a88c8","6f45df32f8fb283e4cfce3d3e1cb7688986fcbe6"),
}
ASSETS={
    "cpu":[("audio-v0.9.6-bin-windows-x64-cpu-portable.zip",35202438,"5d2e7fe24dbec0f8267db00ab2c6ccdd24799d916cb7beef3168eb66a53a4077")],
    "gpu":[("audio-v0.9.6-bin-windows-x64-cuda12.4.zip",471249296,"ff7783e29b02e9006fa4304b9cdeffa030cd5a184998090f769f0a1d221b2698"),
           ("audio-v0.9.6-cudart-windows-x64-cuda12.4.zip",607273675,"283fbf6927021b8e73cd22e6c3c300c2d12adb66361bc1d392401e1ca2759297")],
}
def kind(mode):
    return "cpu" if mode=="cpu" else "gpu"
def model_path(root,key):
    return Path(root)/"voice-models"/MODELS[key][0]
def runtime_dir(root,mode):
    return Path(root)/"voice-engines"/(TAG+"-"+kind(mode))
def weight_hash(path,digest,size):
    if digest.startswith("git:"):
        h=hashlib.sha1(f"blob {size}\0".encode())
        with Path(path).open("rb") as f:
            while chunk:=f.read(1024*1024):
                h.update(chunk)
        return "git:"+h.hexdigest()
    return hash_file(path)

def model_ready(root,key):
    path=model_path(root,key)
    _,size,digest,_=MODELS[key]
    return path.is_file() and path.stat().st_size==size and weight_hash(path,digest,size)==digest
def binary(root,mode,verify=True):
    folder=runtime_dir(root,mode)
    try:
        meta=json.loads((folder/"manifest.json").read_text("utf-8"))
        cli=folder/"audiocpp_cli.exe"
        if not cli.is_file() or "audiocpp_cli.exe" not in meta:
            return None
        if verify and any(Path(n).name!=n or not (folder/n).is_file() or hash_file(folder/n)!=h for n,h in meta.items()):
            return None
        return cli
    except (OSError,ValueError,TypeError,AttributeError):
        return None
def copy_verified_weight(source,destination,size,digest,cancel,progress):
    source,destination=Path(source),Path(destination)
    if not source.is_file() or source.stat().st_size!=size or weight_hash(source,digest,size)!=digest:
        raise ValueError("El archivo no coincide con el modelo seleccionado.")
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=destination.with_name(destination.name+"."+uuid.uuid4().hex+".tmp")
    try:
        copied=0
        with source.open("rb") as inp,temporary.open("xb") as out:
            while data:=inp.read(1024*1024):
                if cancel.is_set():
                    raise InterruptedError("Copia cancelada")
                out.write(data)
                copied+=len(data)
                progress(copied)
        if copied!=size or weight_hash(temporary,digest,size)!=digest:
            raise ValueError("La copia no coincide con el modelo.")
        if cancel.is_set():
            raise InterruptedError("Copia cancelada")
        os.replace(temporary,destination)
    finally:
        temporary.unlink(missing_ok=True)

def download(url,path,size,digest,cancel,progress):
    path.parent.mkdir(parents=True,exist_ok=True)
    if path.is_file() and path.stat().st_size==size and weight_hash(path,digest,size)==digest:
        return
    if shutil.disk_usage(path.parent).free<size:
        raise ValueError("Espacio insuficiente para "+path.name)
    part=path.with_suffix(path.suffix+".part")
    h=hashlib.sha1(f"blob {size}\0".encode()) if digest.startswith("git:") else hashlib.sha256()
    n=0
    try:
        with urllib.request.urlopen(url,timeout=45) as response,part.open("wb") as out:
            while data:=response.read(1024*1024):
                if cancel.is_set():
                    raise InterruptedError("Descarga cancelada")
                n+=len(data)
                if n>size:
                    raise ValueError("Tamaño incorrecto: "+path.name)
                h.update(data)
                out.write(data)
                progress(path.name,n,size)
        if n!=size or (("git:" if digest.startswith("git:") else "")+h.hexdigest())!=digest:
            raise ValueError("Integridad del archivo incorrecta: "+path.name)
        os.replace(part,path)
    finally:
        part.unlink(missing_ok=True)
def install(root,models,mode,cancel,progress,keys=None):
    for key in (MODELS if keys is None else keys):
        name,size,digest,rev=MODELS[key]
        url=("https://raw.githubusercontent.com/0xShug0/audio.cpp/"+rev+"/assets/framework/audio_utilities/deepfilternet2/deepfilternet2.safetensors") if key=="denoise" else HF+rev+"/"+name
        download(url,model_path(models,key),size,digest,cancel,progress)
    if binary(root,mode):
        return
    folder=runtime_dir(root,mode)
    folder.parent.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder.parent) as tmp:
        tmp=Path(tmp)
        stage=tmp/"stage"
        stage.mkdir()
        for name,size,digest in ASSETS[kind(mode)]:
            zip_path=tmp/name
            download(RELEASE+name,zip_path,size,digest,cancel,progress)
            with zipfile.ZipFile(zip_path) as z:
                for item in z.infolist():
                    if cancel.is_set():
                        raise InterruptedError("Instalación cancelada")
                    name=Path(item.filename.replace("\\","/")).name
                    if Path(name).suffix.lower() not in (".dll",".exe",".txt",".md"):
                        continue
                    if not name or ":" in name or item.file_size>2*1024**3:
                        raise ValueError("Archivo de motor inválido")
                    dest=stage/name
                    with z.open(item) as src:
                        if dest.exists():
                            if dest.suffix.lower() in (".txt",".md"):
                                continue
                            if hashlib.file_digest(src,"sha256").hexdigest()!=hash_file(dest):
                                raise ValueError("DLL duplicada incompatible: "+name)
                        else:
                            with dest.open("xb") as out:
                                shutil.copyfileobj(src,out)
        if not (stage/"audiocpp_cli.exe").is_file():
            raise ValueError("El paquete no contiene audiocpp_cli.exe")
        write_json(stage/"manifest.json",{p.name:hash_file(p) for p in stage.iterdir()})
        backup=tmp/"previous"
        if folder.exists():
            folder.rename(backup)
        try:
            stage.rename(folder)
        except Exception:
            if backup.exists():
                backup.rename(folder)
            raise
def run_cli(cli,args,cancel,log_path):
    with log_path.open("w",encoding="utf-8") as log:
        proc=subprocess.Popen([str(cli),*map(str,args)],cwd=cli.parent,stdout=log,stderr=log,creationflags=getattr(subprocess,"CREATE_NO_WINDOW",0))
        try:
            deadline=time.monotonic()+3600
            while proc.poll() is None:
                if cancel.wait(.2):
                    raise InterruptedError("Conversión cancelada")
                if time.monotonic()>deadline:
                    raise TimeoutError("El motor vocal superó el límite de ejecución")
            if proc.returncode:
                raise RuntimeError("Falló audio.cpp. Consulta "+str(log_path))
        finally:
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
def load_stereo(path):
    samples,rate,channels=read_pcm(path)
    return resample(samples,rate,channels,44100,2)
def mix_stems(instrumental,vocal):
    # Match length with at most 250 ms of codec padding; do not time-stretch.
    if abs(len(instrumental)-len(vocal))>22050:
        raise ValueError("La voz convertida no conserva la duración. No se mezclará automáticamente.")
    n=len(instrumental)
    peak=max((abs(int(instrumental[i])+(int(vocal[i]) if i<len(vocal) else 0)) for i in range(n)),default=1)
    gain=min(1.,32767/max(1,peak))
    return array.array("h",(round((int(instrumental[i])+(int(vocal[i]) if i<len(vocal) else 0))*gain) for i in range(n)))
def rms(samples,start=0,end=None):
    end=len(samples) if end is None else min(end,len(samples))
    return math.sqrt(sum(int(samples[i])**2 for i in range(start,end))/max(1,end-start))

def balance_vocals(original,converted):
    """Match active vocal loudness, preserving dynamics and avoiding amplification of silence."""
    if not original or not converted or abs(len(original)-len(converted))>8820:
        raise ValueError('Conversión vocal incompleta: duración inesperada.')
    n=len(original)
    block=44100 # half-second stereo windows
    source_levels=[rms(original,a,min(a+block,n)) for a in range(0,n,block)]
    target_levels=[rms(converted,a,min(a+block,n)) for a in range(0,n,block)]
    threshold=max(100,max(source_levels,default=0)*.1)
    active=[i for i,x in enumerate(source_levels) if x>=threshold]
    if not active:
        raise ValueError("No se detectó canto suficiente en la pista separada.")
    present=[i for i in active if target_levels[i]>=max(35,source_levels[i]*.05)]
    coverage=len(present)/len(active)
    if not present or coverage<.95:
        raise ValueError("Conversión vocal incompleta o casi silenciosa; se conserva la canción original.")
    source_rms=math.sqrt(sum(source_levels[i]**2 for i in present)/len(present))
    converted_rms=math.sqrt(sum(target_levels[i]**2 for i in present)/len(present))
    gain=min(4.,max(.25,1.4*source_rms/max(1,converted_rms)))
    peak=max(abs(min(converted)),abs(max(converted)),1)
    gain=min(gain,31000/peak)
    balanced=array.array("h",(round(x*gain) for x in converted))
    return balanced,dict(source_active_rms=source_rms,converted_active_rms=converted_rms,
                         gain_db=20*math.log10(gain),active_window_coverage=coverage,
                         warning="Posibles fragmentos vocales ausentes; escucha las pistas separadas." if coverage<1 else "")

def normalize_reference(source,destination,trim_db=0):
    """Level active speech without clipping; never recover absent signal by amplification."""
    samples,rate,channels=read_pcm(source,30.5)
    mono=resample(samples,rate,channels,48000,1)
    dc=sum(mono)/len(mono)
    values=[x-dc for x in mono]
    peak=max(abs(x) for x in values)
    levels=[math.sqrt(sum(x*x for x in values[a:a+9600])/max(1,len(values[a:a+9600])))
            for a in range(0,len(values),9600)]
    active=[x for x in levels if x>=max(20,max(levels,default=0)*.12)]
    if peak<50 or not active:
        raise ValueError("La referencia no contiene señal suficiente. Acércate al micrófono y vuelve a grabar.")
    level=math.sqrt(sum(x*x for x in active)/len(active))
    target=32768*10**((-20+float(trim_db))/20)
    gain=min(16.,target/max(1,level),32768*10**(-2/20)/peak)
    save_pcm(destination,array.array("h",(round(x*gain) for x in values)),48000,1)
    return dict(gain_db=20*math.log10(gain),peak_dbfs=20*math.log10(peak*gain/32768),
                active_rms_dbfs=20*math.log10(level*gain/32768),
                clipping_fraction=sum(abs(x)>=32760 for x in mono)/len(mono))

def denoise_reference(root,models,source,folder,cancel):
    cli=binary(root,"cpu") or binary(root,"gpu")
    if not cli or not model_ready(models,"denoise"):
        raise ValueError("Instala DeepFilterNet2 y audio.cpp desde Modelos.")
    prepared=Path(folder)/"denoise-input.wav"
    normalize_reference(source,prepared)
    output=Path(folder)/"denoised.wav"
    run_cli(cli,["--task","s2s","--family","builtin_audio_utils",
                 "--model",model_path(models,"denoise").parent,"--load-option","utility=deepfilternet2",
                 "--backend","cpu","--audio",prepared,"--out",output,"--out-format","pcm16"],cancel,Path(folder)/"denoise.log")
    clean,rate,channels=read_pcm(output,30.5)
    dry,_,_=read_pcm(prepared,30.5)
    clean=resample(clean,rate,channels,48000,1)
    if rms(clean)<max(20,rms(dry)*.025):
        raise ValueError("DeepFilterNet2 eliminó casi toda la señal incluso tras nivelarla. Escucha sin limpieza y comprueba el micrófono.")
    return output


def svc_windows(total,rate=44100):
    """Full coverage without exceeding the pinned Whisper 30 s context."""
    if total<rate:
        raise ValueError("La voz debe durar al menos un segundo.")
    width=22*rate
    overlap=2*rate
    start=0
    while start<total:
        end=min(total,start+width)
        yield start,end
        if end==total:
            break
        start=end-overlap

def svc_signal_stats(samples,rate,channels=1):
    """Conservative near-silence gate, not a singing or F0 detector."""
    block=max(1,round(rate*.020))*channels
    peak=max((abs(x) for x in samples),default=0)
    max_block_rms=max((rms(samples,i,i+block) for i in range(0,len(samples),block)),default=0.)
    return {"peak_pcm16":peak,"rms_pcm16":rms(samples),"max_20ms_rms_pcm16":max_block_rms,
            "near_silent":peak<=256 and max_block_rms<=32}

def convert_svc_chunks(cli,models,backend,source,reference,output,folder,cancel,stage,quality="Equilibrada",seed=None):
    """External overlap-add workaround; logs and intermediate WAVs remain local."""
    steps,guidance=SVC_QUALITY[quality]
    model_key=svc_model_key(quality)
    rate=44100
    source_pcm=load_stereo(source)
    windows=list(svc_windows(len(source_pcm)//2,rate))
    parts=Path(folder)/"svc-chunks"
    parts.mkdir(exist_ok=True)
    merged=array.array("h")
    report=[]
    ref_samples,ref_rate,ref_channels=read_pcm(reference,30.5)
    ref_stats=svc_signal_stats(ref_samples,ref_rate,ref_channels)
    write_json(parts/"reference-signal.json",ref_stats)
    if ref_stats["near_silent"]:
        raise ValueError("La referencia vocal está prácticamente en silencio. Escucha o vuelve a grabar el perfil.")
    for i,(a,b) in enumerate(windows):
        if cancel.is_set():
            raise InterruptedError("Conversión cancelada")
        stage(f"Convirtiendo voz · fragmento {i+1}/{len(windows)} · {100*i/len(windows):.0f}%")
        chunk=source_pcm[a*2:b*2]
        input_path=parts/f"{i:03d}-input.wav"
        target=parts/f"{i:03d}-output.wav"
        mono=resample(chunk,rate,2,rate,1)
        save_pcm(input_path,mono,rate,1)
        stats=svc_signal_stats(mono,rate)
        entry={"start_s":a/rate,"end_s":b/rate,"signal":stats,"status":"pending","steps":steps,"guidance":guidance,"model":model_key}
        report.append(entry)
        write_json(parts/"windows.json",report)
        log=parts/f"{i:03d}.log"
        if stats["near_silent"]:
            stage(f"Fragmento {i+1}/{len(windows)} sin voz detectable · conservando pausa")
            rendered=array.array("h",[0])*len(chunk)
            save_pcm(target,rendered,rate,2)
            log.write_text("Omitido: señal por debajo del umbral conservador de silencio. No se ejecutó Seed-VC.\n",encoding="utf-8")
            entry["status"]="skipped_near_silence"
        else:
            try:
                args=["--task","svc","--family","seed_vc","--model",model_path(models,model_key),
                      "--backend",backend,"--task-route","v1_svc","--audio",input_path,
                      "--voice-ref",reference,"--out",target,"--out-format","pcm16",
                      "--num-inference-steps",str(steps),"--request-option",f"inference_guidance_scale={guidance}","--request-option","f0_condition=true",
                      "--request-option","auto_f0_adjust=false"]
                if seed is not None:
                    args.extend(["--request-option",f"seed={seed+i}"])
                    entry["seed"]=seed+i
                run_cli(cli,args,cancel,log)
            except RuntimeError as exc:
                entry["status"]="failed"
                if log.is_file() and "requires voiced F0 values" in log.read_text(encoding="utf-8",errors="replace"):
                    entry["status"]="failed_f0"
                    write_json(parts/"windows.json",report)
                    raise RuntimeError(f"Seed-VC no detectó F0 en el fragmento {i+1} o la referencia vocal. "
                                       "Se conserva la canción original; escucha ambos WAV de diagnóstico. "
                                       "No se desactivó la afinación.") from exc
                write_json(parts/"windows.json",report)
                raise
            rendered=load_stereo(target)
            entry["status"]="converted"
        expected=(b-a)*2
        delta=len(rendered)-expected
        if abs(delta)>round(rate*.10)*2:
            raise ValueError(f"Fragmento {i+1}: duración incompatible ({delta/2/rate:.3f} s).")
        if delta<0:
            rendered.extend([0]*(-delta))
        rendered=rendered[:expected]
        shared=len(merged)-a*2
        if shared<0 or shared>len(rendered):
            raise RuntimeError("Ventanas vocales desalineadas.")
        for j in range(shared//2):
            w=.5-.5*math.cos(math.pi*j/max(1,shared//2-1))
            for c in range(2):
                k=2*j+c
                pos=a*2+k
                merged[pos]=round(merged[pos]*(1-w)+rendered[k]*w)
        merged.extend(rendered[shared:])
        entry["duration_delta_s"]=delta/2/rate
        write_json(parts/"windows.json",report)
    if len(merged)!=len(source_pcm):
        raise RuntimeError("La unión vocal no conserva la duración.")
    save_pcm(output,merged,rate,2)
    stage("Conversión vocal · 100%")
    write_json(parts/"windows.json",report)
    return report

def convert(root,models,runs,source,reference,profile,mode,cancel,stage,request=None,title=None,quality_mode="Equilibrada",separator="demucs",overlap=4,engine="seed"):
    from . import rvc_engine
    if separator not in SEPARATORS.values() or overlap not in (1,2,4) or engine not in ("seed","rvc"):
        raise ValueError("Motor o separador inválido.")
    if not profile.get("authorized") or hash_file(reference)!=profile["sha256"]:
        raise ValueError("Referencia vocal no autorizada o modificada.")
    cli=binary(root,mode)
    if cancel.is_set():
        raise InterruptedError("Conversión cancelada")
    if not cli or not model_ready(models,separator) or not (rvc_engine.ready(models) if engine=="rvc" else model_ready(models,svc_model_key(quality_mode))):
        raise ValueError("Instala los componentes de conversión vocal en Modelos.")
    started=time.perf_counter()
    runs=Path(runs)
    runs.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix=".voice-pending-",dir=runs))
    final=runs/uuid.uuid4().hex
    backend="cpu" if mode=="cpu" else "cuda"
    try:
        stage("Preparando audio")
        source_pcm=load_stereo(source)
        seconds=len(source_pcm)/88200
        if seconds>300:
            raise ValueError("Máximo 5 minutos por canción.")
        mixture=folder/"input.wav"
        save_pcm(mixture,source_pcm,44100,2)
        del source_pcm
        stems=folder/"stems"
        stems.mkdir()
        stage("Separando voz e instrumental")
        args=["--task","sep","--family","bs_roformer" if separator=="roformer" else "htdemucs","--model",model_path(models,separator),"--backend",backend,"--audio",mixture,"--out-dir",stems,"--out-format","pcm16"]
        if separator=="roformer":
            args.extend(["--session-option",f"bs_roformer.num_overlap={overlap}"])
        split_started=time.perf_counter()
        run_cli(cli,args,cancel,folder/"voice-separation.log")
        split_seconds=time.perf_counter()-split_started
        if cancel.is_set():
            raise InterruptedError("Conversión cancelada")
        def stem(name):
            found=[p for p in stems.rglob("*.wav") if p.stem.lower()==name]
            if len(found)!=1:
                raise ValueError("No se encontró una pista "+name+" única en la salida del separador.")
            return found[0]
        vocal=stem("vocals")
        vocal_pcm,_,_=read_pcm(vocal)
        if max(abs(min(vocal_pcm)),abs(max(vocal_pcm)))<100:
            raise ValueError("No se detectó una pista vocal con nivel suficiente para convertir.")
        del vocal_pcm
        if separator=="roformer":
            instrumental=load_stereo(stem("instrumental"))
        else:
            accum=array.array("i",load_stereo(stem("drums")))
            for name in ("bass","other"):
                data=load_stereo(stem(name))
                if len(data)!=len(accum):
                    raise ValueError("Duración de pistas inconsistente.")
                for i,x in enumerate(data):
                    accum[i]+=x
            peak=max(1,max(abs(min(accum)),abs(max(accum))))
            gain=min(1.,32767/peak)
            instrumental=array.array("h",(round(x*gain) for x in accum))
            del accum,data
        save_pcm(folder/"instrumental.wav",instrumental,44100,2)
        if cancel.is_set():
            raise InterruptedError("Conversión cancelada")
        conversion_started=time.perf_counter()
        converted=folder/"converted.wav"
        ref_level=None
        if engine=="rvc":
            windows=rvc_engine.convert_vocal(cli,models,backend,vocal,reference,profile,converted,folder,cancel,stage)
        else:
            stage("Preparando referencia vocal")
            ref_level=normalize_reference(reference,folder/"reference-leveled.wav")
            windows=convert_svc_chunks(cli,models,backend,vocal,folder/"reference-leveled.wav",converted,folder,cancel,stage,quality_mode)
        conversion_seconds=time.perf_counter()-conversion_started
        stage("Mezclando pistas")
        new_voice=load_stereo(converted)
        original_voice=load_stereo(vocal)
        balanced,quality=balance_vocals(original_voice,new_voice)
        del original_voice,new_voice
        save_pcm(folder/"vocals-balanced.wav",balanced,44100,2)
        result=mix_stems(instrumental,balanced)
        save_pcm(folder/"song.wav",result,44100,2)
        if cancel.is_set():
            raise InterruptedError("Conversión cancelada")
        metrics=dict(version=final.name,actual_seconds=len(result)/88200,seconds=seconds,total_s=time.perf_counter()-started,separation_s=split_seconds,conversion_s=conversion_seconds)
        write_json(folder/"version.json",dict(request=request or {"caption":"Conversión vocal","lyrics":""},metrics=metrics,
                  ai_generated=True,wav_sha256=hash_file(folder/"song.wav"),
                  editing=dict(mode="voice_conversion",source_sha256=hash_file(source),voice_profile_id=profile["id"],
                               voice_reference_sha256=profile["sha256"],reference_authorized=True,engine=TAG,
                               instrumental_sha256=hash_file(folder/"instrumental.wav"),separated_instrumental=True,
                               voice_quality=quality,reference_level=ref_level,vocal_engine=engine,separator=separator,overlap=overlap,inference_steps=SVC_QUALITY[quality_mode][0] if engine=="seed" else None,guidance=SVC_QUALITY[quality_mode][1] if engine=="seed" else None,svc_quality=quality_mode if engine=="seed" else None,svc_model=svc_model_key(quality_mode) if engine=="seed" else "rvc",svc_windows=windows)))
        write_json(folder/"display.json",{"title":(title or Path(source).stem)+" · "+profile["name"]})
        mixture.unlink()
        folder.rename(final)
        return dict(metrics,voice_warning=quality["warning"])
    except InterruptedError:
        raise
    except Exception as exc:
        diagnostics=runs/".voice-diagnostics"
        diagnostics.mkdir(exist_ok=True)
        failed=diagnostics/final.name
        write_json(folder/"failure.json",{"error":str(exc),"source":str(source),"profile_id":profile.get("id")})
        folder.rename(failed)
        raise RuntimeError(str(exc)+" · Pistas de diagnóstico locales: "+str(failed)) from exc
    finally:
        if folder.exists():
            shutil.rmtree(folder)


def speak(root,models,reference,profile,mode,text,language,cancel):
    """Clone spoken text from an authorized local reference, not an SVS model."""
    text=text.strip()
    if not 1<=len(text)<=400:
        raise ValueError("Escribe una frase de hasta 400 caracteres.")
    if language not in ("es","en","pt","fr","it","de","ja","zh","ko","ru"):
        raise ValueError("Idioma TTS no admitido.")
    if not profile.get("authorized") or hash_file(reference)!=profile["sha256"]:
        raise ValueError("La referencia no es válida o autorizada.")
    cli=binary(root,mode)
    if not cli or not model_ready(models,"tts"):
        raise ValueError("Instala Qwen3-TTS y audio.cpp desde Modelos.")
    if cancel.is_set():
        raise InterruptedError("Síntesis cancelada")
    target=Path(reference).parent
    if target.name!=profile["id"]:
        raise ValueError("Perfil inválido.")
    folder=Path(tempfile.mkdtemp(prefix=".speech-",dir=target))
    try:
        output=folder/"preview.wav"
        args=["--task","clon","--family","qwen3_tts","--model",model_path(models,"tts"),
              "--backend","cpu" if mode=="cpu" else "cuda","--text",text,"--language",language,
              "--voice-ref",reference,"--out",output,"--out-format","pcm16","--max-tokens","1024"]
        transcript=profile.get("transcript","").strip()
        if transcript:
            args.extend(["--reference-text",transcript])
        else:
            args.extend(["--request-option","x_vector_only_mode=true"])
        # Temporary log avoids retaining the input phrase in a permanent log.
        run_cli(cli,args,cancel,folder/"speech.log")
        with wave.open(str(output),"rb") as f:
            if f.getsampwidth()!=2 or f.getnchannels() not in (1,2) or not 0.15<=f.getnframes()/f.getframerate()<=120:
                raise ValueError("La síntesis no devolvió un WAV válido.")
            if len(f.readframes(f.getnframes()))!=f.getnframes()*f.getnchannels()*2:
                raise ValueError("Audio de prueba incompleto.")
        if cancel.is_set():
            raise InterruptedError("Síntesis cancelada")
        return save_phrase(target,output,text,language)
    finally:
        shutil.rmtree(folder)


def isolate_reference(root,models,mode,source,folder,cancel):
    cli=binary(root,mode)
    if not cli or not model_ready(models,"demucs"):
        raise ValueError("Instala HTDemucs desde Modelos para extraer la voz.")
    stems=Path(folder)/"reference-stems"
    stems.mkdir()
    run_cli(cli,["--task","sep","--family","htdemucs","--model",model_path(models,"demucs"),
                 "--backend","cpu" if mode=="cpu" else "cuda","--audio",source,
                 "--out-dir",stems,"--out-format","pcm16"],cancel,Path(folder)/"separation.log")
    matches=[p for p in stems.rglob("*.wav") if p.stem.lower()=="vocals"]
    if len(matches)!=1:
        raise ValueError("No se encontró una pista vocal única.")
    return matches[0]


def instrumental_residual(original,voice):
    """Subtract estimated vocal from original. May retain vocal leakage; not a better separator."""
    if len(original)!=len(voice):
        raise ValueError("La pista vocal no coincide en duración con el original.")
    residual=array.array("i",(int(x)-int(y) for x,y in zip(original,voice)))
    gain=min(1.,32767/max(1,max(abs(min(residual)),abs(max(residual)))))
    return array.array("h",(round(x*gain) for x in residual))

def extract_stem(root,models,mode,source,destination,kind,cancel,method="stems",separator="demucs",overlap=4):
    if kind not in ("vocals","instrumental"):
        raise ValueError("Pista desconocida.")
    cli=binary(root,mode)
    if separator not in SEPARATORS.values() or overlap not in (1,2,4):
        raise ValueError("Separador o solapamiento no válido.")
    if not cli or not model_ready(models,separator):
        raise ValueError("Instala el separador seleccionado en Modelos.")
    with tempfile.TemporaryDirectory(prefix="noel-stems-") as tmp:
        tmp=Path(tmp)
        mixture=tmp/"mixture.wav"
        save_pcm(mixture,load_stereo(source),44100,2)
        stems=tmp/"stems"
        stems.mkdir()
        args=["--task","sep","--family","bs_roformer" if separator=="roformer" else "htdemucs","--model",model_path(models,separator),
              "--backend","cpu" if mode=="cpu" else "cuda","--audio",mixture,"--out-dir",stems,"--out-format","pcm16"]
        if separator=="roformer":
            args.extend(["--session-option",f"bs_roformer.num_overlap={overlap}"])
        run_cli(cli,args,cancel,Path(root)/"voice-separation.log")
        def stem(name):
            found=[p for p in stems.rglob("*.wav") if p.stem.lower()==name]
            if len(found)!=1:
                raise ValueError("No se encontró la pista "+name)
            return found[0]
        if cancel.is_set():
            raise InterruptedError("Extracción cancelada")
        if kind=="vocals":
            result=load_stereo(stem("vocals"))
        elif separator=="roformer" and method!="residual":
            result=load_stereo(stem("instrumental"))
        elif method=="residual":
            result=instrumental_residual(load_stereo(mixture),load_stereo(stem("vocals")))
        else:
            result=array.array("i",load_stereo(stem("drums")))
            for name in ("bass","other"):
                other=load_stereo(stem(name))
                if len(other)!=len(result):
                    raise ValueError("Duraciones de pistas inconsistentes.")
                for i,x in enumerate(other):
                    result[i]+=x
            gain=min(1.,32767/max(1,max(abs(min(result)),abs(max(result)))))
            result=array.array("h",(round(x*gain) for x in result))
        if cancel.is_set():
            raise InterruptedError("Extracción cancelada")
        destination=Path(destination)
        with destination.open("xb") as stream:
            try:
                with wave.open(stream,"wb") as f:
                    f.setparams((2,2,44100,0,"NONE","not compressed"))
                    f.writeframes(result.tobytes())
            except Exception:
                stream.close()
                destination.unlink(missing_ok=True)
                raise
        return destination


def interval_frames(start,end,rate,total):
    if not (math.isfinite(start) and math.isfinite(end)):
        raise ValueError("Intervalo inválido.")
    a,b=round(start*rate),round(end*rate)
    if not 0<=a<b<=total or b-a<rate:
        raise ValueError("Selecciona un intervalo válido de al menos un segundo.")
    return a,b

def replace_vocal_pcm(source,old_voice,new_voice,rate,channels,start,end):
    """Replace estimated voice only inside the range. Preserve original PCM elsewhere.
    Both voices are already in source format and new_voice is the interval only."""
    a,b=interval_frames(start,end,rate,len(source)//channels)
    n=(b-a)*channels
    if len(old_voice)<b*channels or abs(len(new_voice)-n)>round(rate*.25)*channels:
        raise ValueError("La conversión no conserva la duración del fragmento.")
    if len(new_voice)<n:
        new_voice=array.array("h",new_voice)
        new_voice.extend([0]*(n-len(new_voice)))
    output=array.array("h",source)
    fade=max(1,min(round(rate*.04),(b-a)//2))
    # Original minus separated voice gives a fixed residual; limit the added vocal
    # instead of normalizing the whole song. Fade only INSIDE selected boundaries.
    clipped=0
    for f in range(b-a):
        weight=min(1.,f/fade,(b-a-1-f)/fade)
        for c in range(channels):
            i=(a+f)*channels+c
            j=f*channels+c
            value=round(source[i]+weight*(int(new_voice[j])-int(old_voice[i])))
            if value>32767 or value<-32768:
                clipped+=1
            output[i]=max(-32768,min(32767,value))
    if clipped>n*.005:
        raise ValueError("La mezcla del fragmento saturaría demasiado. No se guardó.")
    return output,dict(clipped_samples=clipped,pcm_outside_exact=True,fade_ms=1000*fade/rate)

def convert_interval(root,models,runs,source,reference,profile,mode,cancel,stage,start,end,request=None,quality_mode="Equilibrada",separator="demucs",overlap=4,engine="seed"):
    from . import rvc_engine
    if separator not in SEPARATORS.values() or overlap not in (1,2,4) or engine not in ("seed","rvc"):
        raise ValueError("Motor o separador inválido.")
    cli=binary(root,mode)
    if not cli or not model_ready(models,separator) or not (rvc_engine.ready(models) if engine=="rvc" else model_ready(models,svc_model_key(quality_mode))):
        raise ValueError("Instala HTDemucs y Seed-VC en Modelos.")
    if not profile.get("authorized") or hash_file(reference)!=profile["sha256"]:
        raise ValueError("Referencia vocal no autorizada o modificada.")
    original,rate,channels=read_pcm(source)
    a,b=interval_frames(start,end,rate,len(original)//channels)
    runs=Path(runs)
    runs.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".interval-",dir=runs) as tmp:
        tmp=Path(tmp)
        vocal=tmp/"original-vocal.wav"
        stage("Separando la voz original")
        extract_stem(root,models,mode,source,vocal,"vocals",cancel,separator=separator,overlap=overlap)
        pcm,sr,ch=read_pcm(vocal)
        old=resample(pcm,sr,ch,rate,channels)
        del pcm
        if len(old)<b*channels:
            raise ValueError("La pista vocal separada no cubre el intervalo.")
        clip=old[a*channels:b*channels]
        clip_path=tmp/"clip.wav"
        save_pcm(clip_path,resample(clip,rate,channels,44100,2),44100,2)
        converted=tmp/"converted.wav"
        stage("Convirtiendo únicamente el fragmento")
        if engine=="rvc":
            windows=rvc_engine.convert_vocal(cli,models,"cpu" if mode=="cpu" else "cuda",clip_path,reference,profile,converted,tmp,cancel,stage)
        else:
            ref=tmp/"reference.wav"
            normalize_reference(reference,ref)
            windows=convert_svc_chunks(cli,models,"cpu" if mode=="cpu" else "cuda",clip_path,ref,converted,tmp,cancel,stage,quality_mode)
        balanced,quality=balance_vocals(load_stereo(clip_path),load_stereo(converted))
        replacement=resample(balanced,44100,2,rate,channels)
        mixed,report=replace_vocal_pcm(original,old,replacement,rate,channels,start,end)
        if cancel.is_set():
            raise InterruptedError("Conversión cancelada.")
        return save_interval_version(runs,source,mixed,rate,channels,start,end,
             dict(mode="voice_interval",profile_id=profile["id"],voice_quality=quality,vocal_engine=engine,separator=separator,svc_windows=windows,**report),
             request,Path(source).stem+" · "+profile["name"]+" · Fragmento")

def save_interval_version(runs,source,pcm,rate,channels,start,end,editing,request,title):
    runs=Path(runs)
    runs.mkdir(parents=True,exist_ok=True)
    folder=Path(tempfile.mkdtemp(prefix=".pending-",dir=runs))
    final=runs/uuid.uuid4().hex
    try:
        save_pcm(folder/"song.wav",pcm,rate,channels)
        metrics=dict(version=final.name,seconds=len(pcm)/rate/channels,actual_seconds=len(pcm)/rate/channels)
        write_json(folder/"version.json",dict(request=request or {"caption":"Edición vocal","lyrics":""},
            metrics=metrics,ai_generated=True,wav_sha256=hash_file(folder/"song.wav"),
            editing=dict(editing,start=start,end=end,source_sha256=hash_file(source),reference_authorized=True)))
        write_json(folder/"display.json",{"title":title})
        folder.rename(final)
        return metrics
    finally:
        if folder.exists():
            shutil.rmtree(folder)

def group_aligned_words(words,offset,duration,rate=16000):
    """Map sample spans to absolute seconds; group by pauses, punctuation and duration."""
    if not isinstance(words,list) or not words:
        raise ValueError("El alineador no devolvió palabras.")
    groups=[]
    current=[]
    previous_end=offset
    for word in words:
        a,b=word["start_sample"],word["end_sample"]
        text=word["word"].strip()
        if not text:
            continue
        if not isinstance(a,int) or not isinstance(b,int) or not 0<=a<b<=round(duration*rate):
            raise ValueError("El alineador devolvió marcas fuera del fragmento.")
        start,end=offset+a/rate,offset+b/rate
        if start<previous_end-1e-6:
            raise ValueError("El alineador devolvió palabras superpuestas.")
        if current and (start-previous_end>=.55 or len(current)>=10 or end-current[0]["start"]>7 or current[-1]["text"].endswith((".","!","?",";"))):
            groups.append(dict(start=current[0]["start"],end=current[-1]["end"],text=" ".join(x["text"] for x in current),aligned=True,words=current))
            current=[]
        current.append(dict(start=start,end=end,text=text))
        previous_end=end
    if current:
        groups.append(dict(start=current[0]["start"],end=current[-1]["end"],text=" ".join(x["text"] for x in current),aligned=True,words=current))
    if not groups:
        raise ValueError("No hay frases alineadas.")
    return groups

def transcribe_lyrics(root,models,mode,source,language,cancel,stage,precise=False):
    """Fast 10 s blocks or sequential ASR + forced alignment on matching audio."""
    cli=binary(root,mode)
    keys=("demucs","asr","aligner") if precise else ("demucs","asr")
    if not cli or not all(model_ready(models,k) for k in keys):
        raise ValueError("Instala los modelos de reconocimiento seleccionados en Modelos.")
    if precise and (not language or language=="auto"):
        raise ValueError("Selecciona el idioma de la letra para alinearla.")
    with tempfile.TemporaryDirectory(prefix="noel-asr-") as tmp:
        tmp=Path(tmp)
        vocal=tmp/"vocals.wav"
        stage("Separando voz para reconocer letra")
        extract_stem(root,models,mode,source,vocal,"vocals",cancel)
        pcm,rate,ch=read_pcm(vocal)
        mono=resample(pcm,rate,ch,16000,1)
        results=[]
        block=10*16000
        for a in range(0,len(mono),block):
            stage(f"Reconocimiento por bloques · {100*a/len(mono):.0f}%")
            if cancel.is_set():
                raise InterruptedError("Reconocimiento cancelado")
            b=min(a+block,len(mono))
            chunk=mono[a:b]
            # Omit almost silent blocks; this does not establish speech presence.
            if rms(chunk)<35:
                continue
            if len(chunk)<16000:
                chunk.extend([0]*(16000-len(chunk)))
            wav=tmp/"chunk.wav"
            txt=tmp/"transcript.txt"
            txt.unlink(missing_ok=True)
            save_pcm(wav,chunk,16000,1)
            stage(f"Reconociendo letra: {a/16000:.0f}–{b/16000:.0f} s · {100*a/len(mono):.0f}%")
            args=["--task","asr","--family","qwen3_asr","--model",model_path(models,"asr"),
                  "--backend","cpu" if mode=="cpu" else "cuda","--audio",wav,"--text","","--text-out",txt]
            if language and language!="auto":
                args.extend(["--language",language])
            run_cli(cli,args,cancel,Path(root)/"lyrics-asr.log")
            if not txt.is_file():
                raise RuntimeError("El motor ASR no devolvió texto.")
            text=txt.read_text("utf-8").strip()
            if text and precise:
                words_path=tmp/"words.json"
                words_path.unlink(missing_ok=True)
                stage(f"Alineando palabras: {a/16000:.0f}–{b/16000:.0f} s · {100*a/len(mono):.0f}%")
                run_cli(cli,["--task","align","--family","qwen3_forced_aligner","--model",model_path(models,"aligner"),
                             "--backend","cpu" if mode=="cpu" else "cuda","--audio",wav,"--text",text,"--language",language,
                             "--words-out",words_path,"--request-option","clamp_timestamps_to_audio=true"],cancel,Path(root)/"lyrics-aligner.log")
                words=json.loads(words_path.read_text("utf-8"))
                results.extend(group_aligned_words(words,a/16000,(b-a)/16000))
            elif text:
                results.append(dict(start=a/16000,end=b/16000,text=text))
        stage("Reconocimiento por bloques · 100%")
        if not results:
            raise ValueError("No se reconoció letra. Comprueba la pista vocal.")
        return results

def remix_edited_vocal(root,models,runs,source,generated,mode,cancel,stage,start,end,request=None):
    """Experimental: keep original residual backing; use vocal from ACE-Step edit.
    Does not claim exact singer, melody, or clean instrumental separation."""
    original,rate,channels=read_pcm(source)
    a,b=interval_frames(start,end,rate,len(original)//channels)
    with tempfile.TemporaryDirectory(prefix="noel-revoice-") as tmp:
        tmp=Path(tmp)
        old_path,new_path=tmp/"old.wav",tmp/"new.wav"
        stage("Separando voz original")
        extract_stem(root,models,mode,source,old_path,"vocals",cancel)
        stage("Separando la voz generada por ACE-Step")
        extract_stem(root,models,mode,generated,new_path,"vocals",cancel)
        old,sr,ch=read_pcm(old_path)
        old=resample(old,sr,ch,rate,channels)
        new,sr,ch=read_pcm(new_path)
        new=resample(new,sr,ch,rate,channels)
        if len(new)<b*channels or len(old)<b*channels:
            raise ValueError("Las pistas no cubren el intervalo.")
        stage("Recomponiendo con el acompañamiento original estimado")
        # Only accept a replacement with plausible signal and duration.
        clip=new[a*channels:b*channels]
        balanced,quality=balance_vocals(resample(old[a*channels:b*channels],rate,channels,44100,2),
                                      resample(clip,rate,channels,44100,2))
        output,report=replace_vocal_pcm(original,old,resample(balanced,44100,2,rate,channels),rate,channels,start,end)
        if cancel.is_set():
            raise InterruptedError("Edición cancelada")
        return save_interval_version(runs,source,output,rate,channels,start,end,
            dict(mode="lyrics_residual_experimental",voice_quality=quality,**report),
            request,Path(source).stem+" · Letra experimental")
