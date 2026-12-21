# ROADMAP — quill

Plan incremental de desarrollo para **quill** (`quill` / `git quill`), alineado con la arquitectura por capas (`domain` → `core` → `adapters` → `cli`) y trazable 1:1 con [TASK.md](TASK.md).

---

## Resumen de fases

| Fase | Nombre | Estado | Enfoque principal |
| :---: | :--- | :---: | :--- |
| **Fase 0** | Bootstrap & Documentación | Completada | Limpieza previa, repo `quill`, empaquetado, 8 docs, remoto GitHub y respaldo |
| **Fase 1** | Dominio & Core | Completada | Entidades, errores, configuración, escáner `SEC-*`, validador y planificador |
| **Fase 2** | Adaptadores Externos | Completada | `git_client` (`shell=False`), `openrouter` (`httpx`), `clipboard` y tests con fakes |
| **Fase 3** | CLI & UX | Completada | Interfaz Typer/Rich/Questionary, todos los flags y pruebas de integración |
| **Fase 4** | Pruebas, Calidad & Empaquetado Global | Completada | Casos límite, `ruff`, `mypy`, `pytest`, instalación global y smoke test en `PATH` |

---

## Fase 0 — Bootstrap & Documentación

**Estado:** Completada en este hito.

### Objetivo
Establecer bases limpias, arquitectura acordada, controles DevSecOps y trazabilidad documental antes de escribir código de producción.

### Entregables
- Limpieza del proyecto previo (`git-commiter`).
- Creación del repositorio local `C:\Users\Henrik\Music\Projects\quill` y remoto `https://github.com/Anderson-Oloroso/quill`.
- Configuración de proyecto en `pyproject.toml`:
  - Entrypoints duales `quill = "quill.cli.app:run"` y `git-quill = "quill.cli.app:run"`.
  - Dependencias de runtime y desarrollo (`pytest`, `ruff`, `mypy` strict).
- Configuración de `.gitignore` (entornos Python, caches, secretos `.env*`, certificados y `.quill.local.json`).
- Suite completa de **8 documentos**:
  1. `README.md`
  2. `docs/ENTITY.md`
  3. `docs/ROADMAP.md`
  4. `docs/ARCHITECTURE.md`
  5. `docs/STACK_TECH.md`
  6. `docs/SECURITY.md`
  7. `docs/DECISIONS.md`
  8. `docs/TASK.md`
- Respaldo de contexto/arquitectura en Obsidian (vault de memoria del proyecto).

### Criterios de aceptación verificables
- [x] `pyproject.toml` válido con `requires-python = ">=3.11"`, `hatchling` y entrypoints `quill` / `git-quill`.
- [x] `.gitignore` excluye `.env`, `.env.*` (conservando `!.env.example`), `*.pem`, `*.key`, `*.p12` y `.quill.local.json`.
- [x] Los 8 documentos están redactados, enlazados entre sí y sin contradicciones en comandos, `ExitCode`, rutas de config ni nombres de modelos.
- [x] Cero secretos reales en archivos del repositorio.
- [x] Remoto GitHub (`Anderson-Oloroso/quill`) configurado y sincronizado.

---

## Fase 1 — Dominio & Core

**Estado:** Completada (`ruff check .`, `mypy src/` strict y `100` tests en verde).

### Objetivo
Implementar el núcleo puro de dominio y reglas de negocio desacoplado de Git, red y terminal.

### Entregables
- `src/quill/__init__.py` (metadatos y `__version__`).
- `src/quill/domain/__init__.py`.
- `src/quill/domain/models.py`:
  - `GlobalConfig`, `LocalConfig`, `AppConfig`
  - `FileChange`, `DiffContext`
  - `SecurityFinding`, `SanitizationResult`
  - `CommitProposal`, `PRDescription`
  - `ExitCode` (`0`, `1`, `2`, `3`, `4`, `130`)
- `src/quill/domain/errors.py`:
  - `QuillError`, `ConfigError`, `GitError`, `SecurityBlockError`, `ProtectedBranchError`, `LLMError`
