# TASK — quill

Checklist granular de implementación sincronizado 1:1 con [ROADMAP.md](ROADMAP.md).

**Convención:**
- `[x]` Completado
- `[ ]` Pendiente / planificado

---

## Fase 0 — Bootstrap & Documentación *(Completada)*

- [x] **T0.1** Limpiar y retirar el proyecto previo (`git-commiter`).
- [x] **T0.2** Inicializar el repositorio local `quill` en `C:\Users\Henrik\Music\Projects\quill`.
- [x] **T0.3** Crear `pyproject.toml` con `hatchling`, `requires-python = ">=3.11"`, entrypoints duales (`quill` y `git-quill`), dependencias de runtime/dev y configuración de `ruff`, `mypy` (`strict = true`) y `pytest`.
- [x] **T0.4** Crear `.gitignore` excluyendo entornos Python, caches, secretos (`.env*`, `*.pem`, `*.key`, `*.p12`), `.quill.local.json` y artefactos locales.
- [x] **T0.5** Redactar `README.md` completo (objetivo, uso dual, instalación en `PATH`, config, tabla de comandos/flags, ejemplos, árbol Fase 0 vs Fases 1–4, seguridad, calidad y enlaces a `docs/`).
- [x] **T0.6** Redactar `docs/ENTITY.md` (entidades de dominio, errores y esquemas JSON de configuración).
- [x] **T0.7** Redactar `docs/ARCHITECTURE.md` (capas `domain`/`core`/`adapters`/`cli`, flujo de datos y diagramas).
- [x] **T0.8** Redactar `docs/SECURITY.md` (catálogo `SEC-001`–`SEC-012` + `SEC-FILE`, doble compuerta Pre-LLM/Pre-commit y mitigaciones).
- [x] **T0.9** Redactar `docs/DECISIONS.md` (ADRs del proyecto).
- [x] **T0.10** Redactar `docs/STACK_TECH.md` (justificación exacta de dependencias de `pyproject.toml`, comparativas y compatibilidad Windows/Linux).
- [x] **T0.11** Redactar `docs/ROADMAP.md` (plan incremental Fases 0–4 con entregables y criterios de aceptación).
- [x] **T0.12** Redactar `docs/TASK.md` (este checklist sincronizado 1:1 con `docs/ROADMAP.md`).
- [x] **T0.13** Configurar remoto GitHub `https://github.com/Anderson-Oloroso/quill` y realizar el respaldo documental en Obsidian.

---

## Fase 1 — Dominio & Core *(Completada)*

- [x] **T1.1** Crear `src/quill/__init__.py` con metadatos y versión `0.1.0`.
- [x] **T1.2** Crear `src/quill/domain/__init__.py` y `src/quill/domain/errors.py` (`QuillError`, `ConfigError`, `GitError`, `SecurityBlockError`, `ProtectedBranchError`, `LLMError`).
- [x] **T1.3** Crear `src/quill/domain/models.py` (`GlobalConfig`, `LocalConfig`, `AppConfig`, `FileChange`, `DiffContext`, `SecurityFinding`, `SanitizationResult`, `CommitProposal`, `PRDescription`, `ExitCode`).
- [x] **T1.4** Crear `src/quill/core/__init__.py` y `src/quill/core/config.py` (resolución `~/.config/quill/config.json` → `.quill.json` → `.quill.local.json` → `OPENROUTER_API_KEY`).
- [x] **T1.5** Crear `src/quill/core/sanitizer.py` con reglas `SEC-001`–`SEC-012` + `SEC-FILE` y doble compuerta (Pre-LLM **antes** de truncar a `8,000` chars y Pre-commit).
- [x] **T1.6** Crear `src/quill/core/validator.py` (ramas protegidas `main`/`master`/`develop`, regex estricta Conventional Commits, máx. 2 reintentos y fallback offline).
- [x] **T1.7** Crear `src/quill/core/planner.py` (prioridad de `--check` sobre `--auto`, flujo interactivo, `-b [nombre]`, `--atomic`, `--body`, `--amend`, `--undo`, `--force-main`, `--pr`).
- [x] **T1.8** Crear `tests/conftest.py` con fixtures reutilizables y utilidades de repositorios temporales.
- [x] **T1.9** Crear `tests/unit/test_config.py` (precedencia de capas, JSON inválido, override gitignored y env var).
- [x] **T1.10** Crear `tests/unit/test_sanitizer.py` (cobertura positiva/negativa de `SEC-001`–`SEC-012`, `SEC-FILE` y detección más allá del carácter `8,000`).
- [x] **T1.11** Crear `tests/unit/test_validator.py` (regex estricta Conventional Commits, ramas protegidas y límite de 2 reintentos).

---

## Fase 2 — Adaptadores Externos *(Completada)*

