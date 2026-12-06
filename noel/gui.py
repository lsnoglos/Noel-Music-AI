"""Windows desktop studio. Network and engine operations run outside Tk's event loop."""
import json
import secrets
from contextlib import contextmanager
import os
import queue
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
import tempfile
import wave
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk

from .__main__ import ROOT, RUNTIME
from .diagnostics import PeakMonitor, snapshot
from .player import Player, envelope, spectrum
from .engine import Engine
from .distribution import available, binary_path, install_engine
from .models import (MODELS, OPTIONAL, catalog, matches, MUSIC, LYRIC_MODELS, DEVICES,
                     model_path, required_music, device_warning, transfer_model, TEXT_BASES)
from . import text_engine
from .presets import (VOICES, MOODS, AMBIENCES, STRUCTURES, LANGUAGES, INSTRUMENTS, SECTIONS,
                      INTENTIONS, COMPLEXITIES, caption as build_caption, lyric_prompt, vocal_lyrics)
from .audio_export import export_audio
from .creative_ui import ScrollFrame, tooltip, gradient, PianoLoader, instrument_icon
from .hardware import recommend, operation_warning
from .creative_ui import center_dialog, draw_play_state
from .ui_theme import create_style
from .studio import render, write_json
from . import editor, voice_profiles, voice_engine, rvc_engine