- `src/quill/core/__init__.py`.
- `src/quill/core/config.py`: lectura y fusión en cascada (`~/.config/quill/config.json` → `.quill.json` → `.quill.local.json` → `OPENROUTER_API_KEY`).
- `src/quill/core/sanitizer.py`:
  - Catálogo de reglas `SEC-001`–`SEC-012` + `SEC-FILE`.
  - Doble compuerta: escaneo **Pre-LLM antes de truncar** el diff a `8,000` caracteres, y escaneo **Pre-commit**.
- `src/quill/core/validator.py`:
  - Validación de rama protegida por defecto (`main`, `master`, `develop`).
  - Regex estricta *Conventional Commits*: `^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9-]+\))?!?: .{1,72}$`.
  - Lógica de reintentos (máx. `2`) y fallback offline.
- `src/quill/core/planner.py`:
  - Orquestación de modo interactivo, `--check` (prioridad absoluta sobre `--auto`), `--auto`, `-b [nombre]`, `--atomic`, `--body`, `--amend`, `--undo` y `--pr`.
- `tests/conftest.py`.
- `tests/unit/test_config.py`.
- `tests/unit/test_sanitizer.py`.
- `tests/unit/test_validator.py`.

### Criterios de aceptación verificables
- `domain/` y `core/` no importan `typer`, `rich`, `questionary`, `httpx` ni `pyperclip`.
- La compuerta Pre-LLM detecta un secreto ubicado después del carácter `8,000` del diff (prueba unitaria dedicada).
- Cada regla `SEC-001`–`SEC-012` y `SEC-FILE` tiene al menos un caso positivo (bloqueo) y un caso negativo (no falso positivo).
- La regex acepta ejemplos válidos en inglés imperativo sin punto final y rechaza mayúsculas iniciales, tipos inválidos, puntos finales o longitudes `>72`.
- `uv run mypy src/` pasa con `strict = true` y `uv run pytest tests/unit/test_config.py tests/unit/test_sanitizer.py tests/unit/test_validator.py` pasa en verde.

---

## Fase 2 — Adaptadores Externos

**Estado:** Completada (`ruff check .`, `mypy src/` strict y `120` tests en verde).

### Objetivo
Encapsular todas las integraciones con el sistema operativo, Git, GitHub CLI, OpenRouter y portapapeles bajo contratos tipados y seguros.

### Entregables
- `src/quill/adapters/__init__.py`.
- `src/quill/adapters/git_client.py`:
  - Wrapper seguro para `git` y `gh` con `subprocess.run(..., shell=False, encoding="utf-8")`.
  - Detección de rama actual, estado *staged/unstaged*, diff completo, verificación de si `HEAD` ya fue pusheado (para `--amend` y `--undo`).
  - Creación/cambio de rama (`-b`), commit, `git push -u origin <rama>` (para `-b --auto`) y `gh pr create --body-file -` (para `--pr --open`).
- `src/quill/adapters/openrouter.py`:
  - Cliente `httpx` hacia OpenRouter API con timeouts, encabezados seguros y manejo de errores HTTP/red (`LLMError`).
  - Generación de mensajes *Conventional Commits*, soporte para `--body`, `--atomic` y `--pr`, con hasta `2` reintentos automáticos en validación.
  - Nunca registra ni imprime `OPENROUTER_API_KEY`.
- `src/quill/adapters/clipboard.py`:
  - Copia mediante `pyperclip` con manejo defensivo de excepciones en entornos *headless* (Linux sin `xclip`/`xsel`/Wayland).
- `tests/unit/test_git_client.py` (con repositorios temporales y/o fakes de ejecución).
- `tests/unit/test_openrouter.py` (usando `httpx.MockTransport` sin llamadas reales de red).

### Criterios de aceptación verificables
- Ninguna llamada a `subprocess` usa `shell=True` (verificado además por `ruff` regla `S602`/`S603`).
- `gh pr create` recibe el cuerpo exclusivamente por `stdin` (`--body-file -`).
- `--amend` y `--undo` lanzan error controlado si el commit ya existe en el remoto.
- Los tests de `openrouter.py` cubren respuesta válida, retry tras formato inválido (hasta 2 intentos), agotamiento de reintentos y errores 401/429/5xx/timeout usando `httpx.MockTransport`.
- `clipboard.py` no rompe la ejecución cuando el entorno carece de servidor gráfico.

