# Architecture Decision Records (ADRs) — `quill`

> **Fase:** 0 (Especificación Arquitectónica) · **Repositorio:** `https://github.com/Anderson-Oloroso/quill`  
> **Referencias:** [pyproject.toml](../pyproject.toml) · [ENTITY.md](./ENTITY.md) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [SECURITY.md](./SECURITY.md)

---

## Índice de Decisiones

| ID | Título | Estado | Impacto principal |
|---|---|---|---|
| [ADR-001](#adr-001-uv--hatchling--src-layout--instalacion-global-editable) | `uv` + `hatchling` + `src/` layout + `uv tool install --editable .` | Aceptado | Tooling, empaquetado e instalación local reproducible |
| [ADR-002](#adr-002-arquitectura-limpia-por-capas-en-dag-estrictamente-aciclico) | Arquitectura limpia por capas (`domain/`, `core/`, `adapters/`, `cli/`) frente a módulos planos | Aceptado | Testabilidad, mantenibilidad y acoplamiento nulo |
| [ADR-003](#adr-003-typer--rich--questionary-frente-a-argparse-o-click-puro) | `Typer` + `Rich` + `Questionary` frente a `argparse`/`click` puro | Aceptado | UX CLI interactiva, tipado y soporte Windows/Linux |
| [ADR-004](#adr-004-openrouter-via-httpx-directo--modelos-ligeros--fallback-offline) | `OpenRouter` vía `httpx` directo + modelos ligeros + Fallback Offline determinista | Aceptado | Latencia, dependencias mínimas y resiliencia sin red |
| [ADR-005](#adr-005-precedencia-absoluta-de---check-sobre---auto-y-proteccion-de-ramas) | Precedencia absoluta de `--check` sobre `--auto` y bloqueo de ramas protegidas (`--force-main`) | Aceptado | Seguridad operativa y prevención de accidentes |
| [ADR-006](#adr-006-dataclasses-de-stdlib-mypy---strict-subprocess-seguro-y-doble-compuerta) | `dataclasses` tipadas de stdlib (`mypy --strict`), `subprocess` sin `shell=True` y doble compuerta Pre-flight | Aceptado | DevSecOps, rendimiento e integridad estática |
| [ADR-007](#adr-007-dual-entrypoint-quill-y-git-quill-para-subcomando-nativo-de-git) | Dual entrypoint (`quill` y `git-quill`) para invocación nativa como `git quill` | Aceptado | Ergonomía CLI multiplataforma |
| [ADR-008](#adr-008-transparencia-de-comandos-git-por-defecto-modo-aprendizaje-y-flag---quiet---q) | Transparencia de comandos Git por defecto (modo aprendizaje) y flag `--quiet` / `-q` | Aceptado | UX, aprendizaje y desacoplamiento DAG |

---

## ADR-001: `uv` + `hatchling` + `src/` layout + instalación global editable

- **Estado:** Aceptado (Fase 0)
- **Contexto:** `quill` es una CLI Python 3.11+ que debe desarrollarse, probarse y verificarse rápidamente en Windows y Linux, y además invocarse desde cualquier repositorio Git del usuario sin activar manualmente un virtualenv. Se requiere gestión determinista de dependencias de ejecución (`typer`, `rich`, `questionary`, `httpx`, `pyperclip`) y de desarrollo (`pytest`, `ruff`, `mypy`) siguiendo PEP 621 / PEP 735.
- **Decisión:** Adoptar **`uv`** como gestor de entornos y dependencias, **`hatchling`** como *build backend* mínimo configurado en `[tool.hatch.build.targets.wheel] packages = ["src/quill"]`, layout **`src/`** (`src/quill/`), e instalación global de desarrollo mediante **`uv tool install --editable .`**.
- **Alternativas descartadas:**
  - *Layout plano (`quill/` en raíz):* permite importar por error el código fuente sin instalar el paquete en `pytest`, ocultando errores de empaquetado y entrypoints.
  - *`poetry` / `pipenv` + `setuptools`:* configuración más pesada, resolución notablemente más lenta y mayor superficie de mantenimiento para un paquete puro Python sin extensiones C.
  - *Instalación global con `pip install -e .` en el Python del sistema:* contamina librerías globales y genera conflictos entre proyectos en Windows/Linux.
- **Consecuencias positivas:**
  - Entornos aislados y reproducibles en segundos con `uv`, más grupo `dev` nativo (`dependency-groups`).
  - Los tests importan estrictamente el paquete de `src/quill/`, garantizando paridad entre ejecución en tests y wheel distribuido.
  - `uv tool install --editable .` expone `quill` y `git-quill` globalmente reflejando cambios de código al instante en un entorno aislado.
- **Consecuencias negativas:**
  - Requiere que el desarrollador tenga `uv` instalado en su máquina (documentado en `README.md`).
  - Los usuarios finales que prefieran `pipx` también son compatibles por cumplir PEP 621 estándar, aunque `uv` es la ruta principal.

---

## ADR-002: Arquitectura limpia por capas en DAG estrictamente acíclico

- **Estado:** Aceptado (Fase 0)
- **Contexto:** Una CLI que integra Git, escaneo de secretos, prompts de IA, portapapeles, `gh` CLI e interfaz interactiva suele degenerar en un script monolítico acoplado donde probar reglas de validación o sanitización exige levantar repositorios reales, API keys y TTY interactiva.
- **Decisión:** Estructurar `src/quill/` en cuatro capas estrictas dispuestas como grafo acíclico dirigido (DAG):
  - `domain/` (`models.py`, `errors.py`): modelos inmutables y errores sin dependencias externas ni I/O.
  - `core/` (`config.py`, `sanitizer.py`, `validator.py`, `planner.py`): lógica de negocio pura, dependiente solo de `domain/` y stdlib (y puertos `Protocol` para infraestructura).
  - `adapters/` (`git_client.py`, `openrouter.py`, `clipboard.py`): implementaciones concretas con `subprocess`, `httpx` y `pyperclip`.
  - `cli/` (`app.py`, `ui.py`): *Composition Root* que ensambla configuración, adaptadores y presentación (`Typer` + `Rich` + `Questionary`).
- **Alternativas descartadas:**
  - *Módulos planos en raíz del paquete (`git.py`, `ai.py`, `sec.py`, `main.py`):* facilita importaciones circulares, mezcla lógica de negocio con `print`/`subprocess` y encarece los tests unitarios.
  - *Arquitectura hexagonal multi-paquete (plugins/DI container pesado):* sobreingeniería innecesaria para una CLI de un solo paquete; los `Protocol` tipados de Python bastan para desacoplar sin frameworks.
- **Consecuencias positivas:**
  - `sanitizer`, `validator`, `config` y `planner` se prueban al 100 % en memoria en milisegundos.
  - Cero importaciones circulares verificables en revisión y en `mypy --strict`.
  - Sustituir OpenRouter por otro proveedor LLM o añadir una salida no interactiva solo afecta a `adapters/` o `cli/`, sin tocar `domain/` ni `core/`.
- **Consecuencias negativas:**
  - Mayor número de archivos y necesidad de mantener contratos `Protocol` explícitos para una codebase inicialmente pequeña.
  - Exige disciplina en revisiones para impedir que `core/` importe `rich`, `typer` o `httpx` directamente.

---

## ADR-003: `Typer` + `Rich` + `Questionary` frente a `argparse`/`click` puro

- **Estado:** Aceptado (Fase 0)
- **Contexto:** `quill` debe ofrecer dos experiencias igual de sólidas: (a) uso interactivo atractivo con selección de archivos, edición/confirmación de commits y tablas de hallazgos de seguridad; y (b) uso automatizado en scripts/CI con flags claros, `--help` preciso y códigos de salida deterministas.
- **Decisión:** Utilizar **`typer>=0.15.0`** para el parseo tipado de flags/subcomandos, **`rich>=13.9.0`** para paneles, tablas, diffs resumidos y salida accesible sin depender de códigos ANSI crudos, y **`questionary>=2.1.0`** para prompts interactivos con navegación por teclado en Windows y Linux.
- **Alternativas descartadas:**
  - *`argparse` de stdlib:* reduce dependencias pero obliga a escribir manualmente validación de tipos, formato de ayuda y menús interactivos frágiles con `input()`.
  - *`click` puro:* excelente base (de hecho subyace en `Typer`), pero más verboso con decoradores repetitivos cuando ya existen type hints nativos de Python 3.11+.
  - *`textual` (TUI pantalla completa):* excesivo para una CLI rápida orientada a ejecutarse en segundos dentro del flujo de terminal; rompe la continuidad con el scrollback de `git`.
- **Consecuencias positivas:**
  - Parsing declarativo alineado con los type hints de Python 3.11+ y documentación `--help` coherente automáticamente.
  - Visualización legible de hallazgos `SEC-*`, estados de rama protegida y propuestas de commit/PR tanto en PowerShell/Windows Terminal como en bash/zsh.
  - Aislamiento estricto: las tres librerías viven exclusivamente en `src/quill/cli/`.
- **Consecuencias negativas:**
  - `questionary` carece de stubs completos para `mypy --strict`, lo cual exige un override acotado en `[[tool.mypy.overrides]]` dentro de `pyproject.toml`.
  - Requiere detectar terminales no interactivos (`not sys.stdin.isatty()`) para degradar de forma segura o exigir `--auto` sin colgar el proceso.

---

## ADR-004: `OpenRouter` vía `httpx` directo + modelos ligeros + Fallback Offline determinista

- **Estado:** Aceptado (Fase 0)
- **Contexto:** Generar mensajes Conventional Commits y descripciones de PR es una tarea de baja latencia y costo mínimo que no justifica instalar SDKs propietarios grandes ni bloquear al desarrollador cuando no hay conexión a internet, no existe `OPENROUTER_API_KEY` o el LLM devuelve formato inválido.
- **Decisión:** Consumir la API REST compatible con OpenAI de **OpenRouter** directamente mediante **`httpx>=0.28.0`** (con timeouts explícitos, TLS verificado y sin SDK de terceros), priorizando modelos ligeros/económicos configurables por el usuario (`default_model` + `fallback_model`), aplicando validación regex + hasta **2 reintentos correctivos** y degradando automáticamente a un **Fallback Offline determinista** basado en los archivos/cambios de `DiffContext`.
- **Alternativas descartadas:**
  - *SDK oficial de `openai` o `langchain`:* añade árboles de dependencias pesados, aumenta el tiempo de arranque de la CLI y acopla la herramienta a abstracciones innecesarias para un único endpoint `POST /chat/completions`.
  - *Fallo duro (`ExitCode 1`) si falta API key o falla la red:* bloquea el trabajo diario del desarrollador offline y degrada la confiabilidad de `quill` frente a `git commit`.
  - *Modelos de razonamiento pesados por defecto:* elevan la latencia por commit (de ~1 s a >10 s) y el coste sin mejora proporcional en un subject de `<= 72` caracteres.
- **Consecuencias positivas:**
  - Arranque ligero de la CLI y control total sobre cabeceras, timeouts, redacción de errores HTTP y mocking en `pytest` mediante `httpx.MockTransport`.
  - Compatibilidad con decenas de proveedores desde una única clave `OPENROUTER_API_KEY`.
  - Garantía operativa: `quill` **siempre** produce un `CommitProposal` válido según Conventional Commits, incluso en modo avión o tras tres respuestas inválidas del LLM.
- **Consecuencias negativas:**
  - Es necesario mantener manualmente el esquema JSON de request/response y el manejo de códigos HTTP (`401`, `429`, `5xx`).
  - La calidad semántica del Fallback Offline es más genérica (basada en tipo/alcance/conteo de archivos) que la generada con contexto de diff por el LLM.

---

## ADR-005: Precedencia absoluta de `--check` sobre `--auto` y bloqueo de ramas protegidas (`--force-main`)

- **Estado:** Aceptado (Fase 0)
- **Contexto:** En automatizaciones, alias de shell o hooks locales es frecuente combinar flags por error (por ejemplo `quill --auto --check`) o ejecutar commits por descuido directamente en `main`, `master` o `develop`. Una precedencia ambigua o permisos implícitos podría mutar el repositorio o contaminar la rama principal.
- **Decisión:**
  1. Establecer **precedencia absoluta e inmutable de `--check` sobre `--auto`**: si ambos flags están presentes, se emite un aviso informativo y la ejecución se realiza estrictamente en modo solo lectura (sin stagear, sin commitear, sin crear ramas y sin pushear).
  2. Bloquear por defecto cualquier commit directo en ramas protegidas (`main`, `master`, `develop` por defecto, extensibles vía configuración) devolviendo **`ExitCode.PROTECTED_BRANCH (4)`**, salvo que el usuario cree una rama nueva con **`-b <nombre>`** o autorice explícitamente el commit directo con **`--force-main`**.
  3. Prohibir que `--auto` o `--force-main` desactiven las compuertas de seguridad Pre-flight.
- **Alternativas descartadas:**
  - *Rechazar `--check --auto` con error `2`:* más rígido; permitir que gane `--check` aplica el principio de mínimo privilegio (*safe by default*) y evita que un script de auditoría accidentalmente escriba cambios.
  - *Usar solo una confirmación interactiva para ramas protegidas:* no protege contra modo `--auto` ni scripts no interactivos; el código de salida dedicado `4` permite detección programática clara.
  - *Permitir bypass de seguridad con `--force-main` o `--no-verify`:* mezcla dos preocupaciones distintas (flujo de ramas vs fuga de secretos) y abre un riesgo crítico de exposición de credenciales.
- **Consecuencias positivas:**
  - Seguridad por defecto: las combinaciones accidentales nunca realizan acciones destructivas ni commits no autorizados.
  - Integración limpia en CI/CD y hooks gracias a códigos de salida diferenciados (`3` seguridad, `4` rama protegida).
- **Consecuencias negativas:**
  - Quien realmente necesite commitear en `main` en repos personales pequeños debe pasar `--force-main` (o ajustar `protected_branches` en `.quill.json`).
  - La UI debe explicar claramente por qué `--check` prevaleció cuando el usuario también pasó `--auto`.

---

## ADR-006: `dataclasses` de stdlib (`mypy --strict`), `subprocess` seguro y doble compuerta Pre-flight

- **Estado:** Aceptado (Fase 0)
- **Contexto:** `quill` ejecuta binarios externos (`git` y `gh`), procesa diffs con potenciales secretos antes de enviarlos a una API externa (OpenRouter) y debe mantener un arranque instantáneo en cada invocación de terminal. En paralelo, las reglas `ruff` (`select = [..., "S", ...]`) y `mypy --strict` ya están exigidas en `pyproject.toml`.
- **Decisión:**
  1. Modelar el dominio con **`@dataclass(frozen=True, slots=True)`** y **`StrEnum`/`IntEnum`** de la librería estándar en lugar de `pydantic`, validando fronteras externas en `core/config.py` y `adapters/openrouter.py` bajo **`mypy --strict`**.
  2. Ejecutar todo comando `git` y `gh` exclusivamente mediante `subprocess.run(argv, shell=False, ...)` con lista explícita de argumentos, separador `--` para rutas ambiguas y **`gh pr create --body-file -`** recibiendo el Markdown por `stdin`.
  3. Implementar una **doble compuerta Pre-flight** (`SEC-001`–`SEC-012` + `SEC-FILE`):
     - **Compuerta 1 (`pre_llm`):** escanea el **diff completo sin truncar** *antes* de recortarlo a `8,000` caracteres y *antes* de llamar a OpenRouter.
     - **Compuerta 2 (`pre_commit`):** re-escanea los cambios efectivos justo *antes* de ejecutar `git commit` (cubre también cambios stageados/editados y Fallback Offline).
- **Alternativas descartadas:**
  - *`pydantic` v2 para modelos internos:* excelente para APIs HTTP complejas, pero añade una dependencia compilada y sobrecarga de validación/arranque innecesaria cuando las entradas JSON locales son pequeñas y acotadas.
  - *`shell=True` o interpolación de cadenas (`f"gh pr create --body '{md}'"`):* vulnerable a inyección de comandos en títulos/diffs/Markdown con comillas, `$()`, backticks o diferencias entre PowerShell y `/bin/sh`.
  - *Escanear solo los primeros `8,000` caracteres enviados al LLM:* dejaría sin detectar secretos ubicados después del byte `8,000` del diff (falso negativo crítico).
- **Consecuencias positivas:**
  - Arranque veloz, cero dependencias de validación externas y cumplimiento estricto de `ruff` (`S603` controlado en un único adaptador) y `mypy --strict`.
  - Protección total contra inyección de shell y contra fugas de secretos en líneas tardías del diff o en modo offline.
- **Consecuencias negativas:**
  - La validación de esquemas JSON externos (configuración y respuesta de OpenRouter) debe escribirse explícitamente en funciones tipadas con tests unitarios rigurosos.
  - Escaneo duplicado (Pre-LLM y Pre-commit) añade unos milisegundos extra por commit, costo despreciable frente al riesgo de exfiltrar credenciales.

---

## ADR-007: Dual entrypoint (`quill` y `git-quill`) para subcomando nativo de Git

- **Estado:** Aceptado (Fase 0)
- **Contexto:** Los desarrolladores suelen alternar entre invocar herramientas standalone (`quill --pr`) y subcomandos integrados en su memoria muscular de Git (`git quill --pr`). Git descubre automáticamente cualquier ejecutable llamado `git-<nombre>` ubicado en el `PATH` y lo expone como `git <nombre>`, tanto en Windows como en Linux.
- **Decisión:** Declarar **ambos entrypoints** en `[project.scripts]` de `pyproject.toml` apuntando exactamente a la misma función `run()` del *Composition Root*:
  ```toml
  [project.scripts]
  quill = "quill.cli.app:run"
  git-quill = "quill.cli.app:run"
  ```
- **Alternativas descartadas:**
  - *Solo `quill` + alias manual en `[alias]` de `~/.gitconfig`:* exige configuración extra por usuario y se rompe si el usuario comparte scripts entre máquinas.
  - *Wrapper script separado en shell (`.sh` / `.bat`):* duplica lógica y falla al cruzar Windows/Linux.
  - *Dos implementaciones distintas de `main()`:* viola DRY y arriesga divergencias de flags o códigos de salida.
- **Consecuencias positivas:**
  - Paridad del 100 % entre `quill <args>` y `git quill <args>` sin código duplicado ni configuración manual en Git.
  - Funciona de forma nativa tras `uv tool install --editable .` tanto en PowerShell/CMD como en bash/zsh.
- **Consecuencias negativas:**
  - En mensajes de `--help` o errores, `prog_name` debe normalizarse de forma limpia (o mostrarse claramente como `quill`) para no confundir al usuario al invocarse vía `git-quill`.
  - Si en Windows el directorio de scripts de `uv tool` no está en `PATH`, `git quill` no se resolverá hasta añadirlo y reabrir la terminal (se documenta en verificación post-instalación).

---

## ADR-008: Transparencia de comandos Git por defecto (modo aprendizaje) y flag `--quiet` / `-q`

- **Estado:** Aceptado (Fase 0)
- **Contexto:** Una herramienta de automatización Git corre el riesgo de convertirse en una "caja negra" que oculta qué comandos se ejecutan sobre el repositorio y el remoto, dificultando tanto la depuración como el aprendizaje continuo de Git (ramas, staging, commits, `fetch`, `push` y `gh pr create`).
- **Decisión:**
  1. **Activado por defecto en todos los modos (incluido `--auto`):** antes de ejecutar cualquier comando real de Git o `gh` vía `subprocess`, se imprime el comando exacto en texto tenue/gris mediante `Rich` (por ejemplo: `[dim]→ git checkout -b feat/openrouter-client[/dim]` o `[dim]→ git push -u origin feat/openrouter-client[/dim]`).
  2. **Prefijo explícito en `--check` (*dry-run*):** las operaciones de escritura simuladas se muestran como `[dim][dry-run] → <comando>[/dim]` (por ejemplo: `[dim][dry-run] → git commit -m "..."[/dim]`) sin ejecutar mutaciones en Git.
  3. **Opt-out con `--quiet` / `-q`:** flag booleano (`False` por defecto) que oculta la traza de comandos cuando se desea una salida mínima.
  4. **Desacoplamiento estricto (DAG acíclico):** `adapters/git_client.py` no importa `Rich`; recibe un callback opcional `on_command: Callable[[Sequence[str], bool], None] | None = None` (`dry_run: bool`). `cli/ui.py` implementa `render_command(argv, *, dry_run=False, quiet=False)` formateando con `shlex.join`, aplicando `rich.markup.escape()` y sin imprimir nunca contenido de `stdin` ni secretos. `cli/app.py` conecta el hook con `-q` / `--quiet`.
- **Alternativas descartadas:**
  - *Modo `--verbose` opt-in:* mantiene oculto el comportamiento real por defecto y pierde el valor didáctico y de auditabilidad inmediata.
  - *Importar `Rich` directamente dentro de `adapters/git_client.py`:* rompe la arquitectura por capas definida en [ADR-002](#adr-002-arquitectura-limpia-por-capas-en-dag-estrictamente-aciclico) y complica las pruebas unitarias del adaptador.
- **Consecuencias positivas:**
  - Transparencia total y aprendizaje activo de Git en cada ejecución, incluso con `--auto` y `--check`.
  - Mantiene intacto el DAG acíclico y la seguridad de salida (`rich.markup.escape()` y cero fuga de `stdin`/secretos).
  - Salida compacta disponible en cualquier momento con `-q` / `--quiet`.
- **Consecuencias negativas:**
  - Incrementa ligeramente las líneas de salida en terminal por defecto (mitigable con `-q` / `--quiet` en scripts o entornos donde se prefiera salida mínima).
