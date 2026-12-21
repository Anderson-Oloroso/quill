# Changelog

Todos los cambios notables de **quill** se documentan en este archivo.

El formato sigue [Keep a Changelog 1.1.0](https://keepachangelog.com/es-ES/1.1.0/) y el proyecto adhiere a [Semantic Versioning 2.0.0](https://semver.org/lang/es/).

## [Unreleased]

## [0.2.1] - 2026-12-21

### Added
- **Instaladores de 1 comando (`install.ps1` e `install.sh`):** scripts oficiales para Windows (PowerShell 5.1/7+, TLS 1.2) y Linux/macOS (POSIX `sh`) que instalan `uv` si falta, validan `QUILL_VERSION` SemVer opcional, resuelven el `.whl` desde GitHub Releases (con *fallback* a `git+https`), configuran el `PATH` y verifican `quill --version`.
- **`.gitattributes`:** asegura saltos de línea `LF` en `*.sh` y `CRLF` en `*.ps1` para compatibilidad multiplataforma.
- **Publicación de instaladores en Releases:** `.github/workflows/release.yml` adjunta ahora `install.ps1` e `install.sh` junto a `dist/*` en cada GitHub Release.

### Changed
- **Documentación de instalación en `README.md`:** añadidos comandos rápidos de instalación (`irm ... | iex` / `curl ... | sh`), fijado de `QUILL_VERSION`, descarga directa del `.whl` y corrección `git quill --help` → `git-quill --help` en el bloque de verificación.

## [0.2.0] - 2026-12-21

### Added
- **Soporte de plantillas de Pull Request (`pull_request_template.md`):** descubrimiento *case-insensitive* siguiendo precedencia de GitHub (`.github/pull_request_template.md`, `.github/PULL_REQUEST_TEMPLATE/*.md`, `docs/pull_request_template.md`, `pull_request_template.md`) en `core/pr_template.py`.
- **Adaptación inteligente y offline a plantillas:** `OpenRouterClient.generate_pr_description()` envuelve la plantilla en un delimitador con *nonce* independiente solicitando JSON `{"title", "body"}` fiel a sus encabezados y checklists; `render_template_offline()` preserva secciones, comentarios guía y marca checkboxes `- [x]` en modo sin red.
- **Nuevos flags para `--pr`:** `--template <nombre>`, `--draft`, `--label <etiqueta>` (repetible) y `--reviewer <usuario>` (repetible), validados contra inyección de flags en `gh pr create --body-file -`.
- **Revisión interactiva y push previo en PRs:** flujo `Accept / Edit body / Regenerate / Cancel` (`ExitCode 130`) antes de copiar/abrir el PR, y verificación/push automático (`--auto`) o confirmado (interactivo) cuando la rama aún no ha sido publicada en el remoto.
- **Vinculación automática de issues:** `extract_issue_numbers()` detecta referencias en rama (`feat/issue-42`) y commits (`#42`) para sugerir `Closes #N`.
- **`PRDescription` extendido:** nuevos campos opcionales `rendered_body` y `template_path` en `domain/models.py` (100% retrocompatible).

### Fixed
- **Alcance exacto de PR en `adapters/git_client.py`:** `get_pr_diff_stat()` ahora usa `<base>...HEAD` (*merge-base*, consistente con `get_pr_diff()`) y `build_diff_context(base_branch=...)` obtiene los archivos reales del PR con `get_pr_files()` (`git diff --name-status <base>...HEAD`) en lugar de `git status`.

### Security
- **Guardas para plantillas de PR:** rechazo de *symlinks*, validación de permanencia dentro de `repo_root`, tope de `64 KiB`, limpieza `strip_terminal_escapes()` (ANSI/OSC/bidi), aislamiento con *nonce* anti-*Prompt Injection* y re-escaneo en Compuerta 2 (`pre_commit`) antes de copiar o enviar a `gh`.

## [0.1.0] - 2026-12-20

### Added
- **Empaquetado y dual entrypoint (`quill` / `git-quill`):** proyecto Python `3.11+` gestionado con `uv` + `hatchling`, layout `src/quill/`, instalable globalmente en `PATH` vía `uv tool install --editable .`.
- **Arquitectura limpia en capas (`domain/` → `core/` → `adapters/` → `cli/`):**
  - `domain/`: enumeraciones (`ExitCode` `0`/`1`/`2`/`3`/`4`/`130`, `FileStatus`, `ChangeArea`, `Severity`, `ContextCategory`, `CommitType`, `ProposalSource`), *Value Objects* inmutables (`@dataclass(frozen=True, slots=True)`) y jerarquía `QuillError`.
  - `core/`: configuración en cascada (`~/.config/quill/config.json` → `.quill.json` → `.quill.local.json` → `OPENROUTER_API_KEY`), sanitizador de doble compuerta, validador estricto de Conventional Commits y ramas, y planificador (`--check` > `--auto`, `--atomic`, detección de diff mixto, fallbacks offline).
  - `adapters/`: `GitClient` (`subprocess` seguro con hook `on_command` y `get_head_diff()`), `OpenRouterClient` (`httpx`, hasta 2 reintentos correctivos, `suggest_branch()`, `generate_pr_description()`), y `clipboard` (`pyperclip` con degradación *headless*).
  - `cli/`: `QuillUI` (`Rich` + `Questionary`), app `Typer` con todos los comandos y flags obligatorios (`--check`, `-b [nombre]`, `--auto`, `--pr`, `--open`, `--base`, `--atomic`, `--body`, `--amend`, `--undo`, `--force-main`, `-q`/`--quiet`, `--version`, `config`, `init`) y `normalize_cli_args()` para `-b` / `-b --auto`.
- **Modo aprendizaje por defecto (`ADR-008`):** imprime en texto tenue cada comando real (`→ git ...`) o simulado (`[dry-run] → git ...`) incluso en `--auto`; desactivable con `-q` / `--quiet`.
- **Documentación y ADRs:** `README.md` y los 7 documentos técnicos en `docs/` (`ENTITY.md`, `ROADMAP.md`, `ARCHITECTURE.md`, `STACK_TECH.md`, `SECURITY.md`, `DECISIONS.md` `ADR-001`–`ADR-008`, `TASK.md`).
- **Suite de pruebas y calidad:** `138` pruebas `pytest` (unitarias, integración CLI y casos límite: repo limpio, espacios/Unicode, binarios, diff `> 8,000` chars, `HEAD` desacoplado, `gh` ausente), `ruff check .` (con reglas `S`) y `mypy src/` (`strict = true`).

### Security
- **Escáner de secretos de doble compuerta (`exit code 3`):** Compuerta 1 (Pre-LLM sobre diff completo **sin truncar**) y Compuerta 2 (Pre-commit sobre rutas staged, líneas `+` y mensaje/PR final), con política `SEC-FILE` y 12 reglas regex anti-ReDoS (`SEC-001`–`SEC-012`) verificadas en `< 50 ms`.
- **Subprocess endurecido:** prohibición estricta de `shell=True`, resolución vía `shutil.which()`, separador `--` antes de rutas, `--no-ext-diff --no-textconv`, `GIT_TERMINAL_PROMPT=0`, stripping de `OPENROUTER_API_KEY` en entorno hijo, `git commit -F -` y `gh pr create --body-file -` vía `stdin`.
- **Red y configuración seguras:** endpoint fijo HTTPS OpenRouter con `verify=True`, `follow_redirects=False`, streaming limitado a `128 KiB`, delimitadores con nonce anti-Prompt Injection, *allowlist* estricta en `.quill.json`/`.quill.local.json`, rechazo de symlinks/`> 64 KiB` y guardado atómico `0600` POSIX.
- **Protección de ramas e historial:** bloqueo por defecto en `main`, `master` y `develop` (incluso con `--auto`, `exit code 4`) salvo `-b` o `--force-main` (que nunca desactiva secretos); `--amend`/`--undo` bloqueados si `HEAD` ya fue pusheado; `git fetch` fail-closed antes de `git push`.
- **Seguridad en terminal:** `strip_terminal_escapes()` (ANSI/OSC/bidi) + `rich.markup.escape()` obligatorio en todo dato externo y `pretty_exceptions_show_locals=False`.

[Unreleased]: https://github.com/Anderson-Oloroso/quill/compare/v0.2.1...HEAD
[0.2.1]: https://github.com/Anderson-Oloroso/quill/compare/v0.2.0...v0.2.1
[0.2.0]: https://github.com/Anderson-Oloroso/quill/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Anderson-Oloroso/quill/releases/tag/v0.1.0