---

## Fase 3 — CLI & UX

**Estado:** Completada (`ruff check .`, `mypy src/` strict y `133` tests en verde, 0 advertencias).

### Objetivo
Construir la experiencia de usuario completa en terminal con **Typer**, **Rich** y **Questionary**, exponiendo los comandos duales `quill` y `git quill`.

### Entregables
- `src/quill/cli/__init__.py`.
- `src/quill/cli/ui.py`:
  - Componentes `rich` (paneles de diff resumido, tablas de hallazgos de seguridad, spinners de LLM, mensajes de error claros).
  - Flujos `questionary` (confirmación, edición de mensaje, selección de rama o acción en fallback offline).
  - Manejo limpio de `KeyboardInterrupt` → `ExitCode.CANCELLED` (`130`).
- `src/quill/cli/app.py`:
  - Función `run()` conectada a `[project.scripts]` (`quill` y `git-quill`).
  - Subcomandos: `config`, `init`.
  - Flags completos: `--check`, `-b [nombre]`, `--auto`, `--pr`, `--open`, `--base <rama>`, `--atomic`, `--body`, `--amend`, `--undo`, `--force-main`.
  - Mapeo estricto de excepciones de dominio a códigos de salida (`0`, `1`, `2`, `3`, `4`, `130`).
- `tests/integration/test_cli.py`:
  - Invocación con `CliRunner` cubriendo todos los comandos, flags, prioridad de `--check` sobre `--auto`, bloqueo en rama protegida (`ExitCode 4`), bloqueo por secretos (`ExitCode 3`), errores de flags (`ExitCode 2`) y cancelación (`ExitCode 130`).

### Criterios de aceptación verificables
- Todos los flags y subcomandos funcionan de manera idéntica al invocarse como `quill` o `git quill`.
- `--check --auto` jamás hace commit, push ni llama a OpenRouter.
- Intentar commit en `main`/`master`/`develop` sin `-b` ni `--force-main` termina exactamente con código `4`.
- Detectar un secreto termina exactamente con código `3` antes de contactar a OpenRouter o crear el commit.
- `uv run pytest tests/integration/test_cli.py` pasa completamente en verde.

---

## Fase 4 — Pruebas, Calidad & Empaquetado Global

**Estado:** Completada (`v0.1.0` instalada globalmente en `PATH`; `ruff`, `mypy --strict` y `138` tests en verde).

### Objetivo
Endurecer casos límite, alcanzar verificación limpia en calidad estática/tipos/pruebas y validar el uso real global en `PATH`.

### Entregables
- Cobertura de casos límite (repositorios vacíos, sin cambios *staged*, archivos binarios, diffs `>8,000` chars con secretos al inicio y al final, rutas con espacios y caracteres Unicode en Windows/Linux, HEAD desacoplado, ausencia de `gh` en `--pr --open`).
- Verificación limpia de herramientas configuradas en `pyproject.toml`:
  - `uv run ruff check .`
  - `uv run mypy src/`
  - `uv run pytest`
- Instalación global en el entorno del sistema:
  - `uv tool install --editable .` (y validación de build `uv tool install .`).
- Smoke tests globales ejecutados desde un directorio **externo** al repositorio `quill`:
  - `quill --help`
  - `git quill --help`
  - `quill --check`

### Criterios de aceptación verificables
- `ruff check .` finaliza con `0` errores y `0` advertencias.
- `mypy src/` finaliza con `0` errores en modo `strict = true`.
- `pytest` ejecuta toda la suite unitaria e integración con `0` fallos.
- `quill --help`, `git quill --help` y `quill --check` responden correctamente desde cualquier directorio del sistema operativo.
- `README.md` y `docs/TASK.md` quedan actualizados reflejando el estado final liberado (`v0.1.0`).
