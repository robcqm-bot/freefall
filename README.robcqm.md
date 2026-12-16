# Freefall — adiciones y mejoras de robcqm-bot

Este fork parte de [Freefall](https://github.com/walidboulanouar/freefall) (MIT) y conserva su documentación y su proyecto original. Este documento resume el trabajo propio añadido; el README original en inglés sigue en [README.md](README.md).

> **No es un proyecto oficial de Freefall.** Es un fork de trabajo. La base, las licencias y la atribución del proyecto original se mantienen.

## Base de este corte

- `main` integra el `main` anterior de este fork (**Freefall v0.1.0**, commit `7709dd5`) con el trabajo de SelfForge, Faro y las mejoras de portabilidad/verificación en Windows.
- El repositorio original ya avanzó a **v0.2.0 / main** después de v0.1.0; esa actualización **no está integrada todavía** en este fork. Ver el [repo original](https://github.com/walidboulanouar/freefall).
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

## Faro v0 — comandos locales y guardián de objetivos

- **Comandos instantáneos multilingües (F1):** libro de frases empaquetado con **64 códigos base** y **247 frases**; scroll arriba/abajo en esos idiomas y, en español, pestaña siguiente/anterior y zoom. El inglés siempre se evalúa primero; la coincidencia es exacta, sin fuzzy matching, sin modelo, sin red y sin claves. Respeta `stt_language` y sigue pasando por el safety gate y el modo de la sesión. Documentado en [docs/commands.md](docs/commands.md).
- **Guardián de objetivo por coordenadas (F2):** si hay un frame más nuevo, compara siempre el objetivo contra el frame actual, con un parche de hasta 240×108 px, tolerancia a ruido JPEG/caret, comprobación de ambos extremos de `drag`, display/tamaño/escala y la ruta local del MCP. Un fallo de decodificación no se trata como igual. No pide frames adicionales ni añade espera por comando. La garantía y sus límites están en la sección **Safety** de [README.md](README.md).
- **Estado:** F1/F2 están implementados y cubiertos por pruebas en este corte; quedan pendientes de revisión del propietario/cierre formal (frases en español y política de la ventana de 1,5 s) y de integrar la evolución posterior del upstream.

Las frases aportadas de Opensky están atribuidas en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

## Portabilidad y verificación en Windows

Parte del trabajo previo se dedicó a que la suite y los comandos se comporten igual en Windows y macOS/Linux: pruebas host-neutrales, conservación de teclas en comandos instantáneos, mapeo del pointer al píxel pedido, pruebas de entrada/ventana y correcciones de la suite de cliente. Estos cambios están incluidos en la base de `main`.

## Verificación de este corte

- Suite Python completa del árbol integrado: **1968 passed, 63 skipped, 0 failed**.
- `ruff check src tests`: limpio.
- Las pruebas Rust/Swift y de protocolo requieren su toolchain/plataforma y se ejecutan en CI o en la máquina correspondiente; la verificación local de este corte fue la suite Python y `ruff check`.

## Licencia y atribución

- Freefall: licencia MIT, copyright del proyecto original y sus contribuyentes. Se conserva el [README.md](README.md) y el archivo [LICENSE](LICENSE).
- Frases de Opensky usadas por el libro de comandos: licencia MIT, aviso en [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).
- Este fork no reclama autoría sobre el trabajo original de Freefall; las adiciones descritas se distribuyen bajo la misma licencia del repositorio.