class Studio:
    def __init__(self, window):
        self.player = Player()
        self.w = window
        window.title("Noel Music AI")
        window.geometry(f"{min(1380,window.winfo_screenwidth()-40)}x{min(1000,window.winfo_screenheight()-100)}")
        window.minsize(900, 650)
        self.events = queue.Queue()
        self.cancel = threading.Event()
        self.busy = self.closing = False
        self.proc = None
        self.playing_file = None
        self.voice_root=RUNTIME/"voices"
        self.voice_profiles={}
        self.recording=voice_profiles.Recorder()
        self.voice_record_timer=None
        self.voice_temp=None
        self.verified = {}
        self.new_version = None
        self.song_data = []
        self.card_views = {}
        self.card_playing = None
        self.model_buttons = {}
        self.model_save_buttons = {}
        self.composing = False
        self.hardware = None
        self.advice_seen = set()
        self.pending_hardware_action = None
        RUNTIME.mkdir(exist_ok=True)
        self.config = RUNTIME / "studio.json"
        self.paths = json.loads(self.config.read_text("utf-8")) if self.config.exists() else {}
        self.device_mode = self.paths.get("device", "gpu")
        if self.device_mode not in DEVICES:
            self.device_mode = "gpu"
        self.music_default = self.paths.get("music_model", "dit")
        if self.music_default not in MUSIC:
            self.music_default = "dit"
        self.lyrics_default = self.paths.get("lyrics_model", "lm")
        if self.lyrics_default not in LYRIC_MODELS:
            self.lyrics_default = "lm"
        self.vocal_engine=self.paths.get("vocal_engine","seed")
        if self.vocal_engine not in ("seed","rvc"):
            self.vocal_engine="seed"
        self.creation_separator=self.paths.get("creation_separator","demucs")
        if self.creation_separator not in voice_engine.SEPARATORS.values():
            self.creation_separator="demucs"
        self.svc_quality=self.paths.get("svc_quality","Equilibrada")
        if self.svc_quality not in voice_engine.SVC_QUALITY:
            self.svc_quality="Equilibrada"
        self.editor_default=self.paths.get("editor_model",self.music_default)
        if self.editor_default not in MUSIC:
            self.editor_default=self.music_default
        self.models = Path(self.paths.get("models", RUNTIME / "models"))
        self.runs = Path(self.paths.get("runs", ROOT / "runs"))
        self.status = tk.StringVar(value="Preparado")
        self.style, self.modern = create_style(window, ROOT, RUNTIME)
        self.theme("Oscuro")
        # Grid reserves the footer independently of the central content's requested size.
        window.columnconfigure(0, weight=1)
        window.rowconfigure(0, weight=1, minsize=0)
        window.rowconfigure(1, weight=0)
        window.rowconfigure(2, weight=0)
        body = ttk.Frame(window, padding=12)
        body.grid(row=0, column=0, sticky="nsew")
        body.pack_propagate(False)
        sidebar = ttk.Frame(body, padding=(8, 8, 16, 8), style="Nav.TFrame")
        sidebar.pack(side="left", fill="y")
        ttk.Label(sidebar, text="♫  Noel Music AI", font=("Segoe UI", 18, "bold"), style="Nav.TLabel").pack(pady=(10, 24))
        ttk.Label(sidebar, text="ESTUDIO LOCAL", font=("Segoe UI", 9), style="Nav.TLabel").pack(anchor="w", pady=(0, 10))
        content = ttk.Frame(body)
        content.pack(side="left", fill="both", expand=True)
        content.columnconfigure(0, weight=1)
        content.rowconfigure(0, weight=1)
        self.panels = {name: ttk.Frame(content, padding=12) for name in ("Inicio", "Crear música", "Editor musical", "Extraer pista", "Extraer voz", "Voces", "Modelos", "Configuración")}
        self.nav_buttons = {}
        for name, panel in self.panels.items():
            panel.grid(row=0, column=0, sticky="nsew")
            b = ttk.Button(sidebar, text=name, style="Nav.TButton", command=lambda n=name: self.show_page(n))
            b.pack(fill="x", pady=4)
            self.nav_buttons[name] = b
        home, create, edit_panel, extract_panel, vocal_panel, voices_panel, setup, settings = self.panels.values()
        hero = tk.Canvas(home, height=94, highlightthickness=0)
        hero.pack(fill="x", pady=(0, 8))
        hero.bind("<Configure>", lambda e: gradient(hero, e.width, e.height, "#d60980", "#136fa3",
                                                     "Tu música, tu imaginación", "Cada canción comienza con una idea."))
        self.home_notice = ttk.Button(home, text="Configurar componentes faltantes", command=lambda: self.show_page("Modelos"))
        self.home_notice.pack(anchor="w", pady=4)
        ttk.Label(home, text="Tus creaciones", font=("Segoe UI", 19, "bold")).pack(anchor="w", pady=8)
        self.home_filter = tk.BooleanVar(value=False)
        self.home_hidden = tk.BooleanVar(value=False)
        filters=ttk.Frame(home)
        filters.pack(fill="x")
        ttk.Checkbutton(filters,text="Solo favoritas",variable=self.home_filter,command=self.draw_cards).pack(side="left")
        ttk.Checkbutton(filters,text="Ver ocultas",variable=self.home_hidden,command=self.draw_cards).pack(side="left",padx=12)
        self.home_scroll = ScrollFrame(home)
        self.home_scroll.pack(fill="both", expand=True)
        self.home_cards = self.home_scroll.inner
        self.card_columns = 2
        self.home_scroll.canvas.bind("<Configure>", self.resize_cards, add="+")
        self.home_history = tk.Listbox(home, exportselection=False)  # internal selection, not a visible list

        ttk.Label(create, text="Crear música", font=("Segoe UI", 22, "bold")).pack(anchor="w")
        split = ttk.Frame(create)
        split.pack(fill="both", expand=True, pady=8)
        split.columnconfigure(0, weight=1, uniform="studio")
        split.columnconfigure(1, weight=1, uniform="studio")
        split.rowconfigure(0, weight=1)
        create_left=ttk.Frame(split)
        create_left.grid(row=0,column=0,sticky="nsew",padx=(0,8))
        create_left.columnconfigure(0,weight=1)
        create_left.rowconfigure(0,weight=1)
        form_scroll = self.form_scroll = ScrollFrame(create_left,auto_hide=True)
        form_scroll.grid(row=0,column=0,sticky="nsew")
        form = form_scroll.inner
        self.create_controls=ttk.Frame(create_left,padding=(3,3))
        self.create_controls.grid(row=1,column=0,sticky="ew")
        workspace = self.workspace = ttk.Frame(split, padding=(8, 0))
        workspace.grid(row=0, column=1, sticky="nsew")
        workspace.pack_propagate(False)
        instrument_row = ttk.Frame(workspace)
        instrument_row.pack(fill="x")
        self.instrument_label = ttk.Label(instrument_row, text="Instrumentos",style="Field.TLabel",font=("Segoe UI",15,"bold"))
        self.instrument_label.pack(side="left")
        self.help(instrument_row, "Automático deja elegir al motor; Manual usa tus preferencias de instrumentos. La IA puede desviarse.")
        mode_row=ttk.Frame(workspace)
        mode_row.pack(fill="x",pady=(2,2))
        self.instrument_mode=tk.StringVar(value="auto")
        for value,label in (("auto","Automático"),("manual","Manual")):
            ttk.Radiobutton(mode_row,text=label,value=value,variable=self.instrument_mode,command=self.update_instrument_mode).pack(side="left",padx=3)
        self.instrument_panel = ttk.Frame(workspace)
        self.instrument_panel.pack(fill="x",pady=(5,10))
        for column in range(3):
            self.instrument_panel.columnconfigure(column,weight=1)
        self.instrument_vars={}
        self.instrument_checks={}
        self.instrument_icons=[]
        # Short labels fit the right-hand studio; tooltip keeps the complete instrument name.
        aliases={"Guitarra acústica":"G. acúst.","Guitarra eléctrica":"G. eléct.","Violonchelo":"Chelo",
                 "Sintetizador":"Sintetiz.","Acordeón":"Acordeón"}
        for i,name in enumerate(INSTRUMENTS):
            var=tk.BooleanVar(value=False)
            self.instrument_vars[name]=var
            pic=instrument_icon(name,self.w)
            self.instrument_icons.append(pic)
            kwargs={"image":pic,"compound":"left"} if pic else {}
            check=ttk.Checkbutton(self.instrument_panel,text=aliases.get(name,name),variable=var,
                                  command=self.update_instrument_label,style="Instrument.TCheckbutton",**kwargs)
            check.grid(row=i//3,column=i%3,sticky="w",padx=2,pady=3)
            self.instrument_checks[name]=check
            tooltip(check,name,delay=800)
        self.update_instrument_mode()
        self.results_container = ttk.Frame(workspace)
        self.results_container.pack(fill="both",expand=True)
        results = ttk.Frame(self.results_container)
        results.pack(fill="both", expand=True)
        self.results = results
        self.title = ttk.Entry(form)
        self.field_label(form, "Título", "Nombre visible en tu biblioteca.")
        self.title.pack(fill="x")
        self.genres = json.loads(Path(__file__).with_name("genres.json").read_text("utf-8"))
        options = ttk.Frame(form)
        options.pack(fill="x", pady=6)
        options.columnconfigure(0, weight=1)
        options.columnconfigure(1, weight=1)
        left, right = ttk.Frame(options), ttk.Frame(options)
        left.grid(row=0, column=0, sticky="ew", padx=(0, 6))
        right.grid(row=0, column=1, sticky="ew", padx=(6, 0))
        self.genre = self.combo(left, "Género", list(self.genres), "Estilo rítmico y musical principal. La voz, emoción y ambiente son preferencias independientes, no géneros sustitutos.")
        self.voice = self.combo(right, "Voz", [v for v in VOICES if v != "Instrumental"], "Timbre y registro del cantante, independiente del género. Los tipos de voz de ACE-Step son indicaciones aproximadas; los perfiles guardados aplican conversión vocal.")
        self.mood = self.combo(left, "Emoción", list(MOODS), "Cómo se interpreta la música: energía, expresión, intensidad y carácter. No define el lugar ni cambia el género.")
        self.setting = self.combo(right, "Ambiente / sonido", list(AMBIENCES), "Espacio y producción: Iglesia = reverberación amplia, Bar nocturno = espacio íntimo, Orquestal = acústica amplia de sala. No cambia el género ni agrega una orquesta obligatoriamente.")
        self.instrumental = tk.BooleanVar(value=False)
        voice_row = ttk.Frame(form)
        voice_row.pack(fill="x",pady=3)
        voice_row.columnconfigure(0,weight=1,uniform="language")
        voice_row.columnconfigure(1,weight=1,uniform="language")
        instrumental_cell=ttk.Frame(voice_row)
        instrumental_cell.grid(row=0,column=0,sticky="sw",padx=(0,4))
        ttk.Checkbutton(instrumental_cell,text="Instrumental, sin voz",variable=self.instrumental,command=self.toggle_instrumental).pack(anchor="w")
        language_cell=ttk.Frame(voice_row)
        language_cell.grid(row=0,column=1,sticky="ew",padx=(4,0))
        self.language = self.combo(language_cell, "Idioma", list(LANGUAGES), "Idioma de las palabras cantadas.")
        self.field_label(form, "Estilo musical", "Detalles adicionales: instrumentos, ritmo, timbre o producción. Puedes dejarlo vacío.")
        self.prompt = ttk.Entry(form)
        self.prompt.pack(fill="x")
        ttk.Button(form,text="ⓘ Ver instrucciones musicales",command=self.show_music_brief).pack(anchor="w",pady=(2,0))
        lyricbar = ttk.Frame(form)
        lyricbar.pack(fill="x", pady=(6, 3))
        ttk.Label(lyricbar, text="Letra", font=("Segoe UI", 10, "bold")).pack(side="left")
        self.help(lyricbar, "Escribe o pega la letra. Vacía = instrumental. Usa etiquetas [Verse], [Chorus].")
        self.compose_cta = ttk.Button(lyricbar, text="✦ Crear letra con IA", style="Accent.TButton", command=self.lyric_dialog)
        self.compose_cta.pack(side="right")
        self.copy_button = copy_button = ttk.Button(lyricbar, text="▣ Copiar", command=self.copy_lyrics, state="disabled")
        copy_button.pack(side="right", padx=4)
        tooltip(copy_button, "Copiar letra al portapapeles")
        lyric_frame=ttk.Frame(form)
        lyric_frame.pack(fill="both",expand=True)
        self.lyrics = tk.Text(lyric_frame, height=8, width=12, wrap="word", font=("Segoe UI", 11), relief="flat")
        lyric_scroll=ttk.Scrollbar(lyric_frame,orient="vertical",command=self.lyrics.yview)
        self.lyrics.configure(yscrollcommand=lambda a,b:self.auto_text_scroll(lyric_scroll,self.lyrics,a,b))
        self.lyrics.pack(side="left",fill="both",expand=True)
        # Fill available vertical space with the lyric editor, but let compact screens scroll.
        def resize_creation_form(event=None):
            canvas=form_scroll.canvas
            natural=form.winfo_reqheight()
            viewport=canvas.winfo_height()
            canvas.itemconfigure(form_scroll.item,height=max(natural,viewport))
        form_scroll.canvas.bind("<Configure>",resize_creation_form,add="+")
        form.bind("<Configure>",lambda _:resize_creation_form(),add="+")
        self.lyrics.bind("<<Modified>>",self.lyrics_changed)
        self.lyrics.edit_modified(False)
        self.duration=tk.IntVar(value=60)
        self.field_label(self.create_controls,"Duración de la canción","15 a 300 segundos. Comienza con un minuto; en CPU conviene probar 15 segundos.")
        durations=ttk.Frame(self.create_controls)
        durations.pack(fill="x",pady=(0,5))
        ttk.Scale(durations,from_=15,to=300,variable=self.duration).pack(side="left",fill="x",expand=True)
        self.duration_label=ttk.Label(durations,text="1:00",width=6,style="Field.TLabel")
        self.duration_label.pack(side="right")
        self.duration.trace_add("write",lambda *_:self.duration_label.configure(text=self.format_time(self.duration.get()*1000)))
        self.generate_button = ttk.Button(self.create_controls,text="✦ Generar canción",style="Generate.TButton",command=lambda:self.refresh_then(self.generate))
        self.generate_button.pack(fill="x",pady=(4,2))
        ttk.Label(results, text="Tus generaciones", font=("Segoe UI", 16, "bold")).pack(anchor="w")
        self.latest = ttk.Label(results, text="Aquí aparecerá la canción generada.", wraplength=270)
        self.latest.pack(anchor="w", pady=8)
        result_scroll = ScrollFrame(results)
        result_scroll.pack(fill="both",expand=True)
        self.create_history = self.make_history(result_scroll.inner)
        self.build_composer(self.results_container)
        self.build_editor(edit_panel)
        self.build_extraction(extract_panel,"instrumental","Extraer pista")
        self.build_extraction(vocal_panel,"vocals","Extraer voz")
        self.build_voices(voices_panel)
        self.refresh_voices()
        model_scroll = ScrollFrame(setup)
        model_scroll.pack(fill="both", expand=True)
        setup = model_scroll.inner
        ttk.Label(setup, text="Centro de modelos", font=("Segoe UI", 22, "bold")).pack(anchor="w")
        ttk.Label(setup, text="Descarga, carga un GGUF existente o guarda una copia. Cada archivo se verifica por tamaño y SHA-256.", wraplength=650).pack(anchor="w", pady=8)
        ttk.Button(setup, text="Instalar paquete musical predeterminado", command=lambda: self.install(required_music(self.music_default))).pack(anchor="w", pady=6)
        ttk.Button(setup, text="↓ Descargar todo · motores y modelos", style="Accent.TButton", command=self.download_all).pack(anchor="w", pady=6)
        self.model_states = {}
        descriptions = {"embedding":"Interpreta las instrucciones musicales", "dit":"Generación rápida · perfil probado",
                        "vae":"Decodificación de audio", "lm":"Compositor musical rápido · seguimiento de instrucciones limitado",
                        "sft":"Generación alternativa · 50 pasos", "turbo4":"Cuantización ligera · CPU experimental",
                        "qwen":"Compositor generalista · requiere llama.cpp opcional",
                        "qwen06":"Texto ligero · recomendado para CPU modesta · experimental",
                        "qwen17":"Texto equilibrado · alternativa para CPU/GPU · experimental"}
        for heading, keys in [("Generación musical", MUSIC), ("Composición de letras", LYRIC_MODELS),
                              ("Componentes auxiliares de música", ("embedding","vae"))]:
            ttk.Label(setup, text=heading, font=("Segoe UI", 15, "bold")).pack(anchor="w", pady=(16,4))
            for key in keys:
                name,size,_ = catalog()[key]
                row = ttk.Frame(setup, padding=8)
                row.pack(fill="x", pady=3)
                detail = ttk.Frame(row)
                detail.pack(fill="x")
                ttk.Label(detail, text=name, font=("Segoe UI", 10, "bold"), wraplength=600).pack(anchor="w")
                ttk.Label(detail, text=descriptions[key], wraplength=600).pack(anchor="w")
                state = ttk.Label(detail, text="Comprobando…")
                state.pack(anchor="w")
                self.model_states[key] = state
                controls = ttk.Frame(row)
                controls.pack(fill="x", pady=3)
                btn = ttk.Button(controls, text="Comprobando…", command=lambda k=key: self.install([k]))
                btn.pack(side="left", padx=2)
                self.model_buttons[key] = btn
                ttk.Button(controls, text="↑ Cargar modelo", command=lambda k=key: self.import_model(k)).pack(side="left", padx=2)
                save = ttk.Button(controls, text="↓ Guardar copia", command=lambda k=key: self.save_model(k), state="disabled")
                save.pack(side="left", padx=2)
                self.model_save_buttons[key] = save
        ttk.Button(setup, text="Instalar motor Qwen (llama.cpp)", command=self.install_text_runtime).pack(anchor="w", pady=8)
        self.text_runtime_status = ttk.Label(setup, text="Motor de letras independiente · instalación opcional", wraplength=600)
        self.text_runtime_status.pack(anchor="w")
        self.voice_model_states={}
        self.voice_save_buttons={}
        groups=[
            ("Clonación de voz hablada",[("tts","Qwen3-TTS 0.6B Q8","Genera frases habladas con perfiles guardados.")]),
            ("Conversión de voz cantada",[("seed","Seed-VC Q8","Predeterminado · Equilibrada y pruebas A/B."),("seed_f16","Seed-VC F16","Opcional · pruebas C/D · mayor memoria; compatibilidad pendiente.")]),
            ("Separación de instrumentos y voz",[("demucs","HTDemucs Q8","Predeterminado · creación, edición, reconocimiento y extracción."),("roformer","BS-RoFormer ep368 Q8","Experimental · Extraer pista y Extraer voz; solapamiento configurable.")]),
            ("Reconocimiento y sincronización de letras",[("asr","Qwen3-ASR 0.6B Q8","Reconoce letra en fragmentos de 10 segundos."),("aligner","Qwen3-ForcedAligner 0.6B Q8","Opcional · alinea palabras con audio y agrupa frases; precisión en canto experimental.")]),
            ("Limpieza y reparación de voz",[("denoise","DeepFilterNet2","Reduce ruido de las referencias vocales.")])]
        for heading,entries in groups:
            ttk.Label(setup,text=heading,font=("Segoe UI",15,"bold")).pack(anchor="w",pady=(16,4))
            for key,label,detail in entries:
                row=ttk.Frame(setup,padding=6)
                row.pack(fill="x")
                ttk.Label(row,text=label,style="Field.TLabel").pack(anchor="w")
                ttk.Label(row,text=detail,wraplength=600).pack(anchor="w")
                state=ttk.Label(row,text="Comprobando…")
                state.pack(anchor="w")
                self.voice_model_states[key]=state
                controls=ttk.Frame(row)
                controls.pack(fill="x")
                ttk.Button(controls,text="↓ Descargar / verificar",command=lambda k=key:self.install_voice_components(k)).pack(side="left",padx=2)
                ttk.Button(controls,text="↑ Cargar modelo",command=lambda k=key:self.transfer_voice_model(k,False)).pack(side="left",padx=2)
                save=ttk.Button(controls,text="↓ Guardar copia",command=lambda k=key:self.transfer_voice_model(k,True),state="disabled")
                save.pack(side="left",padx=2)
                self.voice_save_buttons[key]=save
        ttk.Label(setup,text="Conversión cantada · perfiles entrenados",font=("Segoe UI",15,"bold")).pack(anchor="w",pady=(16,4))
        ttk.Label(setup,text="RVC F16 GGUF · HuBERT + RMVPE. Requiere una voz entrenada propia o autorizada.",wraplength=600).pack(anchor="w")
        self.rvc_state=ttk.Label(setup,text="Comprobando RVC…")
        self.rvc_state.pack(anchor="w")
        row=ttk.Frame(setup)
        row.pack(fill="x")
        ttk.Button(row,text="↓ Descargar / verificar",command=lambda:self.install_rvc()).pack(side="left",padx=2)
        ttk.Button(row,text="↑ Cargar GGUF",command=lambda:self.install_rvc(True)).pack(side="left",padx=2)
        ttk.Button(row,text="↓ Guardar copia",command=self.export_rvc).pack(side="left",padx=2)
        ttk.Label(setup,text="Edición musical",font=("Segoe UI",15,"bold")).pack(anchor="w",pady=(16,4))
        ttk.Label(setup,text="Cover y Repaint reutilizan los modelos ACE-Step de Generación musical. Selección en Configuración; no requieren otro archivo.",wraplength=600).pack(anchor="w")
        self.voice_runtime_status=ttk.Label(setup,text="Motor audio.cpp")
        self.voice_runtime_status.pack(anchor="w")
        settings_scroll = ScrollFrame(settings)
        settings_scroll.pack(fill="both", expand=True)
        settings = settings_scroll.inner
        ttk.Label(settings, text="Configuración", font=("Segoe UI", 22, "bold")).pack(anchor="w")
        ttk.Label(settings, text="Tema moderno ttkbootstrap" if self.modern else "Tema básico · ttkbootstrap no disponible").pack(anchor="w", pady=4)
        ttk.Label(settings, text="Procesamiento y modelos predeterminados", font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(10,4))
        self.device_setting = self.combo(settings, "Procesador", list(DEVICES.values()), "CPU: procesamiento local lento. GPU: CUDA. CPU + GPU: ACE-Step usa GPU y Qwen reparte capas.")
        self.device_setting.set(DEVICES[self.device_mode])
        hardware_box=ttk.Frame(settings,padding=8,style="Nav.TFrame")
        hardware_box.pack(fill="x",pady=5)
        self.hardware_label=ttk.Label(hardware_box,text="Detectando recursos…",wraplength=650,style="Nav.TLabel")
        self.hardware_label.pack(anchor="w")
        self.recommend_label=ttk.Label(settings,text="",wraplength=650,style="Field.TLabel")
        self.recommend_label.pack(anchor="w",pady=3)
        ttk.Button(settings,text="Usar recomendación del equipo",command=self.recommend_settings).pack(anchor="w",pady=3)
        self.music_setting = self.combo(settings, "Modelo de música", list(MUSIC.values()), "Se carga al generar música, no al iniciar.")
        self.music_setting.set(MUSIC[self.music_default])
        self.lyrics_setting = self.combo(settings, "Modelo de letras", list(LYRIC_MODELS.values()), "Se carga al componer letras, y se libera después.")
        self.lyrics_setting.set(LYRIC_MODELS[self.lyrics_default])
        self.editor_setting=self.combo(settings,"Modelo de edición",list(MUSIC.values()),"Modelo ACE-Step utilizado en Cover y Repaint.")
        self.editor_setting.set(MUSIC[self.editor_default])
        self.svc_setting=self.combo(settings,"Calidad de voz cantada",list(voice_engine.SVC_QUALITY),"Equilibrada Q8: 50 pasos/0.7. Suave A: Q8 50/0.5. Detallada B: Q8 70/0.7. F16 C: 50/0.7 y D: 70/0.7. Opciones experimentales.")
        self.svc_setting.set(self.svc_quality)
        self.vocal_engine_setting=self.combo(settings,"Motor vocal",["Seed-VC","RVC personalizado (experimental)"],"RVC requiere un checkpoint entrenado asociado al perfil.")
        self.vocal_engine_setting.set("Seed-VC" if self.vocal_engine=="seed" else "RVC personalizado (experimental)")
        self.creation_sep_setting=self.combo(settings,"Separador para conversión vocal",list(voice_engine.SEPARATORS),"Se aplica a creación y conversión en editor. RoFormer usa 4 solapamientos.")
        self.creation_sep_setting.set(next(k for k,v in voice_engine.SEPARATORS.items() if v==self.creation_separator))
        ttk.Label(settings,text="Voz hablada: Qwen3-TTS 0.6B · Voz cantada: Seed-VC Q8 o F16, según calidad seleccionada.",wraplength=620,style="Field.TLabel").pack(anchor="w",pady=5)
        ttk.Button(settings, text="Guardar cambios", style="Accent.TButton", command=self.save_preferences).pack(anchor="w", pady=6)
        self.button(settings, "Alternar tema claro / oscuro", lambda: self.theme("Claro" if self.dark else "Oscuro"))
        self.button(settings, "Cambiar carpeta de modelos", lambda: self.folder("models"))
        self.button(settings, "Cambiar carpeta de canciones", lambda: self.folder("runs"))
        ttk.Label(settings, text="Mantenimiento · solo si hay un problema", font=("Segoe UI", 14, "bold")).pack(anchor="w", pady=(16, 4))
        self.setting_action(settings, "Reparar motor musical", "Descarga el motor CUDA compatible si falta o está dañado. No es necesario si ya generas música.", self.find_release)
        self.setting_action(settings, "Revisar estado del equipo y modelos", "Comprueba GPU, RAM, espacio y archivos. No descarga nada.", self.force_inspect)
        self.setting_action(settings, "Exportar informe para soporte", "Guarda un JSON técnico para compartir si surge un error. No contiene letras ni audios.", self.report)
        self.observed = ttk.Label(settings, wraplength=680)
        self.observed.pack(anchor="w", pady=12)
        self.operation = ttk.Frame(window, padding=(16, 4))
        self.operation.grid(row=1, column=0, sticky="ew")
        ttk.Label(self.operation, textvariable=self.status, wraplength=800).pack(side="left", fill="x", expand=True)
        self.piano = PianoLoader(self.operation)
        self.progress = ttk.Progressbar(self.operation, mode="indeterminate", length=140)
        self.cancel_button = ttk.Button(self.operation, text="Cancelar", command=self.cancel.set)
        player = ttk.Frame(window, padding=(16, 6))
        player.grid(row=2, column=0, sticky="ew")
        self.player_frame = player
        self.now_playing = ttk.Label(player, text="Selecciona una canción", font=("Segoe UI", 11, "bold"))
        self.now_playing.pack(anchor="w")
        visual = ttk.Frame(player)
        visual.pack(fill="x")
        self.waveform = tk.Canvas(visual, height=30, bg="#19212e", highlightthickness=0)
        self.waveform.pack(side="left", fill="x", expand=True)
        self.spectrum = tk.Canvas(visual, height=30, width=160, bg="#19212e", highlightthickness=0)
        self.spectrum.pack(side="right")
        self.position = ttk.Scale(player, from_=0, to=1, value=0)
        self.position.pack(fill="x")
        self.scrubbing = False
        self.position.bind("<ButtonPress-1>", lambda _: setattr(self, "scrubbing", True))
        self.position.bind("<ButtonRelease-1>", self.finish_seek)
        controls = ttk.Frame(player)
        controls.pack(fill="x")
        for text, fn, tip in [("⏮", lambda: self.next_song(-1), "Anterior"), ("−10 s", lambda: self.skip(-10000), "Retroceder"),
                         ("▶", self.resume_or_play, "Reproducir"), ("⏸", self.pause, "Pausa / continuar"), ("■", self.stop_player, "Detener"),
                         ("+10 s", lambda: self.skip(10000), "Adelantar"), ("⏭", lambda: self.next_song(1), "Siguiente")]:
            btn = ttk.Button(controls, text=text, width=5, command=fn, style="Accent.TButton" if text=="▶" else "TButton")
            btn.pack(side="left", padx=2)
            tooltip(btn, tip)
        self.clock = ttk.Label(controls, text="0:00 / 0:00")
        self.clock.pack(side="left", padx=8)
        self.volume = ttk.Scale(controls, from_=0, to=1000, command=self.volume_changed, length=100)
        self.volume.set(800)
        self.volume.pack(side="right")
        ttk.Label(controls, text="Volumen").pack(side="right")
        self.w.bind("<Escape>", lambda _: self.stop_player())
        self.show_page("Inicio")
        self.theme("Oscuro")
        self.library()
        window.protocol("WM_DELETE_WINDOW", self.close)
        self.inspect()
        window.after(150, self.poll)

    def help(self, parent, explanation):
        label = ttk.Label(parent, text="ⓘ", foreground="#e944a7", cursor="question_arrow", font=("Segoe UI", 11))
        label.pack(side="left", padx=4)
        tooltip(label, explanation, delay=3000)

    def field_label(self, parent, text, explanation):
        row = ttk.Frame(parent)
        row.pack(fill="x", anchor="w", pady=(4, 0))
        ttk.Label(row, text=text,style="Field.TLabel").pack(side="left")
        self.help(row, explanation)

    def make_history(self, parent):
        box = ttk.Frame(parent)
        box.pack(fill="both", expand=True)
        listing = tk.Listbox(box, height=6, font=("Segoe UI", 11), relief="flat", exportselection=False)
        scroll = ttk.Scrollbar(box, command=listing.yview)
        listing.configure(yscrollcommand=scroll.set)
        listing.pack(side="left", fill="both", expand=True)
        scroll.pack(side="right", fill="y")
        listing.bind("<Double-Button-1>", lambda _: self.play())
        row = ttk.Frame(parent)
        row.pack(fill="x", pady=6)
        for name, fn in [("▶", self.play), ("⏸", self.pause), ("■", self.stop_player),
                         ("↓ MP3", lambda: self.export("mp3")), ("↓ WAV", self.export)]:
            ttk.Button(row, text=name, command=fn).pack(side="left", padx=2)
        row2 = ttk.Frame(parent)
        row2.pack(fill="x")
        self.favorite_button = ttk.Button(row2, text="♥", style="MutedHeart.TButton", command=lambda: self.edit_song(True))
        self.favorite_button.pack(side="left", padx=2)
        listing.bind("<<ListboxSelect>>", lambda _: self.update_heart())
        for name, fn in [("Renombrar", lambda: self.edit_song(False)), ("Abrir ubicación", self.open_folder), ("Letra", self.view_lyrics)]:
            ttk.Button(row2, text=name, command=fn).pack(side="left", padx=2)
        return listing

    def show_page(self, name):
        self.page = name
        self.panels[name].tkraise()
        for key, button in self.nav_buttons.items():
            button.configure(style="ActiveNav.TButton" if key==name else "Nav.TButton")
        if name == "Voces" and hasattr(self,"voice_list"):
            self.refresh_voices()
        if name == "Modelos" and not self.busy and hasattr(self, "generate_button"):
            self.inspect()
        if name in ("Inicio", "Crear música"):
            self.history = self.home_history if name == "Inicio" else self.create_history

    @staticmethod
    def format_time(ms):
        seconds = max(0, int(ms) // 1000)
        return f"{seconds//60}:{seconds%60:02d}"

    def stop_player(self):
        try:
            self.player.close()
        except OSError as exc:
            messagebox.showerror("Reproducción", str(exc))
        self.playing_file = None
        self.sync_card_playback(None)
        self.spectrum.delete("all")
        self.waveform.delete("all")
        self.position.set(0)
        self.clock.configure(text="0:00 / 0:00")
        self.now_playing.configure(text="Selecciona una canción")

    def finish_seek(self, _):
        self.scrubbing = False
        self.seek(int(self.position.get()))

    def seek(self, ms):
        if self.player.opened:
            try:
                self.player.seek(ms)
            except OSError as exc:
                messagebox.showerror("Reproducción", str(exc))

    def skip(self, delta):
        if self.player.opened:
            self.seek(int(self.player.send("status noelplayer position")) + delta)

    def next_song(self, delta):
        if self.files:
            index = self.files.index(self.playing_file) if self.playing_file in self.files else 0
            index = (index + delta) % len(self.files)
            self.history.selection_clear(0, "end")
            self.history.selection_set(index)
            self.history.see(index)
            self.play()

    def theme(self, name):
        self.dark = name == "Oscuro"
        bg, fg = ("#19212e", "#eef2ff") if self.dark else ("#f3f5fa", "#182233")
        if self.modern:
            self.style.theme_use("darkly" if self.dark else "flatly")
        else:
            self.style.theme_use("clam")
            self.style.configure(".", background=bg, foreground=fg, fieldbackground=bg, font=("Segoe UI", 10))
            self.style.map("TCombobox", fieldbackground=[("readonly", bg)], foreground=[("readonly", fg)])
            self.style.map("TButton", background=[("active", "#485a79")])
        bg, fg = ("#13172b", "#f6f3ff") if self.dark else ("#f7eff8", "#251c3a")
        self.style.configure("TFrame", background=bg)
        self.style.configure("TLabel", background=bg, foreground=fg)
        self.style.configure("Field.TLabel",background=bg,foreground="#71dfe4" if self.dark else "#126b78",font=("Segoe UI",10,"bold"))
        self.style.configure("TEntry",fieldbackground="#ffffff",foreground="#22243a",insertcolor="#22243a")
        self.style.configure("TCombobox",fieldbackground="#ffffff",foreground="#22243a",background="#ffffff",arrowcolor="#25233d")
        self.style.map("TCombobox",fieldbackground=[("disabled","#e8e8ef"),("readonly","#ffffff"),("!disabled","#ffffff")],foreground=[("disabled","#777785"),("readonly","#22243a")],selectbackground=[("readonly","#ffffff")],selectforeground=[("readonly","#22243a")])
        self.style.map("TEntry",fieldbackground=[("disabled","#e8e8ef"),("!disabled","#ffffff")],foreground=[("disabled","#777785"),("!disabled","#22243a")])
        self.w.option_add("*TCombobox*Listbox.background","#ffffff")
        self.w.option_add("*TCombobox*Listbox.foreground","#22243a")
        self.w.option_add("*TCombobox*Listbox.selectBackground","#e9d7f3")
        self.w.option_add("*TCombobox*Listbox.selectForeground","#22243a")
        self.style.configure("Nav.TFrame", background="#25204b" if self.dark else "#e4d5f0")
        self.style.configure("Nav.TLabel", background="#25204b" if self.dark else "#e4d5f0", foreground=fg)
        self.style.configure("Nav.TButton", background="#392d66", foreground="#ffffff", padding=8)
        self.style.configure("ActiveNav.TButton", background="#cf137e", foreground="#ffffff", padding=8)
        self.style.configure("Accent.TButton", background="#c91382", foreground="#ffffff", padding=8)
        self.style.configure("Generate.TButton",background="#da128f",foreground="#ffffff",padding=15,font=("Segoe UI",15,"bold"))
        self.style.map("Generate.TButton",background=[("pressed","#a00c69"),("active","#ff65c5"),("disabled","#675268")])
        self.style.configure("Record.TButton",background="#c92535",foreground="#ffffff",padding=6)
        self.style.map("Record.TButton",background=[("active","#ee3a4a"),("disabled","#79434c")])
        self.style.configure("Instrument.TCheckbutton", font=("Segoe UI",10), padding=1, background=bg, foreground=fg)
        self.style.map("Instrument.TCheckbutton",foreground=[("disabled","#aaa5bd" if self.dark else "#716b82"),("!disabled",fg)])
        self.style.map("Accent.TButton", background=[("active", "#ee36a2"), ("disabled", "#675268")])
        self.style.map("ActiveNav.TButton", background=[("active", "#ee36a2")])
        self.style.configure("MutedHeart.TButton", foreground="#9692a7", font=("Segoe UI", 13))
        self.style.configure("FavoriteHeart.TButton", foreground="#ff3465", font=("Segoe UI", 13))
        self.style.configure("Good.TLabel", foreground="#43cfa3", background=bg)
        self.style.configure("Warn.TLabel", foreground="#f3b94c", background=bg)
        self.w.configure(background=bg)
        for widget in (getattr(self, "lyrics", None), getattr(self, "home_history", None), getattr(self, "create_history", None),getattr(self,"voice_list",None),getattr(self,"phrase_list",None),getattr(self,"voice_test_text",None)):
            if widget is not None:
                widget.configure(background="#ffffff", foreground="#22243a", selectbackground="#dbc5f1", selectforeground="#22243a")
        if hasattr(self, "lyrics"):
            self.lyrics.configure(insertbackground="#22243a")
        if hasattr(self, "topic"):
            self.topic.configure(background="#ffffff", foreground="#22243a", insertbackground="#22243a")
        if hasattr(self,"edit_lyrics"):
            self.edit_lyrics.configure(background="#ffffff",foreground="#22243a",insertbackground="#22243a")
        for scroll in (getattr(self, "home_scroll", None), getattr(self, "form_scroll", None),getattr(self,"composer_scroll",None)):
            if scroll:
                scroll.canvas.configure(background=bg)
        if hasattr(self, "song_data") and hasattr(self, "home_cards"):
            self.draw_cards()

    def find_release(self):
        def lookup():
            self.events.put(("release", available()))
        self.run(lookup)

    @staticmethod
    def auto_text_scroll(scroll,widget,first,last):
        scroll.set(first,last)
        if float(first)>0 or float(last)<.999:
            if not scroll.winfo_manager():
                scroll.pack(side="right",fill="y",before=widget)
        elif scroll.winfo_manager():
            scroll.pack_forget()

    def combo(self, parent, label, values, explanation=""):
        self.field_label(parent, label, explanation)
        field = ttk.Combobox(parent, values=values, state="readonly",width=8)
        field.current(0)
        field.pack(fill="x", anchor="w")
        return field

    def button(self, parent, label, action):
        ttk.Button(parent, text=label, command=action).pack(anchor="w", pady=3, padx=3)

    def run(self, function, action="Operación", download=False):
        if self.busy or self.recording.active:
            return
        self.busy = True
        self.cancel.clear()
        self.start_time = time.monotonic()
        self.stage = action
        self.action = action
        self.download_sample = None
        self.piano.pack(side="right",padx=5)
        self.piano.start()
        self.generate_button.state(["disabled"])
        self.compose_button.state(["disabled"])
        self.edit_button.state(["disabled"])
        self.voice_speak_button.state(["disabled"])
        self.save_voice_button.state(["disabled"])
        self.replace_voice_button.state(["disabled"])
        self.recognize_button.state(["disabled"])
        self.residual_button.state(["disabled"])
        self.progress.configure(mode="determinate" if download else "indeterminate", value=0, maximum=100)
        self.progress.pack(side="right", padx=6)
        if not download:
            self.progress.start(12)
        self.cancel_button.configure(text="Cancelar descarga" if download else "Cancelar " + action.lower())
        self.cancel_button.pack(side="right")
        def work():
            try:
                self.events.put(("done", function() or "Finalizado"))
            except InterruptedError:
                self.events.put(("done", "Operación cancelada."))
            except Exception as exc:
                self.events.put(("error", str(exc)))
        threading.Thread(target=work, daemon=True).start()

    def poll(self):
        while not self.events.empty():
            kind, text = self.events.get()
            if kind == "release":
                asset = text
                self.w.after(200, lambda: self.confirm_install(asset))
            elif kind == "stage":
                self.stage = text
                pct=re.search(r" · (\d+)%$",text)
                self.progress.stop()
                if pct:
                    self.progress.configure(mode="determinate",value=int(pct.group(1)))
                else:
                    self.progress.configure(mode="indeterminate",value=0)
                    self.progress.start(12)
            elif kind == "hardware":
                self.hardware = text
                self.update_hardware_summary(text)
            elif kind == "inventory":
                report, inventory, missing = text
                self.observed.configure(text=report)
                for key, state in inventory.items():
                    self.set_model_state(key, state)
                if missing:
                    self.home_notice.configure(command=lambda: self.show_page("Configuración" if not self.binary().exists() else "Modelos"))
                    self.home_notice.pack(anchor="w", pady=8)
                else:
                    self.home_notice.pack_forget()
            elif kind == "model":
                key, state = text
                self.set_model_state(key, state)
            elif kind == "text_runtime":
                self.text_runtime_status.configure(text=text)
            elif kind == "progress":
                label, n, total = text
                percent = 100*n/max(total, 1)
                self.stage = f"{label} · {percent:.1f}%"
                now = time.monotonic()
                if self.download_sample:
                    old_n, old_total, old_t = self.download_sample
                    if total == old_total and n > old_n and now > old_t:
                        speed = (n-old_n)/(now-old_t)
                        self.stage += f" · {speed/1e6:.1f} MB/s"
                self.download_sample = n, total, now
                self.progress.configure(mode="determinate", value=percent)
            elif kind == "rvc_inventory":
                self.rvc_state.configure(text="✓ RVC instalado y verificado" if text else "○ RVC no instalado o requiere verificación")
            elif kind == "rvc_attached":
                self.refresh_voices()
            elif kind == "lab_result":
                label,folder,item=text
                self.lab_items.append((folder,item))
                self.lab_list.insert("end",label+" · "+("OK" if item["status"]=="ok" else "Falló")+" · "+f"{item['elapsed_s']:.1f} s")
            elif kind == "voice_inventory":
                states,ready=text
                for key,ok in states.items():
                    path=voice_engine.model_path(self.models,key)
                    self.voice_model_states[key].configure(text=("✓ Instalado y verificado" if ok else "⚠ Requiere reparación" if path.exists() else "○ No descargado")+" · "+str(round(voice_engine.MODELS[key][1]/1e6))+" MB")
                    self.voice_save_buttons[key].configure(state="normal" if ok else "disabled")
                self.voice_runtime_status.configure(text="✓ Motor audio.cpp verificado" if ready else "Motor audio.cpp pendiente para el dispositivo seleccionado")
            elif kind == "lyrics_recognized":
                source,segments=text
                if self.edit_source==source:
                    self.selected_lyric_index=None
                    self.lyric_segments=segments
                    self.lyric_segment_list.delete(0,"end")
                    for item in segments:
                        self.lyric_segment_list.insert("end",f"{item['start']:.2f}–{item['end']:.2f} s · {item['text'][:100]}")
                    self.original_lyrics.delete("1.0","end")
                    self.original_lyrics.insert("1.0","\n".join(item["text"] for item in segments))
                    self.original_lyrics.pack_forget()
                    self.lyric_segment_list.pack(fill="x",before=self.lyric_frame)
                    self.lyric_segment_list.selection_set(0)
                    self.select_lyric_segment()
            elif kind == "stem_result":
                key,path=text
                previous=self.stem_results.get(key)
                if previous and previous!=path:
                    if self.playing_file==previous:
                        self.stop_player()
                    previous.unlink(missing_ok=True)
                self.stem_results[key]=path
                self.stem_labels[key].configure(text="Resultado listo · "+key)
            elif kind == "editor_import":
                path,name=text
                self.set_edit_source(path,lyrics="",display_name=name)
            elif kind == "sample_ready":
                self.set_voice_sample(*text)
            elif kind == "prepared_info":
                self.prepared_info.configure(text=text)
            elif kind == "draft_profile":
                self.draft_profile,self.draft_signature=text
            elif kind == "speech_result":
                self.refresh_phrases()
                self.speech_status.configure(text="Frase generada. Escúchala desde el historial.")
            elif kind == "voice_profile":
                self.stop_player()
                self.reset_draft()
                self.refresh_voices()
                for index,p in enumerate(self.voice_profiles.values()):
                    if p["id"]==text["id"]:
                        self.voice_list.selection_clear(0,"end")
                        self.voice_list.selection_set(index)
                self.voice_selection_changed()
                self.voice_status.configure(text="Perfil guardado localmente.")
            elif kind == "speech_status":
                self.speech_status.configure(text=text)
            elif kind == "voice_components":
                self.voice_status.configure(text=text)
            elif kind == "lyrics":
                self.lyrics.delete("1.0", "end")
                self.lyrics.insert("1.0", text)
                self.update_copy_button()
                self.lyric_notice.configure(text="Letra creada. Revísala y edítala antes de generar música.")
                self.hide_composer()
            elif kind == "edited":
                self.edit_result_path = self.runs/text/"song.wav"
                self.edit_result_peaks=envelope(self.edit_result_path,200)
                with wave.open(str(self.edit_result_path),"rb") as f:
                    self.edit_result_seconds=f.getnframes()/f.getframerate()
                self.edit_result_cursor=0.
                self.draw_result_wave()
                self.new_version = text
                self.edit_status.configure(text="Nueva versión guardada. El original no se modificó.")
            elif kind == "song":
                label, version = text
                self.latest.configure(text=label)
                self.new_version = version
                self.hide_composer()
                # Do not interrupt navigation or playback when a new song arrives.
            else:
                self.busy = False
                self.progress.stop()
                self.piano.stop()
                self.piano.pack_forget()
                self.progress.pack_forget()
                self.cancel_button.pack_forget()
                self.generate_button.state(["!disabled"])
                self.compose_button.state(["!disabled"])
                self.edit_button.state(["!disabled"])
                self.voice_speak_button.state(["!disabled"])
                self.refresh_phrases()
                self.replace_voice_button.state(["!disabled"])
                self.recognize_button.state(["!disabled"])
                self.residual_button.state(["!disabled"])
                self.status.set(text)
                if self.action=="Detectando recursos":
                    callback=self.pending_hardware_action
                    self.pending_hardware_action=None
                    if kind=="done" and text=="Recursos actualizados" and callback and not self.closing:
                        self.w.after_idle(callback)
                if kind == "error" and not self.closing:
                    if self.action == "Edición musical":
                        self.edit_status.configure(text=text)
                    elif self.action == "Síntesis de voz":
                        self.speech_status.configure(text=text)
                    elif self.action == "Composición":
                        self.lyric_notice.configure(text=text)
                    else:
                        messagebox.showerror("Noel Music AI", text)
                self.library()
                if kind == "done" and not self.closing and self.action in ("Instalación de modelos", "Instalación del motor", "Importar modelo", "Instalar motor Qwen", "Instalación completa","Instalación vocal"):
                    self.inspect()
        if self.player.opened:
            try:
                position = int(self.player.send("status noelplayer position"))
                duration = int(self.player.send("status noelplayer length"))
                self.position.configure(to=max(1, duration))
                if not self.scrubbing:
                    self.position.set(position)
                self.clock.configure(text=f"{self.format_time(position)} / {self.format_time(duration)}")
                self.spectrum.delete("all")
                playing=self.player.send("status noelplayer mode")=="playing" and position<duration
                self.sync_card_playback(self.playing_file if playing else None)
                if self.playing_file==self.edit_result_path and self.edit_result_path:
                    self.edit_result_cursor=position/1000
                    self.draw_result_wave()
                if self.playing_file==self.edit_source and self.edit_source:
                    self.edit_cursor=position/1000
                    self.draw_edit_wave()
                if self.playing_file==self.voice_sample and self.voice_sample:
                    self.sample_cursor.set(position/1000)
                    self.sample_time.configure(text=f"{self.format_time(position)} / {self.format_time(duration)}")
                    self.sample_play.configure(text="Ⅱ" if playing else "▶")
                    self.draw_sample_wave()
                else:
                    self.sample_play.configure(text="▶")
                if self.playing_file and playing:
                    for i, level in enumerate(spectrum(self.playing_file, position)):
                        self.spectrum.create_rectangle(i*10+1, 30-28*level, i*10+8, 30, fill="#36d1cf", outline="")
            except (OSError, ValueError):
                pass
        else:
            self.sync_card_playback(None)
        if self.closing and not self.busy:
            self.discard_recording()
            if self.draft_temp:
                self.draft_temp.cleanup()
            if self.edit_temp:
                self.edit_temp.cleanup()
            if self.stem_temp:
                self.stem_temp.cleanup()
            self.w.destroy()
            return
        if self.busy:
            self.status.set(f"{self.stage} · {int(time.monotonic()-self.start_time)} s")
        self.w.after(200, self.poll)

    def confirm_install(self, asset):
        if not self.closing and messagebox.askyesno("Instalar motor", f"Descargar {asset['name']} desde GitHub ({asset['size']/1e6:.1f} MB) e instalar el motor?"):
            self.run(lambda: install_engine(ROOT, asset, self.cancel, lambda n,total: self.events.put(("progress", (f"Motor · {n/1e6:.1f}/{total/1e6:.1f} MB", n, total)))), "Instalación del motor", download=True)

    def close(self):
        try:
            self.player.close()
        except OSError:
            pass
        if self.recording.active:
            self.discard_recording()
        self.closing = True
        self.cancel.set()

    def folder(self, key):
        if self.busy:
            return
        path = filedialog.askdirectory()
        if path:
            self.verified.clear()
            self.paths[key] = path
            setattr(self, key, Path(path))
            write_json(self.config, self.paths)
            self.library()
            self.inspect()

    def library(self):
        selected = self.files[self.history.curselection()[0]] if getattr(self, "files", None) and self.history.curselection() else None
        for listing in (self.home_history, self.create_history):
            listing.delete(0, "end")
        self.files = []
        self.song_data = []
        for manifest in sorted(self.runs.glob("*/version.json"), key=lambda p: p.stat().st_mtime, reverse=True):
            try:
                data = json.loads(manifest.read_text("utf-8"))
                wav = manifest.with_name("song.wav")
                if wav.exists():
                    title_file = manifest.with_name("display.json")
                    display = json.loads(title_file.read_text("utf-8")) if title_file.exists() else {}
                    title = display.get("title") or data["request"]["caption"][:90]
                    favorite = bool(display.get("favorite"))
                    for listing in (self.home_history, self.create_history):
                        listing.insert("end", f"{'♥ ' if favorite else ''}{title} · {data['metrics']['actual_seconds']:.1f} s")
                    self.files.append(wav)
                    self.song_data.append(dict(title=title, hidden=bool(display.get("hidden_from_home")), favorite=favorite, seconds=data["metrics"]["actual_seconds"], lyrics=data["request"].get("lyrics", "")))
            except (OSError, ValueError, KeyError):
                continue
        if self.files:
            latest = self.runs/self.new_version/"song.wav" if self.new_version else None
            index = self.files.index(latest) if latest in self.files else self.files.index(selected) if selected in self.files else 0
            for listing in (self.home_history, self.create_history):
                listing.selection_set(index)
                listing.see(index)
            self.new_version = None
        self.update_heart()
        self.draw_cards()

    def play(self):
        if self.history.curselection():
            wav = self.files[self.history.curselection()[0]]
            try:
                self.player.open(wav)
                self.playing_file = wav
                self.now_playing.configure(text=self.history.get(self.history.curselection()[0]))
                self.volume_changed(self.volume.get())
                peaks = envelope(wav)
                self.waveform.delete("all")
                width = self.waveform.winfo_width() / len(peaks)
                for i, peak in enumerate(peaks):
                    self.waveform.create_line(i*width, 15-14*peak, i*width, 16+14*peak, fill="#ee61c0")
            except OSError as error:
                messagebox.showerror("Reproducción", str(error))

    def edit_song(self, favorite):
        if self.history.curselection():
            f = self.files[self.history.curselection()[0]].with_name("display.json")
            data = json.loads(f.read_text("utf-8")) if f.exists() else {}
            if favorite:
                data["favorite"] = not data.get("favorite", False)
            else:
                title = simpledialog.askstring("Renombrar", "Título de la canción")
                if not title:
                    return
                data["title"] = title
            write_json(f, data)
            self.library()

    def open_folder(self):
        if self.history.curselection():
            os.startfile(self.files[self.history.curselection()[0]].parent)

    def pause(self):
        if self.player.opened:
            try:
                mode = self.player.send("status noelplayer mode")
                if mode == "playing":
                    self.player.send("pause noelplayer")
                elif mode == "paused":
                    self.player.send("resume noelplayer")
            except OSError as exc:
                messagebox.showerror("Reproducción", str(exc))

    def volume_changed(self, value):
        if self.player.opened:
            self.player.send(f"setaudio noelplayer volume to {int(float(value))}")

    def export(self, format="wav"):
        if self.history.curselection() and not self.busy:
            index = self.history.curselection()[0]
            source = self.files[index]
            title = self.song_data[index]["title"]
            initial = "".join(c for c in title if c not in '<>:"/\\|?*')[:90] or "cancion"
            dest = filedialog.asksaveasfilename(defaultextension="."+format, initialfile=initial+"."+format,
                                               filetypes=[("Audio "+format.upper(), "*."+format)])
            if dest:
                self.run(lambda: export_audio(source, dest, format), "Exportación "+format.upper())

    def report(self):
        dest = filedialog.asksaveasfilename(defaultextension=".json")
        if dest:
            self.run(lambda: write_json(Path(dest), snapshot()))

    def binary(self):
        return binary_path(ROOT)

    def force_inspect(self):
        if not self.busy:
            self.verified.clear()
            self.inspect()

    def check_model(self, name, size, digest):
        key = next((k for k, v in catalog().items() if v[0] == name), None)
        path = model_path(self.models, key) if key else self.models/name
        try:
            st = path.stat()
        except FileNotFoundError:
            return False
        key = (str(path), st.st_size, st.st_mtime_ns, st.st_ctime_ns, size, digest)
        if self.verified.get(str(path)) == key:
            return True
        ok = matches(path, size, digest)
        if ok:
            self.verified[str(path)] = key
        return ok

    def inspect(self):
        def work():
            info = snapshot()
            self.events.put(("hardware",info))
            gpu = info["gpu"] or {}
            rows = [f"{info['os']} {info['architecture']} · Python {sys.version.split()[0]}",
                    f"{gpu.get('name', 'GPU no detectada')} · controlador {gpu.get('driver','—')} · VRAM libre {gpu.get('free_mib','—')} MiB",
                    f"RAM libre: {(info['ram_available'] or 0)/2**30:.2f} GiB · Disco libre: {info['disk_free']/2**30:.1f} GiB",
                    f"Motor musical: {'presente' if self.binary().exists() else 'falta · descargue el paquete Windows de GitHub Actions'}"]
            inventory = {}
            missing = not self.binary().exists()
            for key, (name, size, digest) in catalog().items():
                ok = self.check_model(name, size, digest)
                path = model_path(self.models,key)
                state = "✓ Instalado y verificado" if ok else "⚠ Requiere reparación" if path.exists() else "↓ Descarga pendiente" if path.with_suffix(".gguf.part").exists() else "○ No descargado"
                inventory[key] = f"{state} · {size/1e6:.0f} MB · {'Requerido por modelo predeterminado' if key in required_music(self.music_default) else 'Opcional'}"
                missing = missing or (key in required_music(self.music_default) and not ok)
                rows.append(f"{name} · {state}")
            self.events.put(("inventory", ("\n".join(rows), inventory, missing)))
            self.events.put(("voice_inventory",({k:voice_engine.model_ready(self.models,k) for k in voice_engine.MODELS},bool(voice_engine.binary(RUNTIME,self.device_mode)))))
            self.events.put(("rvc_inventory",rvc_engine.ready(self.models)))
            self.events.put(("text_runtime", "✓ Motor Qwen instalado y verificado" if text_engine.runtime_ready(RUNTIME,self.device_mode) else "Motor Qwen no instalado para "+DEVICES[self.device_mode]))
        self.run(work, "Diagnóstico")

    def install(self, keys):
        if self.busy or not keys:
            return
        mode = self.device_mode
        text_runtime_needed = any(k in TEXT_BASES for k in keys) and not (text_engine.runtime_dir(RUNTIME,mode)/"llama-server.exe").is_file()
        total = sum(catalog()[k][1] for k in keys)
        extra = sum(x[1] for x in text_engine.ASSETS[text_engine.kind(mode)]) if text_runtime_needed else 0
        note = f" Incluye motor llama.cpp para {DEVICES[mode]} (hasta {extra/1e6:.0f} MB)." if text_runtime_needed else ""
        if not messagebox.askyesno("Modelos seleccionados", f"Verificar y descargar archivos faltantes o dañados (hasta {(total+extra)/1e9:.2f} GB) desde Hugging Face y GitHub?"+note):
            return
        def work():
            self.verified.clear()
            from .models import install
            install(self.models, True, keys, repair=True, cancel=self.cancel,
                    progress=lambda name, n, total: self.events.put(("progress", (f"{name} · {n/1e6:.1f} / {total/1e6:.1f} MB", n, total))))
            for key in keys:
                name, size, _ = catalog()[key]
                self.events.put(("model", (key, f"✓ Instalado y verificado · {size/1e6:.0f} MB · {'Requerido por modelo predeterminado' if key in required_music(self.music_default) else 'Opcional'}")))
            if text_runtime_needed:
                text_engine.install_runtime(RUNTIME,mode,self.cancel,
                                            lambda n,b,t:self.events.put(("progress",(n,b,t))))
            return "Modelos verificados"
        self.run(work, "Instalación de modelos", download=True)

    def musical_caption(self):
        return build_caption(self.genres[self.genre.get()], self.mood.get(), self.setting.get(),
                             "Instrumental" if self.instrumental.get() else "Automática" if self.voice.get() in self.voice_profiles else self.voice.get(), self.prompt.get(),
                             [name for name,var in self.instrument_vars.items() if var.get()] if self.instrument_mode.get()=="manual" else [])

    @contextmanager
    def engine_session(self, optional=(), music=None):
        music = music or self.music_default
        binary = self.binary()
        if not binary.is_file():
            raise ValueError("Falta el motor. Instálalo en Configuración.")
        from .runtime import verify_engine
        self.events.put(("stage", "Verificando componentes"))
        verify_engine(binary)
        gpu = snapshot()["gpu"]
        if self.device_mode != "cpu" and not gpu:
            raise ValueError("No se detectó GPU NVIDIA. Selecciona CPU o consulta Diagnóstico.")
        device = "CPU" if self.device_mode == "cpu" else "CUDA0"
        for key in [*required_music(music), *optional]:
            name, size, digest = catalog()[key]
            if self.cancel.is_set():
                raise InterruptedError("Cancelado")
            if not self.check_model(name, size, digest):
                raise ValueError(f"Instala o verifica {name} en Modelos.")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        args = [str(binary), "--device", device, "--host", "127.0.0.1", "--port", str(port),
                "--models", str(self.models), "--max-batch", "1", "--vae-chunk",
                "128" if not gpu or gpu["free_mib"] < 6000 else "256", "--vae-overlap", "32"]
        self.events.put(("stage", "Iniciando motor "+device))
        with (RUNTIME / "engine.log").open("w") as log:
            proc = subprocess.Popen(args, stdout=log, stderr=log, creationflags=subprocess.CREATE_NO_WINDOW)
            try:
                engine = Engine(port, self.cancel)
                for _ in range(200):
                    if proc.poll() is not None:
                        raise ValueError("El motor se cerró. Consulta .runtime/engine.log.")
                    if self.cancel.is_set():
                        raise InterruptedError("Cancelado")
                    try:
                        props = engine.ready(music)
                        break
                    except ConnectionError:
                        time.sleep(.2)
                else:
                    raise TimeoutError("El motor no respondió.")
                yield engine, props
            finally:
                if proc.poll() is None:
                    proc.terminate()
                    try:
                        proc.wait(timeout=10)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()

    def build_voices(self,parent):
        ttk.Label(parent,text="Voces",font=("Segoe UI",22,"bold")).pack(anchor="w")
        split=ttk.Frame(parent)
        split.pack(fill="both",expand=True)
        split.columnconfigure(0,weight=3,uniform="voices")
        split.columnconfigure(1,weight=2,uniform="voices")
        split.rowconfigure(0,weight=1)
        left=ScrollFrame(split,auto_hide=True)
        left.grid(row=0,column=0,sticky="nsew",padx=(0,8))
        form=left.inner
        right=ttk.Frame(split,padding=5)
        right.grid(row=0,column=1,sticky="nsew")
        ttk.Label(form,text="1 · Preparar una voz",style="Field.TLabel",font=("Segoe UI",14,"bold")).pack(anchor="w")
        row=ttk.Frame(form)
        row.pack(fill="x")
        row.columnconfigure(0,weight=1,uniform="voiceform")
        row.columnconfigure(1,weight=1,uniform="voiceform")
        a,b=ttk.Frame(row),ttk.Frame(row)
        a.grid(row=0,column=0,sticky="ew",padx=(0,3))
        b.grid(row=0,column=1,sticky="ew",padx=(3,0))
        self.field_label(a,"Nombre del perfil","Nombre que se usará en Crear música y Editor musical.")
        self.voice_name=ttk.Entry(a)
        self.voice_name.pack(fill="x")
        self.voice_kind=self.combo(b,"Tipo de muestra",["Hablada","Cantada"],"Una grabación limpia mejora la referencia. Lee un texto natural o canta una frase durante 15–30 segundos.")
        self.voice_consent=tk.BooleanVar(value=False)
        row=ttk.Frame(form)
        row.pack(fill="x",pady=3)
        self.record_button=ttk.Button(row,text="● REC · 30 s",command=self.start_voice_recording,style="Record.TButton")
        self.record_button.pack(side="left",padx=1)
        self.sample_play=ttk.Button(row,text="▶",width=4,command=self.toggle_sample)
        self.sample_play.pack(side="left",padx=4)
        ttk.Button(row,text="■",width=4,command=self.stop_sample).pack(side="left",padx=4)
        ttk.Button(row,text="↥ Importar MP3 / WAV",style="Accent.TButton",command=self.import_voice_sample).pack(side="left",padx=6)
        self.voice_sample=None
        self.draft_profile=None
        self.draft_temp=None
        self.draft_signature=None
        self.sample_duration=0
        self.sample_start=0
        self.sample_peaks=[]
        self.sample_cursor=tk.DoubleVar(value=0)
        self.voice_sample_label=ttk.Label(form,text="Graba o importa una referencia autorizada.",wraplength=320)
        self.voice_sample_label.pack(anchor="w")
        self.sample_wave=tk.Canvas(form,height=38,background="#25204b",highlightthickness=0)
        self.sample_wave.pack(fill="x")
        self.sample_wave.bind("<Configure>",lambda _:self.draw_sample_wave())
        self.sample_wave.bind("<Button-1>",self.sample_wave_seek)
        row=ttk.Frame(form)
        row.pack(fill="x")
        self.sample_scale=ttk.Scale(row,from_=0,to=1,variable=self.sample_cursor,command=self.sample_seek)
        self.sample_scale.pack(side="left",fill="x",expand=True)
        self.sample_time=ttk.Label(row,text="0:00 / 0:00")
        self.sample_time.pack(side="left",padx=3)
        repair=ttk.Labelframe(form,text="Mejorar voz",padding=7)
        repair.pack(fill="x",pady=5)
        self.extract_sample=tk.BooleanVar(value=False)
        self.clean_sample=tk.BooleanVar(value=False)
        row=ttk.Frame(repair)
        row.pack(fill="x")
        ttk.Checkbutton(row,text="Extraer voz de música",variable=self.extract_sample).pack(side="left")
        ttk.Checkbutton(row,text="Limpieza de ruido",variable=self.clean_sample).pack(side="left",padx=5)
        self.voice_trim=tk.DoubleVar(value=0)
        self.field_label(repair,"Ajustar volumen de voz","Nivel automático con margen de pico; ajuste del objetivo ±6 dB.")
        ttk.Scale(repair,from_=-6,to=6,variable=self.voice_trim).pack(fill="x")
        self.sample_clip_label=ttk.Label(repair,text="Referencia: primeros 30 s.",wraplength=330)
        self.sample_clip_label.pack(anchor="w")
        row=ttk.Frame(repair)
        row.pack(fill="x",pady=3)
        ttk.Button(row,text="Usar fragmento desde cursor",command=self.choose_sample_start).pack(side="left")
        ttk.Button(row,text="✦ Reparar audio",style="Accent.TButton",command=lambda:self.speak_profile(prepare_only=True)).pack(side="left",padx=4)
        self.prepared_info=ttk.Label(repair,text="Sin muestra preparada",wraplength=330)
        self.prepared_info.pack(anchor="w")
        ttk.Button(repair,text="▶ Escuchar preparada",command=self.play_prepared_voice).pack(anchor="w")
        test=ttk.Labelframe(form,text="Prueba de voz",padding=7)
        test.pack(fill="x",pady=4)
        advanced=ttk.Frame(test)
        self.voice_transcript=ttk.Entry(advanced)
        self.voice_transcript.pack(fill="x")
        ttk.Button(test,text="ⓘ Transcripción opcional",command=lambda:advanced.pack(fill="x",before=self.voice_target) if not advanced.winfo_manager() else advanced.pack_forget()).pack(anchor="w")
        self.voice_target=ttk.Label(test,text="Nueva voz · sin guardar",wraplength=330)
        self.voice_target.pack(anchor="w")
        self.voice_test_language=self.combo(test,"Idioma",list(LANGUAGES),"Idioma de la frase nueva.")
        self.voice_test_text=tk.Text(test,height=3,width=15,wrap="word",background="white",foreground="#22243a",insertbackground="#22243a")
        self.voice_test_text.pack(fill="x",pady=3)
        row=ttk.Frame(test)
        row.pack(fill="x")
        self.voice_speak_button=ttk.Button(row,text="✦ Generar",style="Accent.TButton",command=self.speak_profile)
        self.voice_speak_button.pack(side="left",expand=True,fill="x",padx=(0,3))
        self.save_voice_button=ttk.Button(row,text="✓ Guardar perfil",style="Accent.TButton",command=self.save_voice_profile,state="disabled")
        self.save_voice_button.pack(side="left",expand=True,fill="x")
        self.speech_status=ttk.Label(test,text="Prueba la voz antes de guardarla.",wraplength=330)
        self.speech_status.pack(anchor="w")
        ttk.Label(right,text="Voces guardadas",style="Field.TLabel",font=("Segoe UI",14,"bold")).pack(anchor="w")
        self.voice_list=tk.Listbox(right,height=5,background="white",foreground="#22243a",exportselection=False)
        self.voice_list.pack(fill="x")
        self.voice_list.bind("<<ListboxSelect>>",self.voice_selection_changed)
        row=ttk.Frame(right)
        row.pack(fill="x",pady=3)
        ttk.Button(row,text="Nueva voz",command=self.new_voice).pack(side="left")
        ttk.Button(row,text="▶",command=self.play_voice_profile,width=3).pack(side="left")
        ttk.Button(row,text="↓ WAV",command=self.export_voice_profile).pack(side="left")
        ttk.Button(row,text="Eliminar",command=self.delete_voice_profile).pack(side="left")
        ttk.Button(right,text="↑ Asociar modelo RVC al perfil",command=self.attach_rvc).pack(fill="x",pady=3)
        lab=ttk.Labelframe(right,text="Laboratorio vocal · comparación A/B",padding=5)
        lab.pack(fill="x",pady=4)
        ttk.Button(lab,text="Abrir audio y comparar 20 s",command=self.run_vocal_lab).pack(fill="x")
        self.lab_list=tk.Listbox(lab,height=4,exportselection=False)
        self.lab_list.pack(fill="x")
        self.lab_items=[]
        row=ttk.Frame(lab)
        row.pack(fill="x")
        ttk.Button(row,text="▶ Voz",command=lambda:self.play_lab("voice.wav")).pack(side="left")
        ttk.Button(row,text="▶ Mezcla",command=lambda:self.play_lab("mix.wav")).pack(side="left",padx=3)
        ttk.Button(row,text="Carpeta",command=self.open_lab).pack(side="left")
        row=ttk.Frame(lab)
        row.pack(fill="x")
        ttk.Button(row,text="▶ Original",command=lambda:self.play_lab("original-vocal.wav")).pack(side="left")
        ttk.Button(row,text="▶ Sin nivelar",command=lambda:self.play_lab("raw.wav")).pack(side="left",padx=3)
        ttk.Label(right,text="Frases de prueba",style="Field.TLabel",font=("Segoe UI",14,"bold")).pack(anchor="w",pady=(8,2))
        self.phrase_list=tk.Listbox(right,height=5,background="white",foreground="#22243a",exportselection=False)
        self.phrase_list.pack(fill="both",expand=True)
        self.phrase_list.bind("<<ListboxSelect>>",self.show_phrase_text)
        self.phrase_items=[]
        self.phrase_detail=ttk.Label(right,text="Selecciona una frase.",wraplength=240)
        self.phrase_detail.pack(anchor="w")
        row=ttk.Frame(right)
        row.pack(fill="x",pady=3)
        ttk.Button(row,text="▶ Escuchar",command=self.play_speech).pack(side="left",padx=1)
        ttk.Button(row,text="↓ WAV",command=self.export_speech).pack(side="left",padx=1)
        self.voice_status=ttk.Label(right,text="",wraplength=250)
        self.voice_status.pack(anchor="w")

    def reset_draft(self):
        if self.draft_temp:
            self.draft_temp.cleanup()
        self.draft_temp=None
        self.draft_profile=None
        self.draft_signature=None
        self.prepared_info.configure(text="Sin muestra preparada")
        self.save_voice_button.configure(state="disabled")
        self.refresh_phrases()

    def new_voice(self):
        if self.busy or self.recording.active:
            return
        self.stop_player()
        self.voice_list.selection_clear(0,"end")
        self.reset_draft()
        self.discard_recording()
        self.voice_sample=None
        self.sample_duration=0
        self.sample_start=0
        self.sample_peaks=[]
        self.sample_cursor.set(0)
        self.sample_scale.configure(to=1)
        self.sample_time.configure(text="0:00 / 0:00")
        self.sample_play.configure(text="▶")
        self.draw_sample_wave()
        self.voice_name.delete(0,"end")
        self.voice_transcript.delete(0,"end")
        self.voice_consent.set(False)
        self.extract_sample.set(False)
        self.voice_trim.set(0)
        self.voice_sample_label.configure(text="Graba o importa una referencia autorizada.")
        self.sample_clip_label.configure(text="Referencia: primeros 30 s.")
        self.voice_selection_changed()

    def set_voice_sample(self,path,name,extract=False):
        self.voice_list.selection_clear(0,"end")
        self.reset_draft()
        self.voice_sample=Path(path)
        with wave.open(str(path),"rb") as f:
            self.sample_duration=f.getnframes()/f.getframerate()
        self.sample_peaks=envelope(path,100)
        self.sample_start=0
        self.sample_cursor.set(0)
        self.sample_scale.configure(to=max(1,self.sample_duration))
        self.sample_time.configure(text=f"0:00 / {self.format_time(self.sample_duration*1000)}")
        self.extract_sample.set(extract)
        if extract:
            self.voice_kind.set("Cantada")
        self.voice_sample_label.configure(text=f"{name} · {self.sample_duration:.1f} s")
        self.sample_clip_label.configure(text=f"Referencia: 0:00 – {self.format_time(min(30,self.sample_duration)*1000)}")
        self.draw_sample_wave()
        self.voice_selection_changed()

    def draw_sample_wave(self):
        canvas=self.sample_wave
        canvas.delete("all")
        w,h=canvas.winfo_width(),canvas.winfo_height()
        if not self.sample_peaks or not self.sample_duration:
            return
        a=w*self.sample_start/self.sample_duration
        b=w*min(self.sample_duration,self.sample_start+30)/self.sample_duration
        canvas.create_rectangle(a,0,b,h,fill="#42336b",outline="")
        for n,peak in enumerate(self.sample_peaks):
            x=n*w/len(self.sample_peaks)
            canvas.create_line(x,h/2-peak*h*.44,x,h/2+peak*h*.44,fill="#ea73ca")
        x=w*self.sample_cursor.get()/self.sample_duration
        canvas.create_line(x,0,x,h,fill="white",width=2)

    def sample_wave_seek(self,event):
        if self.sample_duration:
            self.sample_seek(self.sample_duration*event.x/max(1,self.sample_wave.winfo_width()))

    def sample_seek(self,value):
        if not self.voice_sample:
            return
        seconds=max(0,min(self.sample_duration,float(value)))
        self.sample_cursor.set(seconds)
        if self.playing_file==self.voice_sample and self.player.opened:
            self.seek(int(seconds*1000))
        self.sample_time.configure(text=f"{self.format_time(seconds*1000)} / {self.format_time(self.sample_duration*1000)}")
        self.draw_sample_wave()

    def choose_sample_start(self):
        if self.busy or not self.voice_sample:
            return
        self.stop_player()
        self.sample_start=max(0,min(self.sample_cursor.get(),self.sample_duration-5))
        self.reset_draft()
        self.sample_clip_label.configure(text=f"Referencia: {self.format_time(self.sample_start*1000)} – {self.format_time(min(self.sample_duration,self.sample_start+30)*1000)}")
        self.draw_sample_wave()

    def stop_sample(self):
        if self.recording.active:
            self.finish_voice_recording()
        elif self.playing_file==self.voice_sample and self.voice_sample:
            self.stop_player()
            self.sample_cursor.set(0)
            self.sample_play.configure(text="▶")
            self.draw_sample_wave()

    def toggle_sample(self):
        if not self.voice_sample or self.recording.active:
            return
        try:
            if self.player.opened and self.playing_file==self.voice_sample:
                if self.player.send("status noelplayer mode")=="playing":
                    self.player.send("pause noelplayer")
                    self.sample_play.configure(text="▶")
                    return
                if self.sample_cursor.get()>=self.sample_duration-.05:
                    self.player.seek(0)
                self.player.send("play noelplayer")
            else:
                position=self.sample_cursor.get()
                if position>=self.sample_duration-.05:
                    position=0
                self.play_editor_file(self.voice_sample)
                if self.player.opened:
                    self.seek(int(position*1000))
            self.sample_play.configure(text="Ⅱ" if self.player.opened and self.playing_file==self.voice_sample else "▶")
        except OSError as exc:
            messagebox.showerror("Reproducción",str(exc))

    def voice_selection_changed(self,_=None):
        profile=self.selected_profile(silent=True)
        self.voice_target.configure(text="Perfil seleccionado: "+profile["name"] if profile else "Nueva voz · sin guardar")
        self.refresh_phrases()

    def refresh_phrases(self):
        profile=self.selected_profile(silent=True)
        folder=self.voice_root/profile["id"] if profile else Path(self.draft_temp.name)/self.draft_profile["id"] if self.draft_temp and self.draft_profile else None
        self.phrase_items=voice_profiles.phrase_history(folder) if folder else []
        self.phrase_list.delete(0,"end")
        for item in self.phrase_items:
            self.phrase_list.insert("end",item["text"])
        if self.phrase_items:
            self.phrase_list.selection_set(0)
        self.show_phrase_text()
        self.save_voice_button.configure(state="normal" if not profile and self.draft_profile and self.phrase_items else "disabled")

    def show_phrase_text(self,_=None):
        sel=self.phrase_list.curselection()
        self.phrase_detail.configure(text=self.phrase_items[sel[0]]["text"] if sel and sel[0]<len(self.phrase_items) else "Selecciona una frase.")

    def require_voice_models(self,keys):
        mode=self.device_mode
        if voice_engine.binary(RUNTIME,mode,verify=False) and all(voice_engine.model_path(self.models,k).is_file() for k in keys):
            return True
        if messagebox.askyesno("Modelos necesarios","Faltan componentes de voz. ¿Abrir Modelos para instalarlos?"):
            self.show_page("Modelos")
        return False

    def show_music_brief(self):
        dialog=tk.Toplevel(self.w)
        dialog.withdraw()
        dialog.transient(self.w)
        dialog.title("Instrucciones de generación")
        frame=ttk.Frame(dialog,padding=16)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text="Género = ritmo principal · Voz = intérprete · Emoción = expresión · Ambiente = producción.",wraplength=550,style="Field.TLabel").pack(anchor="w")
        ttk.Label(frame,text="ACE-Step recibe el siguiente texto. No son controles acústicos independientes ni garantías. Los perfiles personalizados usan conversión posterior.",wraplength=550).pack(anchor="w",pady=5)
        text=tk.Text(frame,height=8,width=55,wrap="word",background="white",foreground="#22243a")
        text.insert("1.0",self.musical_caption())
        text.configure(state="disabled")
        text.pack(fill="both",expand=True)
        ttk.Button(frame,text="Cerrar",command=dialog.destroy).pack(pady=6)
        center_dialog(dialog,self.w)

    def play_prepared_voice(self):
        if self.draft_temp and self.draft_profile:
            self.play_editor_file(voice_profiles.reference(Path(self.draft_temp.name),self.draft_profile))
        else:
            messagebox.showinfo("Voces","Prepara una muestra primero.")

    def speak_profile(self,prepare_only=False):
        if self.busy or self.recording.active:
            return
        profile=None if prepare_only else self.selected_profile(silent=True)
        if prepare_only and self.selected_profile(silent=True):
            messagebox.showinfo("Voces","Pulsa Nueva voz y graba o importa una muestra para preparar.")
            return
        if not profile and not self.voice_sample:
            messagebox.showinfo("Voces","Graba o importa una voz primero, o selecciona un perfil existente.")
            return
        text=self.voice_test_text.get("1.0","end").strip()
        if not prepare_only and not 1<=len(text)<=400:
            self.speech_status.configure(text="Escribe una frase de hasta 400 caracteres.")
            return
        if not messagebox.askokcancel("Autorización","Confirmo que tengo permiso para procesar y utilizar esta voz.",parent=self.w):
            return
        self.voice_consent.set(True)
        mode=self.device_mode
        if not prepare_only and not self.require_voice_models(("tts",)):
            return
        if not profile and self.extract_sample.get() and not self.require_voice_models(("demucs",)):
            return
        if not profile and self.clean_sample.get() and not self.require_voice_models(("denoise",)):
            return
        if mode!="cpu" and not (self.hardware or {}).get("gpu"):
            messagebox.showinfo("Voz hablada","No se detectó NVIDIA. Selecciona CPU en Configuración.")
            return
        language=LANGUAGES[self.voice_test_language.get()][0]
        source=self.voice_sample
        start=self.sample_start
        extract=self.extract_sample.get()
        kind=self.voice_kind.get()
        transcript=self.voice_transcript.get().strip()
        clean=self.clean_sample.get()
        trim=round(self.voice_trim.get(),1)
        signature=(source,start,extract,kind,transcript,clean,trim)
        if not profile and signature!=self.draft_signature:
            self.stop_player()
            self.reset_draft()
        if not profile and self.draft_temp is None:
            self.draft_temp=tempfile.TemporaryDirectory(prefix="noel-draft-")
        draft_root=Path(self.draft_temp.name) if self.draft_temp else None
        existing=self.draft_profile
        self.speech_status.configure(text="Sintetizando voz…")
        def work():
            current=profile
            root=self.voice_root
            if current is None:
                root=draft_root
                current=existing
                if current is None:
                    with tempfile.TemporaryDirectory(dir=root) as tmp:
                        tmp=Path(tmp)
                        clip=tmp/"clip.wav"
                        voice_profiles.clip_reference(source,clip,start)
                        if extract:
                            self.events.put(("stage","Extrayendo voz de referencia"))
                            clip=voice_engine.isolate_reference(RUNTIME,self.models,mode,clip,tmp,self.cancel)
                        if clean:
                            self.events.put(("stage","Limpiando ruido con DeepFilterNet2"))
                            clip=voice_engine.denoise_reference(RUNTIME,self.models,clip,tmp,self.cancel)
                        leveled=tmp/"leveled.wav"
                        report=voice_engine.normalize_reference(clip,leveled,trim)
                        current=voice_profiles.create_profile(root,leveled,"Borrador",True,kind,transcript)
                        self.events.put(("prepared_info",f"Nivel activo: {report['active_rms_dbfs']:.1f} dBFS · Pico: {report['peak_dbfs']:.1f} dBFS" + (" · Grabación saturada: conviene repetir." if report["clipping_fraction"]>.001 else "")))
                    self.events.put(("draft_profile",(current,signature)))
            if prepare_only:
                return "Muestra preparada; escúchala antes de generar una frase."
            self.events.put(("stage","Qwen3-TTS · sintetizando frase"))
            result=voice_engine.speak(RUNTIME,self.models,voice_profiles.reference(root,current),current,mode,text,language,self.cancel)
            self.events.put(("speech_result",(current["id"],result)))
            return "Frase guardada."
        self.run(work,"Síntesis de voz")

    def speech_file(self):
        selected=self.phrase_list.curselection()
        if selected and selected[0]<len(self.phrase_items):
            return self.phrase_items[selected[0]]["path"]
        self.speech_status.configure(text="Selecciona una frase de prueba.")
        return None

    def play_speech(self):
        path=self.speech_file()
        if path:
            self.play_editor_file(path)

    def export_speech(self):
        source=self.speech_file()
        if source:
            path=filedialog.asksaveasfilename(defaultextension=".wav",filetypes=[("Audio WAV","*.wav")])
            if path:
                try:
                    export_audio(source,path)
                except (OSError,ValueError) as exc:
                    messagebox.showerror("Voz hablada",str(exc))

    def run_vocal_lab(self):
        if self.busy or self.recording.active:
            return
        profile=self.selected_profile()
        if not profile:
            return
        source=filedialog.askopenfilename(filetypes=[("Audio","*.wav *.mp3")])
        if not source:
            return
        if not messagebox.askokcancel("Laboratorio","Confirmo que puedo procesar la canción y la voz. Se compararán los primeros 20 segundos con los modelos instalados; los resultados quedan locales.",parent=self.w):
            return
        ref=voice_profiles.reference(self.voice_root,profile)
        variants=["Equilibrada","Alta fidelidad F16 (prueba C)"]
        variants=[q for q in variants if voice_engine.model_path(self.models,voice_engine.svc_model_key(q)).is_file()]
        if rvc_engine.ready(self.models,verify=False) and (ref.parent/"rvc"/"model.json").is_file():
            variants.append("RVC personalizado")
        if not variants:
            messagebox.showinfo("Laboratorio","Instala al menos un modelo de canto y, para RVC, asocia un checkpoint.")
            return
        self.lab_items=[]
        self.lab_list.delete(0,"end")
        folder=RUNTIME/"vocal-lab"/secrets.token_hex(8)
        mode=self.device_mode
        separator=self.creation_separator
        def work():
            with tempfile.TemporaryDirectory(prefix="noel-lab-") as tmp:
                wav=Path(tmp)/"source.wav"
                voice_profiles.import_audio(source,wav,min_seconds=1)
                result=rvc_engine.laboratory(RUNTIME,self.models,folder,wav,ref,profile,mode,separator,4,variants,self.cancel,
                    lambda s:self.events.put(("stage",s)),lambda label,path,item:self.events.put(("lab_result",(label,path,item))))
            return f"Laboratorio: {sum(x['status']=='ok' for x in result)}/{len(result)} pruebas generadas. Escucha y compara."
        self.run(work,"Laboratorio vocal")

    def play_lab(self,name):
        selected=self.lab_list.curselection()
        if selected:
            folder,item=self.lab_items[selected[0]]
            if name=="original-vocal.wav":
                self.play_editor_file(folder.parent/name)
            elif item["status"]=="ok":
                self.play_editor_file(folder/name)
            else:
                messagebox.showinfo("Laboratorio",item.get("error","Prueba fallida."),parent=self.w)

    def open_lab(self):
        selected=self.lab_list.curselection()
        if selected:
            os.startfile(self.lab_items[selected[0]][0].parent)

    def refresh_voices(self):
        old=self.voice.get()
        previous=self.edit_target_voice.get()
        selected=self.selected_profile(silent=True)
        items=voice_profiles.profiles(self.voice_root)
        self.voice_profiles={"Perfil · "+p["name"]:p for p in items}
        self.voice.configure(values=[v for v in VOICES if v!="Instrumental"]+list(self.voice_profiles))
        self.voice.set(old if old in self.voice["values"] else "Automática")
        self.edit_target_voice.configure(values=["Original / automática",*self.voice_profiles])
        self.edit_target_voice.set(previous if previous in self.edit_target_voice["values"] else "Original / automática")
        self.voice_list.delete(0,"end")
        for index,(label,p) in enumerate(self.voice_profiles.items()):
            self.voice_list.insert("end",f"{p['name']} · {p['kind']} · {p['seconds']:.1f} s"+(" · RVC" if (self.voice_root/p["id"]/"rvc"/"model.json").is_file() else ""))
            if selected and p["id"]==selected["id"]:
                self.voice_list.selection_set(index)
        self.voice_selection_changed()

    def selected_profile(self,silent=False):
        selected=self.voice_list.curselection()
        items=list(self.voice_profiles.values())
        if selected and selected[0]<len(items):
            return items[selected[0]]
        if not silent:
            messagebox.showinfo("Voces","Crea una voz de prueba o selecciona un perfil existente.")
        return None

    def discard_recording(self):
        if self.voice_record_timer:
            self.w.after_cancel(self.voice_record_timer)
            self.voice_record_timer=None
        try:
            self.recording.close()
        except OSError:
            pass
        if self.voice_temp:
            self.voice_temp.cleanup()
            self.voice_temp=None

    def start_voice_recording(self):
        if self.busy or self.recording.active:
            return
        if not messagebox.askokcancel("Autorización","Confirmo que tengo permiso para grabar esta voz.",parent=self.w):
            return
        self.voice_consent.set(True)
        self.stop_player()
        self.voice_list.selection_clear(0,"end")
        self.reset_draft()
        self.discard_recording()
        self.voice_sample=None
        self.sample_duration=0
        self.sample_start=0
        self.sample_peaks=[]
        self.sample_cursor.set(0)
        self.sample_scale.configure(to=1)
        self.sample_time.configure(text="0:00 / 0:00")
        self.sample_play.configure(text="▶")
        self.draw_sample_wave()
        self.extract_sample.set(False)
        self.voice_selection_changed()
        self.voice_transcript.delete(0,"end")
        self.voice_temp=tempfile.TemporaryDirectory(prefix="noel-voice-")
        try:
            self.recording.start()
            self.record_start=time.monotonic()
            self.record_button.configure(state="disabled")
            self.record_tick()
        except (OSError,ValueError) as exc:
            self.discard_recording()
            self.record_button.configure(state="normal")
            messagebox.showerror("Micrófono",str(exc))

    def record_tick(self):
        self.voice_record_timer=None
        elapsed=time.monotonic()-self.record_start
        self.voice_sample_label.configure(text=f"Grabando… {int(elapsed)} / 30 s")
        if elapsed>=30:
            self.finish_voice_recording()
        elif self.recording.active:
            self.voice_record_timer=self.w.after(200,self.record_tick)

    def finish_voice_recording(self):
        if not self.recording.active:
            return
        if self.voice_record_timer:
            self.w.after_cancel(self.voice_record_timer)
            self.voice_record_timer=None
        try:
            path=Path(self.voice_temp.name)/"sample.wav"
            self.recording.stop(path)
            self.set_voice_sample(path,"Grabación de micrófono")
        except OSError as exc:
            messagebox.showerror("Micrófono",str(exc))
        finally:
            self.record_button.configure(state="normal")

    def import_voice_sample(self):
        if self.busy or self.recording.active:
            return
        path=filedialog.askopenfilename(filetypes=[("Audio MP3 / WAV","*.mp3 *.wav")])
        if not path:
            return
        self.new_voice()
        self.voice_temp=tempfile.TemporaryDirectory(prefix="noel-voice-")
        target=Path(self.voice_temp.name)/"sample.wav"
        def work():
            voice_profiles.import_audio(path,target)
            self.events.put(("sample_ready",(target,Path(path).name,False)))
            return "Audio importado."
        self.run(work,"Importando audio")

    def save_voice_profile(self):
        if self.busy or self.recording.active or not self.draft_profile or self.selected_profile(silent=True):
            return
        if not self.voice_consent.get():
            messagebox.showinfo("Voces","Prueba primero la voz y confirma la autorización.")
            return
        signature=(self.voice_sample,self.sample_start,self.extract_sample.get(),self.voice_kind.get(),self.voice_transcript.get().strip(),self.clean_sample.get(),round(self.voice_trim.get(),1))
        if signature!=self.draft_signature:
            messagebox.showinfo("Voces","La referencia cambió. Genera una nueva prueba antes de guardar.")
            return
        name=self.voice_name.get()
        profile=self.draft_profile
        root=Path(self.draft_temp.name)
        def work():
            data=voice_profiles.commit_draft(self.voice_root,root,profile,name)
            self.events.put(("voice_profile",data))
            return "Perfil vocal guardado."
        self.run(work,"Guardando voz")

    def play_voice_profile(self):
        profile=self.selected_profile()
        if profile:
            try:
                self.play_editor_file(voice_profiles.reference(self.voice_root,profile))
            except (OSError,ValueError) as exc:
                messagebox.showerror("Voces",str(exc))

    def export_voice_profile(self):
        profile=self.selected_profile()
        if not profile:
            return
        path=filedialog.asksaveasfilename(defaultextension=".wav",filetypes=[("Audio WAV","*.wav")])
        if path:
            try:
                export_audio(voice_profiles.reference(self.voice_root,profile),path,"wav")
            except (OSError,ValueError) as exc:
                messagebox.showerror("Voces",str(exc))

    def delete_voice_profile(self):
        if self.busy or self.recording.active:
            return
        profile=self.selected_profile()
        if profile and messagebox.askyesno("Voces","¿Eliminar este perfil local? Las canciones ya generadas se conservan."):
            try:
                self.stop_player()
                voice_profiles.remove_profile(self.voice_root,profile)
                self.refresh_voices()
            except (OSError,ValueError) as exc:
                messagebox.showerror("Voces",str(exc))

    def transfer_voice_model(self,key,export=False):
        if self.busy:
            return
        name,size,digest,_=voice_engine.MODELS[key]
        installed=voice_engine.model_path(self.models,key)
        if export:
            folder=filedialog.askdirectory(title="Guardar copia de "+Path(name).name)
            if not folder:
                return
            source,destination=installed,Path(folder)/Path(name).name
        else:
            chosen=filedialog.askopenfilename(title="Cargar "+Path(name).name,filetypes=[("Modelo","*"+Path(name).suffix)])
            if not chosen:
                return
            source,destination=Path(chosen),installed
        if source.resolve()==destination.resolve():
            return
        if destination.exists() and not messagebox.askyesno("Modelo","¿Reemplazar el archivo si la copia es válida?",parent=self.w):
            return
        def work():
            voice_engine.copy_verified_weight(source,destination,size,digest,self.cancel,
                lambda n:self.events.put(("progress",(Path(name).name,n,size))))
            return "Modelo copiado y verificado."
        self.run(work,"Guardar modelo" if export else "Cargar modelo",download=True)

    def install_rvc(self,local=False):
        if self.busy:
            return
        source=None
        if local:
            source=filedialog.askopenfilename(filetypes=[("RVC GGUF","*.gguf")])
            if not source:
                return
        if not messagebox.askokcancel("RVC","Consultar la revisión fija de Hugging Face y verificar el SHA-256 del modelo. La descarga puede ocupar varios GB. ¿Continuar?",parent=self.w):
            return
        mode=self.device_mode
        def work():
            rvc_engine.install(self.models,self.cancel,lambda n,b,t:self.events.put(("progress",(n,b,t))),source)
            voice_engine.install(RUNTIME,self.models,mode,self.cancel,lambda n,b,t:self.events.put(("progress",(n,b,t))),keys=())
            self.events.put(("rvc_inventory",True))
            return "RVC descargado/cargado y verificado."
        self.run(work,"Instalación RVC",download=True)

    def export_rvc(self):
        if self.busy or not rvc_engine.ready(self.models,verify=False):
            return
        folder=filedialog.askdirectory(title="Guardar copia del modelo RVC")
        if not folder:
            return
        source=rvc_engine.package_path(self.models)
        dest=Path(folder)/source.name
        if dest.resolve()==source.resolve() or dest.exists():
            return
        meta=json.loads(rvc_engine.manifest_path(self.models).read_text("utf-8"))
        self.run(lambda:voice_engine.copy_verified_weight(source,dest,meta["size"],meta["sha256"],self.cancel,lambda n:self.events.put(("progress",(source.name,n,meta["size"])))) or "Copia verificada.","Guardar RVC",download=True)

    def attach_rvc(self):
        if self.busy:
            return
        profile=self.selected_profile()
        if not profile:
            return
        checkpoint=filedialog.askopenfilename(title="Modelo RVC entrenado y de confianza",filetypes=[("RVC","*.pth *.pt")])
        if not checkpoint:
            return
        index=filedialog.askopenfilename(title="Índice correspondiente (Cancelar para omitir)",filetypes=[("Índice FAISS","*.index")])
        if not messagebox.askokcancel("Autorización","Confirmo que la voz es propia o autorizada y que el checkpoint e índice proceden de una fuente de confianza.",parent=self.w):
            return
        def work():
            rvc_engine.attach(self.voice_root,profile,checkpoint,index,True,self.cancel)
            self.events.put(("rvc_attached",None))
            return "Modelo entrenado asociado al perfil."
        self.run(work,"Importar voz RVC")

    def install_voice_components(self,purpose="singing"):
        if self.busy or self.recording.active:
            return
        mode=self.device_mode
        keys=(purpose,) if purpose in voice_engine.MODELS else voice_engine.singing_keys(self.svc_quality)
        total=sum(voice_engine.MODELS[k][1] for k in keys)+sum(x[1] for x in voice_engine.ASSETS[voice_engine.kind(mode)])
        if not messagebox.askyesno("Componentes vocales",f"Descargar desde Hugging Face y GitHub hasta {total/1e9:.2f} GB para {DEVICES[mode]}? Se verifican los archivos. Modelos de terceros sujetos a sus licencias."):
            return
        def work():
            voice_engine.install(RUNTIME,self.models,mode,self.cancel,lambda n,b,t:self.events.put(("progress",(n,b,t))),keys=keys)
            self.events.put(("voice_components","Componentes descargados y verificados. Inferencia experimental."))
            if purpose=="tts":
                self.events.put(("speech_status","Qwen3-TTS instalado. Puedes generar una frase."))
            return "Componentes vocales instalados."
        self.run(work,"Instalación vocal",download=True)

    def voice_precheck(self,profile=None):
        mode=self.device_mode
        ready=rvc_engine.ready(self.models,verify=False) if self.vocal_engine=="rvc" else voice_engine.model_path(self.models,voice_engine.svc_model_key(self.svc_quality)).is_file()
        if not voice_engine.binary(RUNTIME,mode,verify=False) or not voice_engine.model_path(self.models,self.creation_separator).is_file() or not ready:
            messagebox.showinfo("Voces","Instala el separador y motor vocal elegidos desde Modelos.")
            self.show_page("Modelos")
            return False
        if self.vocal_engine=="rvc":
            try:
                rvc_engine.attachment(voice_profiles.reference(self.voice_root,profile),profile,verify=False)
            except (OSError,ValueError,TypeError,KeyError):
                messagebox.showinfo("Voces","Asocia primero un modelo RVC entrenado al perfil seleccionado.",parent=self.w)
                return False
        info=self.hardware or {}
        gpu=info.get("gpu") or {}
        if mode!="cpu" and not gpu:
            messagebox.showinfo("Voces","No se detectó NVIDIA. Ajusta el procesador en Configuración.")
            self.show_page("Configuración")
            return False
        if self.vocal_engine=="seed" and voice_engine.svc_model_key(self.svc_quality)=="seed_f16" and not messagebox.askyesno("Seed-VC F16","F16 es experimental y consume más memoria. Prueba primero 15–30 segundos. No se cambiará automáticamente a Q8. ¿Continuar?",parent=self.w):
            return False
        if mode=="cpu" or (gpu.get("free_mib") or 0)<6000 or (info.get("ram_available") or 0)<6*2**30:
            return messagebox.askyesno("Recursos de conversión vocal","La conversión puede tardar mucho o agotar memoria. Recomendamos una prueba de 15–30 segundos. ¿Continuar?")
        return True

    def apply_voice_result(self,result,profile,title=None):
        source=self.runs/result["version"]/"song.wav"
        request=json.loads(source.with_name("version.json").read_text("utf-8"))["request"]
        return voice_engine.convert(RUNTIME,self.models,self.runs,source,voice_profiles.reference(self.voice_root,profile),
                                    profile,self.device_mode,self.cancel,lambda s:self.events.put(("stage",s)),request,title,quality_mode=self.svc_quality,separator=self.creation_separator,engine=self.vocal_engine)

    def replace_editor_voice(self):
        if self.busy or not self.edit_source or not self.edit_consent.get():
            messagebox.showinfo("Editor musical","Selecciona un MP3 o WAV y confirma la autorización.")
            return
        profile=self.voice_profiles.get(self.edit_target_voice.get())
        if not profile:
            messagebox.showinfo("Editor musical","Selecciona un perfil vocal guardado.")
            return
        if not self.voice_precheck(profile):
            return
        source=self.edit_source
        # Preserve original metadata only if it belongs to the selected source; never substitute edited lyrics.
        request=None
        manifest=source.with_name("version.json")
        if source.parent.parent==self.runs and manifest.is_file():
            request=json.loads(manifest.read_text("utf-8"))["request"]
        interval=None
        if self.edit_mode.get()==editor.MODES["repaint"]:
            try:
                interval=(float(self.edit_start.get()),float(self.edit_end.get()))
                voice_engine.interval_frames(*interval,48000,round(self.edit_duration_seconds*48000))
            except ValueError as exc:
                messagebox.showerror("Editor musical",str(exc))
                return
        def work():
            args=(RUNTIME,self.models,self.runs,source,voice_profiles.reference(self.voice_root,profile),profile,self.device_mode,self.cancel,lambda s:self.events.put(("stage",s)))
            result=voice_engine.convert_interval(*args,*interval,request,quality_mode=self.svc_quality,separator=self.creation_separator,engine=self.vocal_engine) if interval else voice_engine.convert(*args,request,quality_mode=self.svc_quality,separator=self.creation_separator,engine=self.vocal_engine)
            self.events.put(("edited",result["version"]))
            return "Nueva versión vocal guardada. "+result.get("voice_warning","")
        self.run(work,"Edición musical")

    def apply_existing_voice(self,library=False):
        if self.busy or self.recording.active:
            return
        profile=self.selected_profile()
        if not profile:
            return
        request=None
        title=None
        if library:
            selection=self.history.curselection()
            if not selection:
                messagebox.showinfo("Voces","Selecciona una canción en la biblioteca primero.")
                return
            index=selection[0]
            source=self.files[index]
            request=json.loads(source.with_name("version.json").read_text("utf-8"))["request"]
            title=self.song_data[index]["title"]
        else:
            path=filedialog.askopenfilename(filetypes=[("WAV PCM","*.wav")])
            if not path:
                return
            source=Path(path)
        if not messagebox.askyesno("Voces","¿Confirmas que tienes autorización sobre la grabación de origen y la voz elegida?"):
            return
        if not self.voice_precheck(profile):
            return
        def work():
            result=voice_engine.convert(RUNTIME,self.models,self.runs,source,voice_profiles.reference(self.voice_root,profile),
                                        profile,self.device_mode,self.cancel,lambda s:self.events.put(("stage",s)),request,title,quality_mode=self.svc_quality,separator=self.creation_separator,engine=self.vocal_engine)
            self.events.put(("song",("Conversión vocal lista",result["version"])))
            return "Nueva versión vocal guardada."
        self.run(work,"Conversión vocal")

    def build_editor(self,parent):
        ttk.Label(parent,text="Editor musical",font=("Segoe UI",22,"bold")).pack(anchor="w")
        self.edit_source=None
        self.edit_duration_seconds=0
        self.edit_peaks=[]
        self.edit_cursor=0.
        self.stem_results={}
        self.stem_labels={}
        self.stem_separator={}
        self.stem_precision={}
        self.stem_temp=None
        self.selected_lyric_index=None
        self.lyric_segments=[]
        self.edit_temp=None
        self.edit_result_path=None
        self.edit_result_peaks=[]
        self.edit_result_cursor=0.
        self.edit_result_seconds=0.
        self.edit_source_label=ttk.Label(parent,text="Abre un MP3 o WAV propio o autorizado.")
        self.edit_source_label.pack(anchor="w")
        self.edit_wave=tk.Canvas(parent,height=64,background="#25204b",highlightthickness=0)
        self.edit_wave.pack(fill="x",pady=(3,5))
        self.edit_wave.bind("<Configure>",lambda _:self.draw_edit_wave())
        self.edit_wave.bind("<Button-1>",self.seek_edit_wave)
        row=ttk.Frame(parent)
        row.pack(fill="x",pady=4)
        ttk.Button(row,text="↥ Abrir MP3 / WAV",style="Accent.TButton",command=self.pick_edit_source).pack(side="left",padx=3)
        ttk.Button(row,text="▶",width=4,command=lambda:self.toggle_editor_audio(self.edit_source)).pack(side="left",padx=3)
        ttk.Button(row,text="⏸",width=4,command=lambda:self.pause_editor_audio(self.edit_source)).pack(side="left",padx=3)
        self.edit_clock=ttk.Label(row,text="0:00 / 0:00")
        self.edit_clock.pack(side="left",padx=5)
        self.repaint_box=ttk.Frame(row)
        self.repaint_box.pack(side="right")
        self.edit_start=ttk.Entry(self.repaint_box,width=7)
        self.edit_start.insert(0,"0")
        ttk.Button(self.repaint_box,text="Inicio",command=lambda:self.mark_edit("start")).pack(side="left")
        self.edit_start.pack(side="left",padx=2)
        ttk.Button(self.repaint_box,text="Fin",command=lambda:self.mark_edit("end")).pack(side="left")
        self.edit_end=ttk.Entry(self.repaint_box,width=7)
        self.edit_end.insert(0,"10")
        self.edit_end.pack(side="left",padx=2)
        self.edit_start.bind("<KeyRelease>",lambda _:self.draw_edit_wave())
        self.edit_end.bind("<KeyRelease>",lambda _:self.draw_edit_wave())
        split=ttk.Frame(parent)
        split.pack(fill="both",expand=True)
        split.columnconfigure(0,weight=3,uniform="editor")
        split.columnconfigure(1,weight=2,uniform="editor")
        split.rowconfigure(0,weight=1)
        scroll=ScrollFrame(split,auto_hide=True)
        scroll.grid(row=0,column=0,sticky="nsew",padx=(0,8))
        form=scroll.inner
        right=ttk.Frame(split,padding=5)
        right.grid(row=0,column=1,sticky="nsew")
        self.edit_mode=self.combo(form,"Operación",list(editor.MODES.values()),"Repaint modifica un intervalo; las otras operaciones regeneran audio.")
        self.edit_mode.bind("<<ComboboxSelected>>",self.update_editor)
        self.edit_explanation=ttk.Label(form,wraplength=320)
        self.edit_explanation.pack(anchor="w",pady=3)
        self.field_label(form,"Descripción musical","Describe el estilo a conservar o el nuevo arreglo.")
        self.edit_caption=ttk.Entry(form)
        self.edit_caption.insert(0,"Preserve the musical arrangement, rhythm, melody and vocal character of the reference")
        self.edit_caption.pack(fill="x")
        row=ttk.Frame(form)
        row.pack(fill="x",pady=5)
        self.recognize_button=ttk.Button(row,text="✦ Reconocer letra",command=self.recognize_editor_lyrics)
        self.recognize_button.pack(side="left")
        self.asr_mode=ttk.Combobox(row,values=("Rápido · 10 s","Preciso · palabras y frases"),state="readonly",width=26)
        self.asr_mode.set("Rápido · 10 s")
        self.asr_mode.pack(side="left",padx=5,fill="x",expand=True)
        self.original_lyrics=tk.Text(form,height=4,width=12,wrap="word",background="white",foreground="#22243a")
        self.lyric_segment_list=tk.Listbox(form,height=6,width=12,exportselection=False,background="white",foreground="#22243a",selectbackground="#e9d7f3",selectforeground="#22243a")
        self.lyric_segment_list.bind("<<ListboxSelect>>",self.select_lyric_segment)
        self.edit_line_label=ttk.Label(form,text="Letra nueva · selecciona un fragmento para editarlo",style="Field.TLabel")
        self.edit_line_label.pack(anchor="w",pady=3)
        lyric_frame=ttk.Frame(form)
        lyric_frame.pack(fill="both",expand=True)
        self.edit_lyrics=tk.Text(lyric_frame,height=5,width=12,wrap="word",background="white",foreground="#22243a",insertbackground="#22243a")
        scrollbar=ttk.Scrollbar(lyric_frame,command=self.edit_lyrics.yview)
        self.edit_lyrics.configure(yscrollcommand=lambda a,b:self.auto_text_scroll(scrollbar,self.edit_lyrics,a,b))
        self.edit_lyrics.pack(side="left",fill="both",expand=True)
        self.lyric_frame=lyric_frame
        options=ttk.Frame(form)
        options.pack(fill="x")
        options.columnconfigure(0,weight=1,uniform="editopts")
        options.columnconfigure(1,weight=1,uniform="editopts")
        left,rightopts=ttk.Frame(options),ttk.Frame(options)
        left.grid(row=0,column=0,sticky="ew",padx=(0,4))
        rightopts.grid(row=0,column=1,sticky="ew")
        self.edit_language=self.combo(left,"Idioma",list(LANGUAGES),"Idioma del canto.")
        self.edit_target_voice=self.combo(rightopts,"Voz",["Original / automática"],"Referencia aproximada o perfil guardado.")
        self.cover_box=ttk.Frame(form)
        self.edit_fidelity=self.combo(self.cover_box,"Fidelidad a la referencia",list(editor.FIDELITY),"Alta puede dificultar el cambio de letra.")
        self.edit_fidelity.set("Equilibrada")
        self.voice_box=ttk.Frame(form)
        ttk.Label(self.voice_box,text="Duración de nueva canción (segundos)").pack(anchor="w")
        self.edit_duration=ttk.Entry(self.voice_box,width=12)
        self.edit_duration.insert(0,"30")
        self.edit_duration.pack(anchor="w")
        self.exact_pcm=tk.BooleanVar(value=True)
        self.edit_consent=tk.BooleanVar(value=False)
        self.edit_button=ttk.Button(right,text="✦ Generar edición",style="Generate.TButton",command=lambda:self.refresh_then(self.run_editor))
        self.edit_button.pack(fill="x",pady=6)
        # Hidden until the underlying experimental workflows pass listening tests.
        self.replace_voice_button=ttk.Button(right,command=self.replace_editor_voice)
        self.residual_button=ttk.Button(right,command=self.edit_lyrics_on_backing)
        ttk.Label(right,text="Resultado de la edición",style="Field.TLabel",font=("Segoe UI",14,"bold")).pack(anchor="w",pady=5)
        self.edit_result_wave=tk.Canvas(right,height=100,background="#25204b",highlightthickness=0)
        self.edit_result_wave.pack(fill="x")
        self.edit_result_wave.bind("<Configure>",lambda _:self.draw_result_wave())
        self.edit_result_wave.bind("<Button-1>",self.seek_result_wave)
        row=ttk.Frame(right)
        row.pack(fill="x",pady=4)
        ttk.Button(row,text="▶",width=5,command=lambda:self.toggle_editor_audio(self.edit_result_path)).pack(side="left",padx=3)
        ttk.Button(row,text="⏸",width=5,command=lambda:self.pause_editor_audio(self.edit_result_path)).pack(side="left",padx=3)
        self.edit_result_clock=ttk.Label(row,text="0:00 / 0:00")
        self.edit_result_clock.pack(side="left")
        self.edit_status=ttk.Label(right,text="La edición es experimental. El archivo original no se sobrescribe.",wraplength=220)
        self.edit_status.pack(anchor="w",pady=6)
        self.update_editor()

    def update_editor(self,_=None):
        mode=next(k for k,v in editor.MODES.items() if v==self.edit_mode.get())
        for box in (self.cover_box,self.voice_box):
            box.pack_forget()
        if mode=="cover":
            self.cover_box.pack(fill="x",pady=3)
        elif mode=="voice":
            self.voice_box.pack(fill="x",pady=3)
        if mode=="repaint":
            self.repaint_box.pack(side="right")
        else:
            self.repaint_box.pack_forget()
        self.edit_explanation.configure(text={
            "cover":"Regenera la mezcla con referencia; la pista y voz pueden cambiar.",
            "repaint":"Edita el intervalo; el audio fuera del tramo se conserva.",
            "voice":"Crea música nueva con referencia vocal de 1–30 s; el timbre es aproximado."
        }[mode])
        self.edit_consent.set(False)
        if mode!="repaint" and self.selected_lyric_index is not None:
            self.selected_lyric_index=None
            self.lyric_segment_list.selection_clear(0,"end")
            self.edit_line_label.configure(text="Letra completa de la canción")
            self.copy_original_lyrics()

    def build_extraction(self,parent,kind,title):
        ttk.Label(parent,text=title,font=("Segoe UI",22,"bold")).pack(anchor="w")
        ttk.Label(parent,text="Abre un audio autorizado. La separación es una estimación.",wraplength=560).pack(anchor="w",pady=4)
        row=ttk.Frame(parent)
        row.pack(fill="x")
        ttk.Button(row,text="↥ Abrir MP3 / WAV",style="Accent.TButton",command=self.pick_edit_source).pack(side="left",padx=3)
        ttk.Button(row,text="▶",width=4,command=lambda:self.toggle_editor_audio(self.edit_source)).pack(side="left")
        ttk.Button(row,text="⏸",width=4,command=lambda:self.pause_editor_audio(self.edit_source)).pack(side="left")
        label=ttk.Label(parent,text="Sin audio cargado")
        label.pack(anchor="w",pady=8)
        self.stem_labels[kind]=label
        self.stem_separator[kind]=self.combo(parent,"Modelo de separación",list(voice_engine.SEPARATORS),"HTDemucs es el predeterminado. BS-RoFormer es experimental.")
        self.stem_separator[kind].set("HTDemucs Q8")
        self.stem_precision[kind]=self.combo(parent,"Precisión BS-RoFormer",list(voice_engine.ROFORMER_PRECISION),"Solo BS-RoFormer: más solapamientos pueden mejorar las transiciones, con más tiempo.")
        self.stem_precision[kind].set("Alta (4)")
        self.stem_precision[kind].configure(state="disabled")
        def update_precision(_=None):
            self.stem_precision[kind].configure(state="readonly" if voice_engine.SEPARATORS[self.stem_separator[kind].get()]=="roformer" else "disabled")
        self.stem_separator[kind].bind("<<ComboboxSelected>>",update_precision)
        if kind=="instrumental":
            self.stem_method=self.combo(parent,"Reconstrucción instrumental",["Separar instrumentos","Conservar mezcla menos voz"],"La segunda opción resta la voz estimada del original. Puede conservar sonidos suaves, pero también restos vocales.")
        ttk.Button(parent,text="✦ "+title,style="Generate.TButton",command=lambda:self.extract_editor_stem(kind)).pack(fill="x",pady=10)
        row=ttk.Frame(parent)
        row.pack(fill="x",pady=4)
        ttk.Button(row,text="▶ Escuchar",command=lambda:self.toggle_editor_audio(self.stem_results.get(kind))).pack(side="left",padx=3)
        ttk.Button(row,text="⏸",command=lambda:self.pause_editor_audio(self.stem_results.get(kind))).pack(side="left",padx=3)
        for fmt in ("mp3","wav"):
            ttk.Button(row,text="↓ "+fmt.upper(),command=lambda f=fmt:self.export_stem(kind,f)).pack(side="left",padx=3)
        if kind=="vocals":
            ttk.Button(parent,text="✦ Crear perfil con esta voz",style="Accent.TButton",command=self.profile_from_stem).pack(anchor="w",pady=8)
        ttk.Label(parent,text="Vista previa temporal. Exporta únicamente cuando desees guardar el archivo.",wraplength=500).pack(anchor="w",pady=5)

    def export_stem(self,kind,fmt):
        if self.busy:
            return
        source=self.stem_results.get(kind)
        if not source or not source.is_file():
            messagebox.showinfo("Extracción","Genera primero una pista.")
            return
        dest=filedialog.asksaveasfilename(defaultextension="."+fmt,filetypes=[("Audio "+fmt.upper(),"*."+fmt)])
        if dest:
            self.run(lambda:export_audio(source,dest,fmt),"Exportación "+fmt.upper())

    def profile_from_stem(self):
        if self.busy or self.recording.active:
            return
        source=self.stem_results.get("vocals")
        if not source or not source.is_file():
            messagebox.showinfo("Voces","Extrae primero la voz.")
            return
        if not messagebox.askokcancel("Autorización","Confirmo que tengo permiso para crear un perfil reutilizable con esta voz.",parent=self.w):
            return
        self.new_voice()
        self.voice_temp=tempfile.TemporaryDirectory(prefix="noel-voice-")
        target=Path(self.voice_temp.name)/"sample.wav"
        shutil.copyfile(source,target)
        self.show_page("Voces")
        self.set_voice_sample(target,"Voz extraída",False)
        self.voice_kind.set("Cantada")
        self.voice_name.insert(0,"Voz extraída")
        self.voice_consent.set(True)

    def toggle_editor_audio(self,path):
        if not path:
            return
        try:
            if self.playing_file==path and self.player.opened:
                pos=int(self.player.send("status noelplayer position"))
                duration=int(self.player.send("status noelplayer length"))
                if pos>=duration:
                    self.seek(0)
                self.player.send("play noelplayer")
            else:
                self.play_editor_file(path)
                if path==self.edit_source and self.playing_file==path:
                    self.seek(int(self.edit_cursor*1000))
        except OSError as exc:
            messagebox.showerror("Reproducción",str(exc))

    def pause_editor_audio(self,path):
        if path and self.playing_file==path and self.player.opened:
            try:
                if self.player.send("status noelplayer mode")=="playing":
                    self.player.send("pause noelplayer")
            except OSError as exc:
                messagebox.showerror("Reproducción",str(exc))

    def draw_result_wave(self):
        canvas=self.edit_result_wave
        canvas.delete("all")
        w,h=canvas.winfo_width(),canvas.winfo_height()
        for i,peak in enumerate(self.edit_result_peaks):
            x=i*w/max(1,len(self.edit_result_peaks))
            canvas.create_line(x,h/2-peak*h*.45,x,h/2+peak*h*.45,fill="#e966bf")
        if self.edit_result_path and self.edit_result_seconds:
            x=w*self.edit_result_cursor/self.edit_result_seconds
            canvas.create_line(x,0,x,h,fill="white")
            self.edit_result_clock.configure(text=f"{self.format_time(self.edit_result_cursor*1000)} / {self.format_time(self.edit_result_seconds*1000)}")

    def seek_result_wave(self,event):
        if self.edit_result_path and self.playing_file==self.edit_result_path:
            self.seek(int(self.edit_result_seconds*1000*max(0,min(1,event.x/max(1,self.edit_result_wave.winfo_width())))))

    def set_edit_source(self,path,lyrics=None,caption=None,display_name=None):
        try:
            _,duration,_=editor.read_wav(path)
        except Exception as exc:
            messagebox.showerror("Editor musical",str(exc))
            return
        previous=self.edit_source
        if previous and self.edit_temp and previous.parent==Path(self.edit_temp.name) and previous!=Path(path):
            if self.playing_file==previous:
                self.stop_player()
            previous.unlink(missing_ok=True)
        self.edit_source=Path(path)
        self.edit_duration_seconds=duration
        self.edit_peaks=envelope(self.edit_source,200)
        self.edit_cursor=0.
        for stem_path in self.stem_results.values():
            if self.playing_file==stem_path:
                self.stop_player()
            stem_path.unlink(missing_ok=True)
        self.stem_results.clear()
        self.lyric_segments=[]
        self.selected_lyric_index=None
        self.edit_line_label.configure(text="Letra nueva · selecciona un fragmento para editarlo")
        self.lyric_segment_list.delete(0,"end")
        self.edit_consent.set(False)
        label=f"{display_name or self.edit_source.name} · {duration:.2f} s"
        self.edit_source_label.configure(text=label)
        for widget in self.stem_labels.values():
            widget.configure(text=label)
        self.original_lyrics.pack_forget()
        self.lyric_segment_list.pack_forget()
        self.edit_result_path=None
        self.edit_result_peaks=[]
        self.edit_result_seconds=0.
        self.edit_result_clock.configure(text="0:00 / 0:00")
        self.draw_result_wave()
        self.original_lyrics.delete("1.0","end")
        self.original_lyrics.insert("1.0",lyrics or "")
        self.edit_lyrics.delete("1.0","end")
        self.edit_lyrics.insert("1.0",lyrics or "")
        if caption:
            self.edit_caption.delete(0,"end")
            self.edit_caption.insert(0,caption)
        self.edit_end.delete(0,"end")
        self.edit_end.insert(0,str(min(10, duration)))
        self.edit_start.delete(0,"end")
        self.edit_start.insert(0,"0")
        self.draw_edit_wave()

    def pick_edit_source(self):
        if self.busy or self.recording.active:
            return
        path=filedialog.askopenfilename(filetypes=[("Audio MP3 / WAV","*.mp3 *.wav")])
        if not path:
            return
        if Path(path).suffix.lower()==".wav":
            self.set_edit_source(path)
            return
        if self.edit_temp is None:
            self.edit_temp=tempfile.TemporaryDirectory(prefix="noel-editor-")
        target=Path(self.edit_temp.name)/(secrets.token_hex(8)+".wav")
        def work():
            try:
                voice_profiles.import_audio(path,target,sample_rate=48000,min_seconds=1)
            except ImportError as exc:
                raise RuntimeError("Falta miniaudio. Aplica el paquete oficial de actualización con ui-wheels.") from exc
            self.events.put(("editor_import",(target,Path(path).name)))
            return "MP3 importado como WAV PCM; el archivo original no se modificó."
        self.run(work,"Importación de audio")

    def pick_library_source(self):
        if self.busy:
            return
        if not self.history.curselection():
            messagebox.showinfo("Editor musical","Selecciona primero una canción en Inicio o Crear música.")
            return
        index=self.history.curselection()[0]
        path=self.files[index]
        manifest=json.loads(path.with_name("version.json").read_text("utf-8"))
        request=manifest["request"]
        self.set_edit_source(path,request.get("lyrics",""),request.get("caption",""))

    def recognize_editor_lyrics(self):
        if self.busy or not self.edit_source or self.recording.active:
            return
        if not messagebox.askokcancel("Autorización","Confirmo que tengo permiso para reconocer la letra de esta canción.",parent=self.w):
            return
        precise=self.asr_mode.get().startswith("Preciso")
        if not self.require_voice_models(("demucs","asr","aligner") if precise else ("demucs","asr")):
            return
        if self.original_lyrics.get("1.0","end-1c").strip() and not messagebox.askyesno("Reconocer letra","¿Reemplazar el texto original editable con el reconocimiento?"):
            return
        source=self.edit_source
        language=LANGUAGES[self.edit_language.get()][0]
        if precise and (not language or language=="auto"):
            messagebox.showinfo("Reconocimiento","Selecciona el idioma de la canción.",parent=self.w)
            return
        device=self.device_mode
        def work():
            result=voice_engine.transcribe_lyrics(RUNTIME,self.models,device,source,language,self.cancel,lambda s:self.events.put(("stage",s)),precise=precise)
            self.events.put(("lyrics_recognized",(source,result)))
            return "Letra reconocida. Revisa los errores y las marcas "+("alineadas (experimentales)." if precise else "aproximadas.")
        self.run(work,"Reconocimiento de letra")

    def select_lyric_segment(self,_=None):
        selected=self.lyric_segment_list.curselection()
        if not selected:
            return
        index=selected[0]
        if index==self.selected_lyric_index:
            return
        if self.selected_lyric_index is not None and self.selected_lyric_index!=index:
            previous=self.edit_lyrics.get("1.0","end-1c").strip()
            original=self.lyric_segments[self.selected_lyric_index]["text"]
            if previous!=original and not messagebox.askokcancel("Cambiar fragmento","¿Descartar la modificación sin generar del fragmento anterior?",parent=self.w):
                self.lyric_segment_list.selection_clear(0,"end")
                self.lyric_segment_list.selection_set(self.selected_lyric_index)
                return
        item=self.lyric_segments[index]
        self.selected_lyric_index=index
        self.edit_line_label.configure(text=f"Nueva letra · {item['start']:.2f}–{item['end']:.2f} s "+("(alineación experimental)" if item.get("aligned") else "(aprox.)"))
        self.edit_lyrics.delete("1.0","end")
        self.edit_lyrics.insert("1.0",item["text"])
        self.edit_mode.set(editor.MODES["repaint"])
        self.update_editor()
        for widget,key in ((self.edit_start,"start"),(self.edit_end,"end")):
            widget.delete(0,"end")
            widget.insert(0,f"{item[key]:.2f}")
        self.edit_cursor=item["start"]
        self.draw_edit_wave()

    def edit_lyrics_on_backing(self):
        if self.busy or not self.edit_source or not self.edit_consent.get():
            messagebox.showinfo("Editor musical","Abre una canción y confirma la autorización.")
            return
        if self.edit_mode.get()!=editor.MODES["repaint"]:
            messagebox.showinfo("Editor musical","Selecciona Editar un fragmento · Repaint y marca el intervalo. Para toda la canción, marca su duración completa.")
            return
        if self.voice_profiles.get(self.edit_target_voice.get()):
            messagebox.showinfo("Editor musical","Esta prueba utiliza la voz generada por ACE-Step. Para una voz personalizada, usa después Sustituir cantante por fragmento.")
            return
        try:
            start,end=float(self.edit_start.get()),float(self.edit_end.get())
            voice_engine.interval_frames(start,end,48000,round(self.edit_duration_seconds*48000))
        except ValueError as exc:
            messagebox.showerror("Editor musical",str(exc))
            return
        lyrics=self.edit_lyrics.get("1.0","end").strip()
        caption=self.edit_caption.get().strip()
        if not lyrics or not caption:
            messagebox.showinfo("Editor musical","Escribe la letra completa actualizada y la descripción musical.")
            return
        model=self.editor_default
        if not self.require_voice_models(("demucs",)) or not self.preflight("editor",model):
            return
        source=self.edit_source
        language=LANGUAGES[self.edit_language.get()][0]
        fidelity=self.edit_fidelity.get()
        def work():
            with self.engine_session(music=model) as (engine,props):
                self.events.put(("stage","Generando la nueva interpretación experimental"))
                result=editor.edit_song(engine,props,self.runs,source,"repaint",caption,lyrics,language,model,
                                        secrets.randbelow(2**31),fidelity,start,end,30,True,False)
            final=voice_engine.remix_edited_vocal(RUNTIME,self.models,self.runs,source,self.runs/result["version"]/"song.wav",self.device_mode,self.cancel,lambda s:self.events.put(("stage",s)),start,end,{"caption":caption,"lyrics":lyrics})
            self.events.put(("edited",final["version"]))
            return "Versión experimental guardada; escucha la voz y el acompañamiento."
        self.run(work,"Edición musical")

    def copy_original_lyrics(self):
        self.edit_lyrics.delete("1.0","end")
        self.edit_lyrics.insert("1.0",self.original_lyrics.get("1.0","end-1c"))

    def draw_edit_wave(self):
        canvas=self.edit_wave
        canvas.delete("all")
        w,h=canvas.winfo_width(),canvas.winfo_height()
        if not self.edit_duration_seconds or not self.edit_peaks:
            return
        try:
            a,b=float(self.edit_start.get()),float(self.edit_end.get())
            if 0<=a<b<=self.edit_duration_seconds:
                canvas.create_rectangle(w*a/self.edit_duration_seconds,0,w*b/self.edit_duration_seconds,h,fill="#5c347f",outline="")
        except ValueError:
            pass
        for i,peak in enumerate(self.edit_peaks):
            x=w*i/len(self.edit_peaks)
            canvas.create_line(x,h/2-peak*h*.45,x,h/2+peak*h*.45,fill="#e966bf")
        x=w*self.edit_cursor/self.edit_duration_seconds
        canvas.create_line(x,0,x,h,fill="white",width=2)
        self.edit_clock.configure(text=f"{self.format_time(self.edit_cursor*1000)} / {self.format_time(self.edit_duration_seconds*1000)}")

    def seek_edit_wave(self,event):
        if not self.edit_source:
            return
        self.edit_cursor=max(0.,min(self.edit_duration_seconds,self.edit_duration_seconds*event.x/max(1,self.edit_wave.winfo_width())))
        if self.playing_file==self.edit_source and self.player.opened:
            self.seek(int(self.edit_cursor*1000))
        self.draw_edit_wave()

    def mark_edit(self,which):
        if not self.edit_source:
            return
        field=self.edit_start if which=="start" else self.edit_end
        field.delete(0,"end")
        field.insert(0,f"{self.edit_cursor:.2f}")
        self.draw_edit_wave()

    def extract_editor_stem(self,kind):
        if self.busy or not self.edit_source:
            messagebox.showinfo("Editor musical","Abre primero una canción.")
            return
        if not messagebox.askokcancel("Autorización","Confirmo que tengo permiso para procesar esta grabación.",parent=self.w):
            return
        separator=voice_engine.SEPARATORS[self.stem_separator[kind].get()]
        overlap=voice_engine.ROFORMER_PRECISION[self.stem_precision[kind].get()]
        if not self.require_voice_models((separator,)):
            return
        source,mode=self.edit_source,self.device_mode
        if self.stem_temp is None:
            self.stem_temp=tempfile.TemporaryDirectory(prefix="noel-stem-preview-")
        path=Path(self.stem_temp.name)/(secrets.token_hex(8)+".wav")
        method="residual" if kind=="instrumental" and self.stem_method.get()=="Conservar mezcla menos voz" else "stems"
        def work():
            result=voice_engine.extract_stem(RUNTIME,self.models,mode,source,path,kind,self.cancel,method=method,separator=separator,overlap=overlap)
            self.events.put(("stem_result",(kind,result)))
            return "Extracción lista para escuchar o exportar."
        self.run(work,"Extracción de pista")

    def play_editor_file(self,path):
        if path is None or not path.is_file():
            messagebox.showinfo("Editor musical","Selecciona un audio o genera una versión.")
            return
        try:
            self.player.open(path)
            self.playing_file=path
            self.now_playing.configure(text=path.name)
            self.volume_changed(self.volume.get())
            peaks=envelope(path)
            self.waveform.delete("all")
            width=self.waveform.winfo_width()/len(peaks)
            for i,peak in enumerate(peaks):
                self.waveform.create_line(i*width,15-14*peak,i*width,16+14*peak,fill="#ee61c0")
        except (OSError,ValueError) as exc:
            messagebox.showerror("Reproducción",str(exc))

    def run_editor(self):
        if self.busy:
            return
        if self.edit_source is None:
            messagebox.showinfo("Editor musical","Abre una canción primero.")
            return
        if not messagebox.askokcancel("Autorización","Confirmo que tengo autorización para editar esta canción y utilizar las voces seleccionadas.",parent=self.w):
            return
        self.edit_consent.set(True)
        mode=next(k for k,v in editor.MODES.items() if v==self.edit_mode.get())
        model=self.editor_default
        source=self.edit_source
        caption=self.edit_caption.get().strip()
        lyrics=self.edit_lyrics.get("1.0","end").strip()
        language=LANGUAGES[self.edit_language.get()][0]
        try:
            start=float(self.edit_start.get()) if mode=="repaint" else 0.
            end=float(self.edit_end.get()) if mode=="repaint" else 10.
            seconds=int(self.edit_duration.get()) if mode=="voice" else 30
        except ValueError:
            messagebox.showerror("Editor musical","Revisa los tiempos.")
            return
        if mode=="repaint" and self.selected_lyric_index is not None:
            if not lyrics:
                messagebox.showinfo("Editor musical","Escribe la nueva letra del fragmento.")
                return
            item=self.lyric_segments[self.selected_lyric_index]
            if abs(start-item["start"])>.02 or abs(end-item["end"])>.02:
                if not messagebox.askokcancel("Intervalo manual","El intervalo difiere de la transcripción aproximada. ¿Continuar con el intervalo manual?",parent=self.w):
                    return
            lyrics="\n".join(lyrics if i==self.selected_lyric_index else seg["text"] for i,seg in enumerate(self.lyric_segments))
        if not self.preflight("editor",model):
            return
        fidelity=self.edit_fidelity.get()
        preserve=self.exact_pcm.get()
        profile=self.voice_profiles.get(self.edit_target_voice.get())
        if profile and not self.voice_precheck(profile):
            return
        self.edit_status.configure(text="Preparando edición experimental…")
        def work():
            with self.engine_session(music=model) as (engine,props):
                self.events.put(("stage","Editando audio con ACE-Step"))
                result=editor.edit_song(engine,props,self.runs,source,mode,caption,lyrics,language,model,
                                        secrets.randbelow(2**31),fidelity,start,end,seconds,True,preserve)
            if profile:
                try:
                    if mode=="repaint":
                        edited=self.runs/result["version"]/"song.wav"
                        result=voice_engine.convert_interval(RUNTIME,self.models,self.runs,edited,voice_profiles.reference(self.voice_root,profile),profile,self.device_mode,self.cancel,lambda s:self.events.put(("stage",s)),start,end,{"caption":caption,"lyrics":lyrics},quality_mode=self.svc_quality,separator=self.creation_separator,engine=self.vocal_engine)
                    else:
                        result=self.apply_voice_result(result,profile)
                except (InterruptedError, OSError, ValueError, RuntimeError) as exc:
                    raise type(exc)("La edición original se guardó; no se completó la conversión vocal: "+str(exc)) from exc
            self.events.put(("edited",result["version"]))
            return "Versión editada guardada. "+result.get("voice_warning","")
        self.run(work,"Edición musical")

    def update_copy_button(self):
        enabled=bool(self.lyrics.get("1.0","end").strip()) and not self.instrumental.get()
        self.copy_button.configure(state="normal" if enabled else "disabled")

    def lyrics_changed(self,_=None):
        self.lyrics.edit_modified(False)
        self.update_copy_button()

    def copy_lyrics(self):
        lyrics=self.lyrics.get("1.0","end").strip()
        if not lyrics or self.instrumental.get():
            return
        self.w.clipboard_clear()
        self.w.clipboard_append(lyrics)
        self.status.set("Letra copiada al portapapeles.")

    def download_all(self):
        if self.busy:
            return
        modes=["cpu","gpu"] if self.hardware and self.hardware.get("gpu") else ["cpu"]
        total=sum(x[1] for x in catalog().values())
        extra=sum(x[1] for device in modes for x in text_engine.ASSETS[text_engine.kind(device)])
        voice_total=sum(x[1] for x in voice_engine.MODELS.values())+sum(x[1] for mode in modes for x in voice_engine.ASSETS[voice_engine.kind(mode)])
        note=f"Todos los modelos del catálogo: hasta {total/1e9:.2f} GB. Motores de letras: hasta {extra/1e9:.2f} GB. Componentes vocales opcionales (incluidos en esta descarga): hasta {voice_total/1e9:.2f} GB, sujetos a licencias de terceros. Si el motor musical falta o está dañado, también se descargará el portable compatible. Los archivos válidos se conservan. RVC experimental se descarga por separado desde Modelos. Se requiere espacio adicional para extraer los motores. ¿Comenzar?"
        if not messagebox.askyesno("Descargar todo",note):
            return
        directory=self.models
        def work():
            from .runtime import verify_engine
            from .models import install
            try:
                binary=self.binary()
                if not binary.is_file():
                    raise FileNotFoundError(binary)
                verify_engine(binary)
            except (OSError,ValueError):
                asset=available()
                self.events.put(("stage","Instalando motor musical"))
                install_engine(ROOT,asset,self.cancel,lambda n,t:self.events.put(("progress",("Motor musical",n,t))))
            self.verified.clear()
            install(directory,True,list(catalog()),repair=True,cancel=self.cancel,
                    progress=lambda name,n,t:self.events.put(("progress",(name,n,t))))
            for device in modes:
                if self.cancel.is_set():
                    raise InterruptedError("Cancelado")
                text_engine.install_runtime(RUNTIME,device,self.cancel,lambda name,n,t:self.events.put(("progress",(name,n,t))))
                voice_engine.install(RUNTIME,directory,device,self.cancel,lambda name,n,t:self.events.put(("progress",(name,n,t))))
            return "Todos los modelos del catálogo y motores seleccionados están instalados."
        self.run(work,"Instalación completa",download=True)

    def apply_recommendation(self,rec):
        self.device_setting.set(DEVICES[rec["device"]])
        self.music_setting.set(MUSIC[rec["music"]])
        self.lyrics_setting.set(LYRIC_MODELS[rec["lyrics"]])

    def update_hardware_summary(self,info):
        gpu=info.get("gpu") or {}
        ram=(info.get("ram_available") or 0)/2**30
        self.hardware_label.configure(text=f"{gpu.get('name','CPU · sin NVIDIA detectada')}  |  RAM libre: {ram:.1f} GiB  |  Hilos: {info.get('cpu_threads') or '—'}")
        rec=recommend(info)
        self.recommend_label.configure(text="Sugeridos: "+MUSIC[rec["music"]]+" / "+LYRIC_MODELS[rec["lyrics"]])

    def recommend_settings(self):
        if self.busy:
            return
        if self.hardware is None:
            self.inspect()
            return
        self.apply_recommendation(recommend(self.hardware))
        self.status.set("Recomendación seleccionada. Pulsa Guardar cambios para aplicarla.")

    def refresh_then(self, callback):
        if self.busy or self.recording.active:
            return
        self.pending_hardware_action=callback
        def work():
            info=snapshot()
            if self.cancel.is_set():
                raise InterruptedError("Cancelado")
            self.events.put(("hardware",info))
            return "Recursos actualizados"
        self.run(work,"Detectando recursos")

    def preflight(self,purpose,selected):
        if self.hardware is None:
            self.status.set("Completa el diagnóstico antes de continuar.")
            self.inspect()
            return False
        warning=operation_warning(self.hardware,self.device_mode,purpose,selected)
        if not warning:
            return True
        signature=(purpose,self.device_mode,selected,warning)
        if signature in self.advice_seen:
            return True
        dialog=tk.Toplevel(self.w)
        dialog.withdraw()
        dialog.title("Recursos del equipo")
        dialog.transient(self.w)
        frame=ttk.Frame(dialog,padding=16)
        frame.pack(fill="both",expand=True)
        ttk.Label(frame,text={"lyrics":"Generación de letras","music":"Generación musical","editor":"Edición musical"}[purpose],
                  style="Field.TLabel",font=("Segoe UI",15,"bold")).pack(anchor="w",pady=(0,8))
        ttk.Label(frame,text=warning,wraplength=420,justify="left").pack(anchor="w")
        answer=tk.StringVar(value="cancel")
        def choose(value):
            answer.set(value)
            dialog.destroy()
        ttk.Button(frame,text="Continuar",style="Accent.TButton",command=lambda:choose("keep")).pack(fill="x",pady=(12,3))
        ttk.Button(frame,text="Ajustar modelos",command=lambda:choose("settings")).pack(fill="x",pady=3)
        dialog.protocol("WM_DELETE_WINDOW",lambda:choose("cancel"))
        center_dialog(dialog,self.w)
        dialog.grab_set()
        self.w.wait_window(dialog)
        if answer.get()=="settings":
            self.show_page("Configuración")
            return False
        if answer.get()=="keep":
            self.advice_seen.add(signature)
            return True
        return False

    def save_preferences(self):
        if self.busy:
            return
        device = next(k for k,v in DEVICES.items() if v==self.device_setting.get())
        music = next(k for k,v in MUSIC.items() if v==self.music_setting.get())
        lyrics = next(k for k,v in LYRIC_MODELS.items() if v==self.lyrics_setting.get())
        warning = device_warning(device,music,lyrics,snapshot())
        missing = [catalog()[key][0] for key in [*required_music(music),lyrics] if not model_path(self.models,key).is_file()]
        if missing:
            warning += "\nModelos pendientes de descargar o cargar: " + ", ".join(missing)
        if lyrics in TEXT_BASES and not (text_engine.runtime_dir(RUNTIME,device)/"llama-server.exe").is_file():
            warning += "\nEl motor de letras Qwen para el procesador elegido todavía debe instalarse desde Modelos."
        selected_svc=self.svc_setting.get()
        if self.vocal_engine_setting.get()=="RVC personalizado (experimental)":
            if not rvc_engine.ready(self.models,verify=False):
                warning += "\nRVC F16 está pendiente de descargar en Modelos."
            warning += "\nRVC requiere asociar un checkpoint entrenado al perfil de voz."
        if not voice_engine.model_path(self.models,voice_engine.SEPARATORS[self.creation_sep_setting.get()]).is_file():
            warning += "\nEl separador vocal seleccionado está pendiente de descargar."
        if self.vocal_engine_setting.get()=="Seed-VC" and voice_engine.svc_model_key(selected_svc)=="seed_f16":
            warning += "\nSeed-VC F16 es experimental; puede agotar RAM o VRAM."
            if not voice_engine.model_path(self.models,"seed_f16").is_file():
                warning += "\nDescarga Seed-VC F16 desde Modelos antes de convertir canto."
        if warning.strip() and not messagebox.askyesno("Guardar configuración", warning.strip()+"\n\n¿Guardar de todos modos?"):
            return
        self.advice_seen.clear()
        self.device_mode,self.music_default,self.lyrics_default = device,music,lyrics
        self.paths.update(device=device,music_model=music,lyrics_model=lyrics)
        write_json(self.config,self.paths)
        self.editor_default=next(k for k,v in MUSIC.items() if v==self.editor_setting.get())
        self.paths["editor_model"]=self.editor_default
        self.svc_quality=self.svc_setting.get()
        self.paths["svc_quality"]=self.svc_quality
        self.vocal_engine="seed" if self.vocal_engine_setting.get()=="Seed-VC" else "rvc"
        self.creation_separator=voice_engine.SEPARATORS[self.creation_sep_setting.get()]
        self.paths.update(vocal_engine=self.vocal_engine,creation_separator=self.creation_separator)
        write_json(self.config,self.paths)
        self.status.set("Preferencias guardadas. Los modelos se cargan cuando se necesitan.")
        self.inspect()

    def import_model(self,key):
        if self.busy:
            return
        name,size,sha=catalog()[key]
        selected=filedialog.askopenfilename(title="Cargar "+name,filetypes=[("Modelos GGUF","*.gguf")])
        if not selected:
            return
        destination=model_path(self.models,key)
        def work():
            transfer_model(Path(selected),destination,size,sha,self.cancel,
                           lambda n,t:self.events.put(("progress",("Importando "+name,n,t))))
            self.verified.clear()
            return "Modelo cargado y verificado."
        self.run(work,"Importar modelo",download=True)

    def save_model(self,key):
        if self.busy:
            return
        name,size,sha=catalog()[key]
        folder=filedialog.askdirectory(title="Guardar copia del modelo")
        if not folder:
            return
        source=model_path(self.models,key)
        dest=Path(folder)/name
        if dest.exists() and not messagebox.askyesno("Guardar copia","Ya existe un archivo con este nombre. ¿Reemplazarlo si la copia es válida?"):
            return
        def work():
            transfer_model(source,dest,size,sha,self.cancel,
                           lambda n,t:self.events.put(("progress",("Guardando "+name,n,t))))
            return "Copia del modelo guardada."
        self.run(work,"Guardar modelo",download=True)

    def install_text_runtime(self):
        if self.busy:
            return
        mode=self.device_mode
        size=sum(x[1] for x in text_engine.ASSETS[text_engine.kind(mode)])
        if not messagebox.askyesno("Motor de letras",f"Instalar llama.cpp {text_engine.TAG} para {DEVICES[mode]} desde GitHub oficial (hasta {size/1e6:.0f} MB)?"):
            return
        def work():
            text_engine.install_runtime(RUNTIME,mode,self.cancel,
                                        lambda n,b,t:self.events.put(("progress",(n,b,t))))
            return "Motor Qwen instalado."
        self.run(work,"Instalar motor Qwen",download=True)

    def setting_action(self, parent, title, description, fn):
        row = ttk.Frame(parent, padding=5)
        row.pack(fill="x")
        ttk.Button(row, text=title, command=fn).pack(side="left", padx=(0,10))
        ttk.Label(row, text=description, wraplength=390).pack(side="left", fill="x", expand=True)

    def set_model_state(self, key, state):
        ok = state.startswith("✓")
        self.model_states[key].configure(text=state, style="Good.TLabel" if ok else "Warn.TLabel")
        button = self.model_buttons[key]
        button.configure(text="Verificar" if ok else "Reparar" if state.startswith("⚠") else "Reanudar" if state.startswith("↓") else "↓ Descargar")
        self.model_save_buttons[key].configure(state="normal" if ok else "disabled")

    def update_instrument_mode(self):
        manual=self.instrument_mode.get()=="manual"
        for check in self.instrument_checks.values():
            check.configure(state="normal" if manual else "disabled")
        self.update_instrument_label()

    def toggle_instruments(self):
        # Compatibility with older tests and shortcuts; the list never hides.
        self.instrument_mode.set("manual")
        self.update_instrument_mode()

    def update_instrument_label(self):
        count = sum(var.get() for var in self.instrument_vars.values())
        self.instrument_label.configure(text="Instrumentos" + (f" · {count}" if self.instrument_mode.get()=="manual" else ""))

    def clear_instruments(self):
        for var in self.instrument_vars.values():
            var.set(False)
        self.update_instrument_label()

    def toggle_instrumental(self):
        state = self.instrumental.get()
        self.voice.configure(state="disabled" if state else "readonly")
        self.language.configure(state="disabled" if state else "readonly")
        self.lyrics.configure(state="disabled" if state else "normal")
        self.compose_cta.configure(state="disabled" if state else "normal")
        self.update_copy_button()
        if state:
            self.hide_composer()

    def build_composer(self, parent):
        self.composer=ttk.Frame(parent,padding=(0,2))
        header=ttk.Frame(self.composer)
        header.pack(side="top",fill="x")
        footer=ttk.Frame(self.composer)
        footer.pack(side="bottom",fill="x")
        self.composer_scroll=ScrollFrame(self.composer,auto_hide=True)
        self.composer_scroll.pack(fill="both",expand=True)
        frame=self.composer_scroll.inner
        ttk.Label(header,text="✦ Compositor IA",style="Field.TLabel",font=("Segoe UI",13,"bold")).pack(side="left")
        ttk.Button(header,text="×",width=2,command=self.hide_composer).pack(side="right")
        self.field_label(frame,"Tema de la canción","Describe lo que quieres contar.")
        self.topic=tk.Text(frame,height=2,width=12,wrap="word",relief="flat",font=("Segoe UI",10),background="white",foreground="#22243a")
        self.topic.pack(fill="x")
        row=ttk.Frame(frame)
        row.pack(fill="x")
        row.columnconfigure(0,weight=1,uniform="composer")
        row.columnconfigure(1,weight=1,uniform="composer")
        left,right=ttk.Frame(row),ttk.Frame(row)
        left.grid(row=0,column=0,sticky="ew",padx=(0,3))
        right.grid(row=0,column=1,sticky="ew",padx=(3,0))
        self.structure=self.combo(left,"Estructura",[*STRUCTURES,"Personalizada"],"Selecciona una estructura o personaliza seis secciones.")
        self.intent=self.combo(right,"Intención",list(INTENTIONS),"Propósito de la letra: amor, protesta, patriotismo, etc.")
        self.sections_panel=ttk.Frame(frame)
        self.sections=[]
        for i,val in enumerate(["Intro","Verso 1","Coro","Verso 2","Coro","Outro"]):
            combo=ttk.Combobox(self.sections_panel,values=list(SECTIONS),state="readonly",width=6)
            combo.set(val)
            combo.grid(row=i//3,column=i%3,sticky="ew",padx=2,pady=1)
            self.sections.append(combo)
        for i in range(3):
            self.sections_panel.columnconfigure(i,weight=1)
        self.structure_row=row
        self.structure.bind("<<ComboboxSelected>>",self.toggle_sections)
        row2=ttk.Frame(frame)
        row2.pack(fill="x")
        row2.columnconfigure(0,weight=1,uniform="composer")
        row2.columnconfigure(1,weight=1,uniform="composer")
        left,right=ttk.Frame(row2),ttk.Frame(row2)
        left.grid(row=0,column=0,sticky="ew",padx=(0,3))
        right.grid(row=0,column=1,sticky="ew",padx=(3,0))
        self.complexity=self.combo(left,"Estilo de escritura",list(COMPLEXITIES),"Poético, sencillo, narrativo, etc.")
        self.lyric_language=self.combo(right,"Idioma",list(LANGUAGES),"Idioma de la letra y el canto.")
        self.field_label(frame,"Instrucción adicional","Indicaciones complementarias.")
        self.extra=ttk.Entry(frame)
        self.extra.pack(fill="x")
        self.compose_button=ttk.Button(footer,text="✦ Generar letra",style="Accent.TButton",command=lambda:self.refresh_then(self.compose_lyrics))
        self.compose_button.pack(fill="x",pady=(3,1))
        self.lyric_notice=ttk.Label(footer,text="",wraplength=280)
        self.lyric_notice.pack(anchor="w")

    def toggle_sections(self, _=None):
        if self.structure.get() == "Personalizada":
            self.sections_panel.pack(fill="x", after=self.structure_row)
        else:
            self.sections_panel.pack_forget()

    def lyric_dialog(self):
        if self.instrumental.get() or self.busy:
            return
        self.lyric_language.set(self.language.get())
        self.results.pack_forget()
        self.composer.pack(fill="both", expand=True)
        self.composer_scroll.canvas.yview_moveto(0)
        self.composing = True

    def hide_composer(self):
        self.composer.pack_forget()
        if not self.results.winfo_manager():
            self.results.pack(fill="both", expand=True)
        self.composing = False

    def compose_lyrics(self):
        if self.busy or self.instrumental.get():
            return
        try:
            language = self.lyric_language.get()
            code = LANGUAGES[language][0]
            seconds = self.duration.get()
            prompt = lyric_prompt(self.topic.get("1.0", "end"), self.musical_caption(), self.structure.get(),
                                 self.complexity.get(), self.extra.get(), language, self.intent.get(),
                                 [x.get() for x in self.sections], seconds)
        except ValueError as exc:
            self.lyric_notice.configure(text=str(exc))
            return
        if self.lyrics.get("1.0", "end").strip() and not messagebox.askyesno("Compositor", "¿Reemplazar la letra actual si se genera correctamente?"):
            return
        selected = self.lyrics_default
        if not self.preflight("lyrics", selected):
            return
        self.language.set(language)
        mode = self.device_mode
        if selected in TEXT_BASES:
            if not model_path(self.models,selected).is_file():
                self.lyric_notice.configure(text="Descarga o carga el Qwen3 seleccionado desde Modelos.")
                return
            if not text_engine.runtime_dir(RUNTIME,mode).joinpath("llama-server.exe").is_file():
                self.lyric_notice.configure(text="Instala el motor Qwen desde Modelos para este procesador.")
                return
        def work():
            if selected in TEXT_BASES:
                if not self.check_model(*catalog()[selected]):
                    raise ValueError("El archivo Qwen no pasó la verificación SHA-256.")
                if mode != "cpu" and not snapshot().get("gpu"):
                    raise ValueError("No hay GPU NVIDIA. Selecciona CPU en Configuración.")
                lyrics = text_engine.compose(RUNTIME,model_path(self.models,selected),mode,prompt,self.cancel,
                                            lambda s:self.events.put(("stage",s)))
                self.events.put(("lyrics",lyrics))
                return "Letra generada con Qwen3. Revísala antes de crear música."
            with self.engine_session(("lm",)) as (engine, props):
                if OPTIONAL["lm"][0] not in props["models"].get("lm", []):
                    raise ValueError("El servidor no reconoció el modelo de letras.")
                self.events.put(("stage", "Componiendo letra"))
                lyrics = engine.compose(dict(caption=prompt, vocal_language=code, duration=seconds,
                                             lm_model=OPTIONAL["lm"][0], lm_mode="inspire", lm_batch_size=1))
                self.events.put(("lyrics", lyrics))
                return "Letra generada. Revísala antes de crear música."
        self.lyric_notice.configure(text="Generando letra en " + language + "…")
        self.run(work, "Composición")

    def select_song(self, index):
        for listing in (self.home_history, self.create_history):
            listing.selection_clear(0, "end")
            listing.selection_set(index)
            listing.see(index)
        self.update_heart()

    def card_action(self, index, fn):
        self.select_song(index)
        fn()

    def resize_cards(self, event):
        cols = 3 if event.width >= 1140 else 2 if event.width >= 760 else 1
        if cols != self.card_columns:
            self.card_columns = cols
            self.draw_cards()

    def draw_cards(self):
        for widget in self.home_cards.winfo_children():
            widget.destroy()
        self.card_views={}
        data=[(i,s) for i,s in enumerate(self.song_data) if (self.home_hidden.get() or not s.get("hidden")) and (not self.home_filter.get() or s["favorite"])]
        if not data:
            ttk.Label(self.home_cards,text="Todavía no hay canciones en esta vista.").pack(anchor="w")
            return
        palettes=[("#c80979","#5335af"),("#1551b8","#00a0aa"),("#e85324","#b71d6e"),("#5138ae","#087d97")]
        for pos,(i,song) in enumerate(data):
            card=ttk.Frame(self.home_cards,padding=7)
            card.grid(row=pos//self.card_columns,column=pos%self.card_columns,sticky="nsew",padx=4,pady=4)
            top=tk.Canvas(card,height=106,highlightthickness=0,cursor="hand2")
            top.pack(fill="x")
            left,right=palettes[i%len(palettes)]
            title=song["title"]
            sub=self.format_time(song["seconds"]*1000)
            path=self.files[i]
            self.card_views[path]=(top,left)
            def paint(e,w=top,a=left,b=right,t=title,s=sub,p=path):
                gradient(w,e.width,e.height,a,b,t,s,play=True)
                draw_play_state(w,a,self.card_playing==p)
            top.bind("<Configure>",paint)
            top.bind("<Button-1>",lambda _,n=i:self.toggle_card(n))
            row=ttk.Frame(card)
            row.pack(fill="x",pady=4)
            ttk.Button(row,text="♥",style="FavoriteHeart.TButton" if song["favorite"] else "MutedHeart.TButton",
                       command=lambda n=i:self.card_action(n,lambda:self.edit_song(True))).pack(side="left",padx=1)
            for label,fn in [("↓ MP3",lambda:self.export("mp3")),("↓ WAV",self.export),("Letra",self.view_lyrics)]:
                ttk.Button(row,text=label,command=lambda n=i,f=fn:self.card_action(n,f)).pack(side="left",padx=1)
            more=ttk.Button(row,text="⋯",width=3)
            more.pack(side="right",padx=1)
            more.configure(command=lambda n=i,w=more:self.card_menu(n,w))
        for col in range(3):
            self.home_cards.columnconfigure(col,weight=1 if col<self.card_columns else 0)

    def hide_home_song(self,index):
        if self.busy or not 0<=index<len(self.files):
            return
        song=self.song_data[index]
        path=self.files[index].with_name("display.json")
        hidden=bool(song.get("hidden"))
        if not messagebox.askokcancel("Biblioteca",("¿Restaurar " if hidden else "¿Quitar de Inicio ")+song["title"]+"? Tus archivos se conservan.",parent=self.w):
            return
        data=json.loads(path.read_text("utf-8")) if path.exists() else {}
        data["hidden_from_home"]=not hidden
        write_json(path,data)
        self.library()

    def card_menu(self,index,anchor):
        menu=tk.Menu(anchor,tearoff=False,background="white",foreground="#22243a")
        for label,fn in [("Renombrar",lambda:self.edit_song(False)),("Ubicación",self.open_folder),("Compartir",self.share_song),("Restaurar en Inicio" if self.song_data[index].get("hidden") else "Quitar de Inicio",lambda:self.hide_home_song(index))]:
            menu.add_command(label=label,command=lambda f=fn:self.card_action(index,f))
        try:
            menu.tk_popup(anchor.winfo_rootx(),anchor.winfo_rooty()+anchor.winfo_height())
        finally:
            menu.grab_release()

    def sync_card_playback(self,path):
        if path==self.card_playing:
            return
        self.card_playing=path
        for file,(canvas,color) in self.card_views.items():
            draw_play_state(canvas,color,file==path)

    def toggle_card(self,index):
        path=self.files[index]
        if self.player.opened and self.playing_file==path:
            try:
                mode=self.player.send("status noelplayer mode")
                if mode=="playing":
                    self.player.send("pause noelplayer")
                    self.sync_card_playback(None)
                    return
                if mode=="paused":
                    self.player.send("resume noelplayer")
                    self.sync_card_playback(path)
                    return
            except OSError:
                pass
        self.card_action(index,self.play)
        if self.playing_file==path and self.player.opened:
            self.sync_card_playback(path)

    def update_heart(self):
        if not hasattr(self, "favorite_button"):
            return
        selected = self.create_history.curselection()
        fav = bool(selected and selected[0] < len(self.song_data) and self.song_data[selected[0]]["favorite"])
        self.favorite_button.configure(style="FavoriteHeart.TButton" if fav else "MutedHeart.TButton")

    def view_lyrics(self):
        if not self.history.curselection():
            return
        song = self.song_data[self.history.curselection()[0]]
        w = tk.Toplevel(self.w)
        w.title(song["title"] + " · Letra")
        text = tk.Text(w, wrap="word", width=60, height=20)
        text.pack(fill="both", expand=True)
        text.insert("1.0", song["lyrics"] or "Sin letra.")
        text.configure(state="disabled")

    def share_song(self):
        if self.history.curselection():
            path = self.files[self.history.curselection()[0]]
            self.w.clipboard_clear()
            self.w.clipboard_append(str(path))
            os.startfile(path.parent)
            self.status.set("Ruta copiada. Adjunta el WAV o exporta MP3 para compartirlo.")

    def pause_selected(self):
        if self.history.curselection() and self.files[self.history.curselection()[0]] == self.playing_file:
            self.pause()

    def stop_selected(self):
        if self.history.curselection() and self.files[self.history.curselection()[0]] == self.playing_file:
            self.stop_player()

    def resume_or_play(self):
        if self.player.opened:
            try:
                mode = self.player.send("status noelplayer mode")
                if mode == "paused":
                    self.player.send("resume noelplayer")
                    return
                if mode == "playing":
                    return
            except OSError:
                pass
        self.play()

    def generate(self):
        if self.busy:
            return
        title = self.title.get().strip()
        caption = self.musical_caption()
        lyrics = self.lyrics.get("1.0", "end").strip()
        if self.instrumental.get():
            lyrics = ""
        if not self.instrumental.get() and not lyrics:
            messagebox.showinfo("Letra", "Escribe una letra o usa el compositor IA para generar una canción con voz.")
            return
        seconds = max(15, min(300, self.duration.get()))
        model = self.music_default
        if not self.preflight("music",model):
            return
        if seconds > 120 or model == "sft":
            if not messagebox.askyesno("Configuración experimental", "Esta duración o modelo aún no tiene benchmark suficiente en tu equipo. ¿Continuar?"):
                return
        profile=None if self.instrumental.get() else self.voice_profiles.get(self.voice.get())
        if not profile and not self.instrumental.get():
            lyrics=vocal_lyrics(lyrics,self.voice.get())
        if profile and not messagebox.askokcancel("Autorización","Confirmo que tengo autorización para utilizar esta voz en la canción.",parent=self.w):
            return
        if profile and not self.voice_precheck(profile):
            return
        seed = secrets.randbelow(2**31)
        language = LANGUAGES[self.language.get()][0]
        def work():
            with self.engine_session(music=model) as (engine, props):
                self.events.put(("stage", "Generando música · motor sin porcentaje disponible"))
                with PeakMonitor() as monitor:
                    result = render(engine, props, self.runs, caption, lyrics, seconds, seed, model, language)
                write_json(self.runs/result["version"]/"performance.json",
                           dict(peak_system_vram_mib=monitor.peak_gpu_mib, peak_system_ram_bytes=monitor.peak_ram_bytes,
                                total_seconds=result["total_s"], generated_seconds=result["actual_seconds"]))
                if title:
                    write_json(self.runs/result["version"]/"display.json", {"title": title})
            if profile:
                try:
                    result=self.apply_voice_result(result,profile,title)
                except (InterruptedError, OSError, ValueError, RuntimeError) as exc:
                    raise type(exc)("La canción original se guardó; no se completó la conversión vocal: "+str(exc)) from exc
            self.events.put(("stage","Canción guardada · 100%"))
            self.events.put(("song", (f"{title or 'Nueva canción'} · {result['actual_seconds']:.0f} s · lista para escuchar", result["version"])))
            return "Canción guardada · " + result["version"] + (" · "+result["voice_warning"] if result.get("voice_warning") else "")
        self.run(work, "Generación")


if __name__ == "__main__":
    root = tk.Tk()
    Studio(root)
    root.mainloop()
