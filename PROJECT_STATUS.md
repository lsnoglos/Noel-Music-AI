# Estado de Noel Music AI

Fase 1, integración de desarrollo. La base de arquitectura está en 1eaf85d. El commit de implementación se identifica con git log -1 -- noel/engine.py. Esta entrega trabaja en síntesis directa de una descripción y letra opcional.

**Implementado**: cliente local, inventario fijado y verificación de pesos, arranque CUDA en primer plano, diagnóstico, seguimiento y cancelación cooperativa, conservación de WAV/latente, manifiestos de versión y benchmark JSON/CSV.

**Comprobado en Linux**: compilación CPU del servidor fijado, arranque, identificación de los tres tipos GGUF con fixtures de metadatos, salud, props, rechazo de solicitudes inválidas y fallo asíncrono. Pruebas de transporte y audio con fixtures. Ver docs/benchmarks/DEVELOPMENT.md.

**Pendiente indispensable**: compilar en Windows y medir una generación real con pesos en la RTX 3070 Laptop. Sigue abierta la validación de escucha, tiempo, memoria, estabilidad y cancelación durante un kernel real. El ajuste VAE es experimental. El ejecutable portable de escritorio, conversión vocal, sustitución de letra, banco español y demás fases están en docs/ROADMAP.md.

**Siguiente tarea**: ejecutar el protocolo de 15/30/60/120 s, conservar logs y resultados y decidir el perfil predeterminado a partir de evidencia de la máquina objetivo.

Etapa 2 en desarrollo. Bootstrapper WinForms, GUI Tk, instalación selectiva, reparación de modelos, control de proceso y biblioteca implementados. La publicación preview requiere que el workflow Windows compile y valide el paquete. Pendientes escucha y mediciones CUDA en la RTX 3070.

Incremento de usabilidad: interfaz de cuatro secciones, asistente de composición local opcional, preferencias vocales en inglés, duración 300 s, Turbo/SFT, progreso contextual, reproductor compartido con búsqueda temporal y espectro calculado del WAV. Pendientes: prueba real de LM, SFT, duración de 300 s, audio y tema moderno en el equipo objetivo. No cambia la revisión del motor.

Separación de distribución: compilación CUDA manual, actualización de aplicación y portable completo desde un motor publicado y fijado por SHA-256. Actualizador con copia de seguridad y preservación de datos; pruebas en CI y prueba real de actualización pendientes.

Interfaz creativa: reproductor fijo, tarjetas, exportación MP3, ayuda flotante, compositor integrado multilingüe y estructura personalizada, instrumentos, estados de modelos y mantenimiento explicado. Pendientes las pruebas reales de voz, idioma, instrumentación y exportación en el equipo objetivo. Sin cambios de motor CUDA.

Centro de modelos: importación/exportación verificada, Qwen independiente con instalación por dispositivo, Turbo Q4, preferencias persistentes y copiar letra. Pendiente comprobar inferencia local Qwen y CPU/híbrido reales. No se recompila ACE-Step.

Editor musical fase 1: adaptador multipart nativo, Cover sin FSQ, Repaint (PCM exterior opcional), referencia tímbrica y guardado independiente. Pendientes pruebas reales RTX 3070 y separación/síntesis vocal. No se cambia el motor fijado ni se descargan modelos.

Espacio creativo: panel de generación fijo, instrumentos visibles, duración 60 s, piano de actividad, descarga completa, Qwen3 0.6B/1.7B, recomendación de hardware. Pendientes CI y benchmark real de nuevos Qwen y dimensiones/DPI del equipo. Motor ACE-Step sin cambios.

Interfaz compacta y avisos separados. Stable Audio 3 Small Music permanece en evaluación: motor Windows LiteRT, instrumental hasta 120 s, licencia y dependencias por verificar antes de incluir descargas. No se altera ACE-Step. Pruebas Windows pendientes.

Corrección adicional: desplazamiento auxiliar solo si no caben los campos y botón de composición fijo; aviso específico de edición con CPU o memoria limitada.

Mis voces: perfil de referencia local, grabación/importación WAV, selección en creación y edición, conversión de canciones existentes; integración experimental de audio.cpp/HTDemucs/Seed-VC con descargas verificadas. Pendiente validar micrófono Windows, contrato real de CLI, formato de stems e inferencia GPU/CPU. MIDI y motores instrumentales ligeros pendientes.

Laboratorio TTS: Qwen3-TTS 0.6B Q8 con SHA-256, transcripción opcional, frase de prueba y exportación WAV; géneros ampliados y condicionamiento estructurado. Pendiente inferencia real, compatibilidad CPU/CUDA, seguimiento de tipos vocales (niño/tenor/etc.) y comparación perceptual.

Reorganización de Mis voces: borrador antes de guardar, MP3/WAV, navegación de muestra, fragmento y separación opcional, historial de frases por perfil, instalaciones centralizadas. Pruebas físicas de grabación, TTS y extracción aún necesarias.

