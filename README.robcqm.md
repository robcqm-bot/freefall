# Freefall — adiciones y mejoras de robcqm-bot

Este fork parte de [Freefall](https://github.com/walidboulanouar/freefall) (MIT) y conserva su documentación y su proyecto original. Este documento resume el trabajo propio añadido; el README original en inglés sigue en [README.md](README.md).

> **No es un proyecto oficial de Freefall.** Es un fork de trabajo. La base, las licencias y la atribución del proyecto original se mantienen.

## Base de este corte

- `main` integra el `main` del fork del corte anterior —**Freefall v0.1.0**, commit `7709dd5`— con el trabajo de SelfForge, Faro y las mejoras de portabilidad/verificación en Windows.
- La base se actualizó a **Freefall v0.2.0 / main**, commit upstream `9f629e4`, en I1, y se integraron los PRs seleccionados en I2–I6: TTS local de clientes (#1174), entrada de audio core/Linux (#558/#559), guardián con geometría (#324), correcciones de clientes/empaquetado (#322/#331/#935/#381/#455/#1066) y producto/MCP/benchmarks (#1178/#448/#1244/#830/#902). Ver el [repo original](https://github.com/walidboulanouar/freefall).
- Después de I1–I7a se añadió el proveedor `deepseek-account` con OAuth de cuenta DeepSeek; no altera las integraciones anteriores. Ver [docs/deepseek-account.md](docs/deepseek-account.md).
- Todo lo añadido es local u opt-in. No se añadieron servicios externos, telemetría ni claves nuevas para las funciones descritas.

## SelfForge v0 — evaluación, experiencia y habilidades locales

Añade una capa de aprendizaje y evaluación local, apagada por defecto y sin marketplace ni ejecución de código generado:

- **Evaluación reproducible:** `freefall eval list`, `run`, `compare`; suites empaquetadas `contract` y `windows-fixtures`; reportes de contrato y comparación con regresiones.
- **Registro de intentos:** almacén SQLite local opt-in (`experience_*`), con intentos, pasos, búsqueda FTS, retención y purga. Los comandos `freefall experience status|list|show|search|forget|report` lo consultan o limpian.
- **Memoria episódica:** los intentos anteriores pueden ofrecerse al planificador como contexto privado y acotado; el texto del usuario va primero y los datos recuperados se tratan como no confiables. No se guardan capturas, audio ni prosa completa del modelo.
- **Habilidades declarativas:** `freefall skill ...` valida manifiestos JSON estrictos, los instala por versión, lista, activa, exporta y los expande en el Brain solo si están habilitadas. Cada paso expandido pasa por el safety gate, los modos y la guardia de repeticiones; los parámetros se validan y se citan.
- **Verificación:** los manifiestos pueden declarar `preconditions` y `postconditions` (archivos de solo lectura, sin shell); el cierre de una tarea no acepta un `done` prematuro con postcondiciones pendientes y guarda evidencia acotada.
- **Informes y borradores:** `freefall experience report`, `freefall eval compare` y `freefall skill draft` (borrador revisable a partir de un intento verificado; nunca lo instala).
- **Límites:** las pruebas offline no usan proveedor real; el humo real de `windows-fixtures` y el cierre formal de SelfForge siguen pendientes de una clave/configuración de proveedor en el entorno. SF1–SF2 y SF4–SF9 están cerrados; SF3 y SF10 quedaron abiertos por ese humo real.

Documentación: [docs/learning.md](docs/learning.md).

## Faro v0 — comandos locales, guardián y medición

- **Comandos instantáneos multilingües (F1):** libro de frases empaquetado con **64 códigos base** y **247 frases**; scroll arriba/abajo en esos idiomas y, en español, pestaña siguiente/anterior y zoom. El inglés siempre se evalúa primero; la coincidencia es exacta, sin fuzzy matching, sin modelo, sin red y sin claves. Respeta `stt_language` y sigue pasando por el safety gate y el modo de la sesión. Documentado en [docs/commands.md](docs/commands.md).
- **Guardián de objetivo por coordenadas (F2 + #324):** si hay un frame más nuevo, compara siempre el objetivo contra el frame actual, con un parche de hasta 240×108 px, tolerancia a ruido JPEG/caret, comprobación de ambos extremos de `drag`, display/tamaño/escala/región y la ruta local del MCP. La política conserva la ausencia de ventana de gracia de 1,5 s para cambios de píxeles y añade la geometría de #324; `inspect` sigue exento (`READS_ITS_FRAME`). Un fallo de decodificación no se trata como igual. No pide frames adicionales ni añade espera por comando. La garantía y sus límites están en la sección **Safety** de [README.md](README.md).
- **Arnés de medición voz → primer cambio (F3/I7a):** `freefall bench voice --simulated` con instrumentación inerte (T0, `stt_ms`, `T_dispatch`, `T_first_change`), WAV sintético, fixture de bandas y resumen JSONL. Está probado con dobles; la corrida real con Whisper local/escritorio no se ejecutó en este host y no hay cifras publicadas. Ver [docs/benchmarks/voice-scroll.md](docs/benchmarks/voice-scroll.md).
- **Estado:** F1/F2 están implementados y cubiertos por pruebas sobre la base upstream `9f629e4`; la política de D3 quedó registrada en el sprint I4. El cierre formal de Faro sigue sujeto a la revisión del propietario y a las mediciones reales pendientes.

Las frases aportadas de Opensky están atribuidas en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Clientes, voz y empaquetado (I2/I3/I5)

- **TTS local de clientes (#1174):** apagado por defecto; `--tts system` habla los `say` con SAPI en Windows y speech-dispatcher/espeak-ng en Linux, con cola ordenada, parada en nueva petición/Stop/Esc, toma de control y desconexión. Sin nube ni nuevos crates. La voz de salida también se activa con peticiones `--voice`.
- **Entrada de audio (#558/#559):** costura `Mic`/`Recorder` en el core, `--voice` en los clientes, captura Linux con `pw-record`/`parecord`, PCM16 24 kHz en tramas de 40 ms, límite de 120 s y cierre del micrófono en todas las salidas. El protocolo admite `pointer` opcional en `input.audio.end`; la captura Windows (WASAPI) sigue siendo un hueco declarado.
- **Correcciones de clientes y empaquetado (#322/#331/#935/#381/#455/#1066):** scroll en líneas de rueda y límite Windows, retención de frames para turnos lentos, captura Windows actualizada y correcciones del MSI/launcher. No se firmó ni publicó ningún instalador.

## Producto, MCP y benchmarks (I6)

- **MCP (#1178):** IDs de tarea persistentes por puerto a través de reinicios del cerebro.
- **Proveedores (#448):** cabeceras custom por proveedor `openai-compatible`, con validación y rechazo de cabeceras de credenciales.
- **Endpoint propio (#1244):** configuración en onboarding/Settings de la app Swift. La verificación de UI requiere macOS/Swift.
- **Benchmarks (#830/#902):** `scripts/bench_click.py` y `scripts/bench_export.py`; son controles de primer clic/exportación, no una medición de voz → primer cambio.

## Cuenta DeepSeek vía OAuth (`deepseek-account`)

- **Proveedor nuevo:** `deepseek-account:deepseek-flash` usa la sesión OAuth de la cuenta DeepSeek, no `DEEPSEEK_API_KEY`. Reutiliza de forma perezosa el grant que DeepSeek Harness ya tiene iniciado en la máquina o usa el login de Freefall. Se envía como `x-dsh-auth-token` a Chat Completions, con streaming, `thinking` desactivado y NORM1000; también acepta imágenes (comprobado con `deepseek-flash`).
- **Login propio:** `freefall deepseek-account login`, `status` y `logout`. Implementa PKCE S256 con callback loopback, `auth_init`/`auth_exchange`/`auth_cancel` y revocación best-effort. En Windows guarda su token cifrado con DPAPI en `%USERPROFILE%\.freefall\deepseek-account.bin`; nunca lo escribe en config, logs ni salida. `login --no-browser` y `--timeout` están disponibles. En el preview Windows empaquetado se invoca como `freefall-cli.cmd deepseek-account ...`.
- **Alcance:** el protocolo es el de DeepSeek Harness, no un OAuth público para terceros; puede cambiar. La interfaz Swift de macOS y la selección de modelos en la app no se modificaron. La verificación nativa de este host es Windows; Linux/macOS usan el almacenamiento de archivo 0600 como fallback.
- **Verificación local:** suite Python completa **4938 passed, 84 skipped**; `doctor --ping` real con `deepseek-account:deepseek-flash` respondió `ok`; el cliente Windows instalado completó una tarea dry-run contra el brain con `provider=deepseek-account:deepseek-flash`. El login nativo completó `auth_init` y el timeout/cancelación reales; el intercambio completo en navegador no se validó con la cuenta y se sigue usando el grant OAuth ya existente de DSH. El MSI de este árbol se construyó localmente (no firmado) y no se instaló para todos los usuarios porque requiere UAC; la instalación de usuario quedó en `%LOCALAPPDATA%\Programs\Freefall` con entrada de Start menu.
- **Documentación:** [docs/deepseek-account.md](docs/deepseek-account.md).

## Portabilidad y verificación en Windows

Parte del trabajo previo se dedicó a que la suite y los comandos se comporten igual en Windows y macOS/Linux: pruebas host-neutrales, conservación de teclas en comandos instantáneos, mapeo del pointer al píxel pedido, pruebas de entrada/ventana y correcciones de la suite de cliente. Estos cambios están incluidos en la base de `main`.

## Verificación de este corte

- Suite Python completa en Windows: **4912 passed, 84 skipped, 0 failed**.
- `ruff check src tests` y `ruff format --check` (contenido LF): limpios.
- Rust 1.98.1 local: pruebas del workspace, `clippy --workspace --all-targets -- -D warnings` y `cargo fmt --check` verdes.
- CI del fork: se ejecuta en el push final; validará Ubuntu, macOS, Rust multiplataforma, Swift y empaquetado. Las pruebas Swift/UI y de audio real Linux/Windows siguen requiriendo la plataforma/hardware correspondiente.

## Límites y pendientes conocidos

- No se ejecutó evidencia auditiva real de TTS (M3) ni de captura Linux con micrófono (M4); no se sustituyeron por fakes.
- En la integración I1–I7a el MSI no se construyó localmente (faltaban .NET SDK/WiX/Python 3.13 en el host); la adición OAuth sí construyó un MSI local con esas herramientas, no firmado y no instalado para todos los usuarios por UAC. La captura Windows real requiere `FREEFALL_WINDOWS_E2E=1` en un escritorio/CI Windows.
- La medición real F3/M7 con Whisper local/escritorio no se ejecutó; el arnés determinista `bench voice --simulated` sí.
- SelfForge mantiene abiertos SF3/SF10 por falta de una clave/proveedor real; no se cerraron con `fake:`.
- Faro F3/F4–F8 y las decisiones D de los diferidos (MCP tools, undo, evidencia, apps de escritorio, localización, ASR/TTS extendidos) requieren revisión del propietario.

## Licencia y atribución

- Freefall: licencia MIT, copyright del proyecto original y sus contribuyentes. Se conserva el [README.md](README.md) y el archivo [LICENSE](LICENSE).
- Frases de Opensky usadas por el libro de comandos: licencia MIT, aviso en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Este fork no reclama autoría sobre el trabajo original de Freefall; las adiciones descritas se distribuyen bajo la misma licencia del repositorio.