- [x] **T2.1** Crear `src/quill/adapters/__init__.py`.
- [x] **T2.2** Crear `src/quill/adapters/git_client.py` (wrapper `git` y `gh` con `shell=False`, UTF-8, detección de commit pusheado para `--amend`/`--undo`, `git push -u origin <rama>` en `-b --auto`, `gh pr create --body-file -` y hook opcional `on_command(argv, dry_run)` previo a cada comando real o simulado en `--check`).
- [x] **T2.3** Crear `src/quill/adapters/openrouter.py` (cliente `httpx` hacia OpenRouter API, timeouts, manejo de `LLMError`, sin loggear API keys, retry hasta 2 intentos).
- [x] **T2.4** Crear `src/quill/adapters/clipboard.py` (`pyperclip` con fallback graceful en entornos *headless*).
- [x] **T2.5** Crear `tests/unit/test_git_client.py` (fakes/repos temporales, `shell=False`, bloqueos de `--amend`/`--undo` si ya fue pusheado, construcción de comandos `gh` e invocación del hook `on_command` en ejecución real y `dry_run`).
- [x] **T2.6** Crear `tests/unit/test_openrouter.py` (pruebas con `httpx.MockTransport`: éxito, retry de formato, agotamiento de reintentos, 401/429/5xx y timeout).

---

## Fase 3 — CLI & UX *(Completada)*

- [x] **T3.1** Crear `src/quill/cli/__init__.py`.
- [x] **T3.2** Crear `src/quill/cli/ui.py` (tablas/paneles `rich`, `render_command` en formato `[dim]→ <cmd>[/dim]` y `[dim][dry-run] → <cmd>[/dim]` con `shlex.join` y `rich.markup.escape()`, prompts `questionary`, vista de hallazgos `SEC-*`, fallback offline interactivo y captura de `Ctrl+C` → `130`).
- [x] **T3.3** Crear `src/quill/cli/app.py` con función `run()` (entrypoints `quill` y `git-quill`), subcomandos `config` e `init`, todos los flags obligatorios (incluido `--quiet` / `-q` para ocultar traza; activo por defecto incluso en `--auto`) y mapeo exacto de `ExitCode` (`0`, `1`, `2`, `3`, `4`, `130`).
- [x] **T3.4** Crear `tests/integration/test_cli.py` cubriendo modo interactivo, modo aprendizaje por defecto, `--check` (`[dry-run] → ...`) sobre `--auto`, `--quiet`/`-q`, `-b [nombre]`, `-b --auto`, `--pr`, `--pr --open`, `--base`, `--atomic`, `--body`, `--amend`, `--undo`, `--force-main`, `config`, `init` y todos los códigos de salida.

---

## Fase 4 — Pruebas, Calidad & Empaquetado Global *(Completada)*

- [x] **T4.1** Revisar y cubrir casos límite (repo sin cambios, archivos binarios, diffs `>8,000` chars, rutas con espacios/Unicode, HEAD desacoplado, `gh` ausente y terminal no-TTY).
- [x] **T4.2** Ejecutar `uv run ruff check .` y corregir cualquier observación hasta obtener `0` errores.
- [x] **T4.3** Ejecutar `uv run mypy src/` en modo `strict = true` hasta obtener `0` errores.
- [x] **T4.4** Ejecutar `uv run pytest` completo con `0` fallos.
- [x] **T4.5** Instalar globalmente en `PATH` con `uv tool install --editable .` (verificados ejecutables `quill` y `git-quill`).
- [x] **T4.6** Verificar globalmente `quill --help`, `git-quill --help`, `git quill --version` y `quill --check` / `git quill --check` desde directorio externo (`git quill --help` es interceptado por Git buscando `git-quill.html`).
- [x] **T4.7** Actualizar `README.md` y este `TASK.md` para marcar la liberación de `v0.1.0`.

---

## v0.2.0 — Plantillas de PR y Mejoras de `--pr` *(Completada)*

- [x] **T5.1** Extender `PRDescription` con `rendered_body` y `template_path`.
- [x] **T5.2** Crear `src/quill/core/pr_template.py` (descubrimiento seguro *case-insensitive*, `extract_issue_numbers`, `render_template_offline`).
- [x] **T5.3** Corregir `get_pr_diff_stat` / `get_pr_files` (`<base>...HEAD`) y ampliar `create_pr` (`--draft`, `--label`, `--reviewer`) en `adapters/git_client.py`.
- [x] **T5.4** Adaptar `OpenRouterClient.generate_pr_description` con delimitadores *nonce* para `pr_template` e issues.
- [x] **T5.5** Añadir `--template`, `--draft`, `--label`, `--reviewer`, revisión interactiva de PR y push previo en `cli/app.py` y `cli/ui.py`.
- [x] **T5.6** Añadir pruebas unitarias e integración (`test_pr_template.py` + ampliaciones en `test_git_client.py`, `test_openrouter.py`, `test_validator.py`, `test_cli.py`).
- [x] **T5.7** Publicar `v0.2.0` (`pyproject.toml`, `__init__.py`, `uv.lock`, `CHANGELOG.md`, docs, tag y GitHub Release).