Calidad vocal: DeepFilterNet2, ganancia relativa a voz original, comprobación cobertura aproximada, pasos SVC 50 y pistas conservadas. MP3 Editor experimental. Pendiente escucha A/B e inferencia real; evaluar SoulX-Singer-SVC y RVC antes de incorporar pesos adicionales. PR #13 de dependencias aún pendiente al iniciar este cambio.

Nivelación de referencia y escucha previa, diagnóstico persistente para conversión fallida, ventana mayor y scroll auxiliar automático, botón de generación al pie, modelo de edición independiente. Pendiente inferencia y escucha; editor con transcripción temporal, extracción y reemplazo de cantante por intervalo requieren incrementos posteriores.

Segundo incremento: pestañas de extracción HTDemucs y forma de onda con marcas; letra original manual/biblioteca. Falta ASR, alineación letra-tiempo y síntesis nueva sobre instrumental exacto, y conversión de perfil restringida al intervalo.

Incremento experimental: Qwen3-ASR por bloques, SVC por intervalo con preservación PCM exterior, prueba de letra con voz regenerada y acompañamiento residual original. Falta alineación fonética por palabra y síntesis cantada sobre notas exactas, validación de idioma/canto, escucha real y rendimiento RTX 3070. No declarar identidad vocal exacta.

Mitigación del truncamiento semántico Seed-VC C++ mediante ventanas externas de 22 s / 2 s de solapamiento; mono resistente a cancelación, cobertura 95 %, logs por ventana, preservación exterior de Repaint con fundido interno. Pendientes escucha real, paridad Python, sincronía fina, ForcedAligner, SoulX, RoFormer, RVC y edición exacta. Remuestreo miniaudio cuando disponible, respuesta espectral pendiente.

Interfaz: duración y CTA fijas bajo letra, instrumentos ampliados, ocultar/restaurar Inicio, editor en dos columnas con onda de resultado y confirmación modal; Extraer pista/voz independientes en el menú; Voces con bloques reparación/prueba. El reconocimiento por bloques se conserva, texto original aparece solo tras reconocer. Añadida reconstrucción simulada de 33 s. Ajustes visuales deben validarse en la resolución física del usuario; sin inferencia real. Alineación de retardo, sustitución de separador, ForcedAligner y motores nuevos quedan para el benchmark.

Prueba del usuario: fragmento 001 inaudible, stems correctos; otro intento falló en 000 con F0 ausente. Mitigación: omitir únicamente ventanas casi silenciosas (pico <=256 y RMS máximo 20 ms <=32 en PCM16), registro por ventana y referencia, mensaje específico F0 sin desactivar condicionamiento. No es VAD ni corrección upstream; pendiente medir señales reales y revisar RMVPE. Los umbrales son conservadores y no validan identidad vocal.

Incremento: porcentajes por fase de conversión/reconocimiento, ASR en bloques de 10 s aproximados (no alineación real), selección de fragmento rellena la letra y reconstruye contexto completo para Repaint; extracción a temporal con exportación opcional y envío a Voces para crear perfil autorizado, alternativa instrumental por residual. Repaint aún puede producir canto ausente; no garantiza edición correcta. F16, ForcedAligner, caché de acondicionamiento y ajustes de calidad vocal pendientes de validación.

Calidad SVC configurable: Equilibrada 50 pasos/0.7, Suave experimental 50/0.5, Detallada experimental 70/0.7. No se cambian F0 ni modelo Q8; resultados deben compararse con audio autorizado real. El servidor ACE fijado solo expone estado, no porcentaje de inferencia; progreso por ventanas medido separadamente.

PR de precisión sobre #19: catálogo por funcionalidad, Seed-VC F16 C/D, modelo vocal elegido en precheck e inferencia, ForcedAligner secuencial por bloque y BS-RoFormer en extracción con solapamientos. Q8/HTDemucs/ASR rápido conservan defaults. Descarga y copia verificadas. Pendiente compatibilidad efectiva de los tres GGUF y calidad real; no se añade nueva ruta de edición vocal avanzada en este PR.

Primera etapa de RVC: adaptador experimental de audio.cpp v0.9.6, asociación de checkpoint/índice autorizado a perfil existente, descarga RVC con metadatos de revisión fija consultados en ejecución (hash no confirmado externamente en esta sesión), selector de separador en conversión, laboratorio 20 s con separación común y tiempos/picos globales. Pendientes inferencia real, compatibilidad efectiva del GGUF/checkpoints, alineación de retardo, entrenamiento local, Seed-VC PyTorch, HQ-SVC, SoulX y edición exacta. No se cambia generación ACE-Step ni defaults.

Laboratorio: semilla Seed-VC común 2026, escucha de vocal original y salida sin nivelar, correlación de envolventes ±200 ms solo como diagnóstico (no corrige desplazamiento). Avisos de modelos faltantes al guardar configuración. Pruebas simuladas de separación única y retardo. No se cambió la ganancia ni el crossfade predeterminados sin evidencia auditiva.
