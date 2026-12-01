"""Open and exercise the actual Windows desktop without model downloads."""
import json
import tempfile
import tkinter as tk
import wave
from pathlib import Path
from unittest.mock import patch

from noel.gui import Studio


def main():
    with tempfile.TemporaryDirectory() as tmp, patch("noel.gui.ROOT", Path(tmp)), patch("noel.gui.RUNTIME", Path(tmp)/".runtime"):
        run = Path(tmp)/"runs"/"example"
        run.mkdir(parents=True)
        (run/"version.json").write_text(json.dumps({"request":{"caption":"Demo","lyrics":"Hola"},"metrics":{"actual_seconds":1}}))
        with wave.open(str(run/"song.wav"), "wb") as f:
            f.setparams((2,2,48000,0,"NONE","not compressed"))
            f.writeframes(b"\x01\x02\x03\x04"*48000)
        window = tk.Tk()
        studio = Studio(window)
        assert set(studio.panels) == {"Inicio", "Crear música", "Editor musical", "Extraer pista", "Extraer voz", "Voces", "Modelos", "Configuración"}
        assert studio.modern, "ttkbootstrap no se activó"
        assert "Niño" in studio.voice["values"]
        assert studio.music_default == "dit"
        assert not hasattr(studio,"model_choice")
        assert not hasattr(studio,"lyric_model_choice")
        assert studio.copy_button.instate(["disabled"])
        assert studio.duration.get() == 60
        assert studio.instrument_mode.get()=="auto"
        failures = []
        def check():
            if studio.busy:
                window.after(100, check)
                return
            try:
                studio.show_page("Crear música")
                window.update_idletasks()
                assert studio.player_frame.winfo_ismapped()
                bottom = studio.player_frame.winfo_rooty()+studio.player_frame.winfo_height()
                limit = window.winfo_rooty()+window.winfo_height()
                assert bottom <= limit+1, f"reproductor recortado: footer={bottom}, window={limit}"
                studio.duration.set(300)
                assert studio.duration.get() == 300
                studio.instrumental.set(True)
                studio.toggle_instrumental()
                assert str(studio.voice["state"]) == "disabled"
                studio.instrumental.set(False)
                studio.toggle_instrumental()
                studio.lyric_dialog()
                window.update_idletasks()
                assert studio.composing and studio.composer.winfo_ismapped()
                assert studio.generate_button.winfo_ismapped()
                assert studio.instrument_panel.winfo_ismapped()
                assert studio.duration_label.winfo_ismapped()
                assert studio.generate_button.winfo_rooty()+studio.generate_button.winfo_height() <= studio.player_frame.winfo_rooty()
                assert studio.duration_label.winfo_rooty()<studio.generate_button.winfo_rooty()
                assert len(studio.instrument_checks)==20
                assert studio.generate_button.master == studio.create_controls
                assert studio.composer.master == studio.results_container
                assert studio.compose_button.winfo_ismapped()
                assert studio.compose_button.winfo_rooty()+studio.compose_button.winfo_height() <= studio.player_frame.winfo_rooty()
                assert studio.lyrics.cget("background")=="#ffffff"
                studio.structure.set("Personalizada")
                studio.toggle_sections()
                assert len(studio.sections) == 6
                assert "Inglés" in studio.lyric_language["values"]
                studio.hide_composer()
                studio.toggle_instruments()
                assert studio.instrument_panel.winfo_manager() == "pack"
                studio.instrument_vars["Piano"].set(True)
                assert "piano" in studio.musical_caption()
                studio.instrument_mode.set("auto")
                studio.update_instrument_mode()
                assert "featured instruments:" not in studio.musical_caption()
                studio.piano.start()
                assert studio.piano.timer is not None
                studio.piano.stop()
                assert studio.piano.timer is None
                studio.show_page("Inicio")
                window.update_idletasks()
                assert len(studio.song_data) == 1 and studio.home_cards.winfo_children()
                assert all("No descargado" in x.cget("text") for x in studio.model_states.values())
                assert {"qwen","qwen06","qwen17","turbo4"}.issubset(studio.model_states)
                assert "CPU + GPU" in studio.device_setting["values"]
                studio.lyrics.delete("1.0","end")
                studio.lyrics.insert("1.0","Hola mundo")
                studio.update_copy_button()
                assert not studio.copy_button.instate(["disabled"])
                studio.copy_lyrics()
                assert window.clipboard_get()=="Hola mundo"
                studio.lyrics.delete("1.0","end")
                studio.update_copy_button()
                assert studio.copy_button.instate(["disabled"])
                studio.sync_card_playback(run/"song.wav")
                assert studio.card_playing==run/"song.wav"
                studio.sync_card_playback(None)
                studio.show_page("Voces")
                assert studio.voice_list.winfo_exists()
                assert studio.voice_test_text.winfo_exists()
                assert studio.voice_speak_button.winfo_exists()
                assert studio.phrase_list.winfo_exists()
                assert studio.save_voice_button.instate(["disabled"])
                assert not studio.voice_list.curselection()
                assert set(studio.voice_model_states)=={"tts","demucs","seed","denoise","asr","seed_f16","aligner","roformer"}
                assert studio.asr_mode.get()=="Rápido · 10 s"
                assert studio.stem_separator["instrumental"].get()=="HTDemucs Q8"
                assert "Heavy metal" in studio.genre["values"] and "Ópera" in studio.genre["values"]
                assert "Música instrumental" not in studio.genre["values"]
                from noel.voice_profiles import create_profile,save_pcm
                import array
                sample=Path(tmp)/"ref.wav"
                save_pcm(sample,array.array("h",[1200,-1200]*44100*3))
                studio.set_voice_sample(sample,"Muestra")
                assert studio.sample_duration>=5
                studio.sample_seek(2)
                studio.choose_sample_start()
                assert studio.sample_start>=0
                create_profile(studio.voice_root,sample,"Mi voz",True)
                studio.refresh_voices()
                assert "Perfil · Mi voz" in studio.voice["values"]
                assert "Perfil · Mi voz" in studio.edit_target_voice["values"]
                studio.voice_list.selection_set(0)
                studio.voice_selection_changed()
                assert "Mi voz" in studio.voice_target.cget("text")
                studio.voice.set("Perfil · Mi voz")
                assert studio.musical_caption()
                studio.voice.set("Automática")
                studio.show_page("Editor musical")
                studio.set_edit_source(run/"song.wav","Hola","Demo")
                assert studio.edit_source == run/"song.wav"
                assert set(studio.stem_labels)=={"instrumental","vocals"}
                assert studio.original_lyrics.get("1.0","end-1c")=="Hola"
                assert not hasattr(studio,"edit_model")
                studio.edit_cursor=.5
                studio.mark_edit("start")
                assert studio.edit_start.get()=="0.50"
                studio.edit_mode.current(1)
                studio.update_editor()
                assert studio.repaint_box.winfo_manager()=="pack"
                assert studio.edit_target_voice.instate(["readonly","!disabled"])
                assert studio.lyric_segment_list.winfo_exists()
                studio.lyric_segments=[{"start":0.,"end":1.,"text":"Hola"}]
                studio.lyric_segment_list.insert("end","0–1 · Hola")
                studio.lyric_segment_list.selection_set(0)
                studio.select_lyric_segment()
                assert studio.edit_lyrics.get("1.0","end-1c")=="Hola"
                assert studio.edit_start.get()=="0.00"
                assert studio.edit_end.get()=="1.00"
                assert not studio.residual_button.winfo_manager()
                assert not studio.replace_voice_button.winfo_manager()
                with patch("noel.gui.messagebox.askokcancel",return_value=True):
                    studio.hide_home_song(0)
                    assert studio.song_data[0]["hidden"] and (run/"song.wav").exists()
                    studio.hide_home_song(0)
                    assert not studio.song_data[0]["hidden"]
            except Exception as exc:
                failures.append(exc)
            finally:
                studio.close()
        window.geometry("900x650")
        window.after(700, check)
        window.after(30000, window.quit)
        window.mainloop()
        if failures:
            raise failures[0]
        if not studio.closing:
            raise TimeoutError("La ventana no respondió al diagnóstico.")


if __name__ == "__main__":
    main()
