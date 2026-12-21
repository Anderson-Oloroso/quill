# STACK_TECH — quill

Justificación técnica de cada herramienta, librería y configuración definida en [pyproject.toml](../pyproject.toml), junto con comparativas frente a alternativas descartadas y estrategia de compatibilidad Windows/Linux.

---

## Resumen de versiones (`pyproject.toml`)

| Categoría | Paquete / Herramienta | Restricción | Uso en `quill` |
| :--- | :--- | :--- | :--- |
| Runtime | Python | `>=3.11` | Base del proyecto (classifiers 3.11 y 3.12) |
| Gestor | `uv` | Actual | Entornos virtuales, lockfile, ejecución e instalación global (`uv tool install`) |
| Build backend | `hatchling` | `[build-system]` | Empaquetado estándar PEP 517/621 con `packages = ["src/quill"]` |
| CLI | `typer` | `>=0.15.0` | Entrypoints `quill` / `git-quill`, comandos, flags y ayuda |
| Salida visual | `rich` | `>=13.9.0` | Tablas, paneles, colores semánticos y spinners |
| Interactividad | `questionary` | `>=2.1.0` | Prompts interactivos (confirmación, edición, menús) |
| HTTP / API | `httpx` | `>=0.28.0` | Cliente HTTP hacia OpenRouter API + soporte de mocks |
| Portapapeles | `pyperclip` | `>=1.9.0` | Copia de mensajes/PR con fallback en entornos *headless* |
| LLM Provider | OpenRouter API | HTTPS REST | Acceso unificado y configurable a modelos LLM |
| PR CLI *(opcional)* | `gh` (GitHub CLI) | Externa | Creación de PRs vía `gh pr create --body-file -` (`shell=False`) |
| Testing | `pytest` | `>=8.3.0` | Pruebas unitarias e integración (`testpaths = ["tests"]`) |
| Linter/Seguridad | `ruff` | `>=0.9.0` | Estilo, modernización y análisis estático de seguridad (`S`) |
| Tipado | `mypy` | `>=1.14.0` | Verificación estática con `strict = true` |

---

## Justificación detallada

### 1. Python `>=3.11`
- Incluye `enum.StrEnum` / mejoras en `IntEnum` útiles para `ExitCode`, excepciones con `.add_note()`, `tomllib` nativo y mejoras significativas de tiempo de arranque frente a 3.9/3.10 (crítico en una herramienta CLI invocada con frecuencia).
- Permite anotaciones modernas (`X | Y`, `list[str]`, `dict[str, Any]`) sin depender de `from __future__ import annotations` en todos los módulos.
- *Alternativa descartada:* Python 3.9/3.10 (fin de vida cercano o ya sin soporte activo y sintaxis menos expresiva).

### 2. `uv` + `hatchling`
- **`uv`:** unifica creación de `.venv`, resolución ultrarrápida de dependencias, ejecución reproducible (`uv run pytest`, `uv run ruff check .`) e **instalación global aislada en `PATH`** (`uv tool install --editable .` y `uv tool install .`), ideal para exponer tanto `quill` como `git-quill` sin contaminar el Python del sistema.
- **`hatchling`:** backend PEP 621 minimalista, estándar en ecosistemas modernos, con soporte directo para layout `src/` (`packages = ["src/quill"]`).
- *Alternativas descartadas:*
  - `pip` + `venv` manuales: más lentos y sin gestión integrada de `uv tool`.
  - `poetry`: mayor sobrecarga de configuración y tiempo de arranque frente a `uv` + `hatchling`.
  - `setuptools`: configuración más verbosa y legado innecesario para un paquete nuevo.

### 3. `typer>=0.15.0`
- Define comandos (`config`, `init`) y flags (`--check`, `-b`, `--auto`, `--pr`, `--open`, `--base`, `--atomic`, `--body`, `--amend`, `--undo`, `--force-main`) directamente a partir de firmas tipadas.
- Integración nativa con `rich` para mensajes de ayuda legibles y con `CliRunner` para pruebas de integración en `tests/integration/test_cli.py`.
- Permite registrar dos scripts idénticos (`quill` y `git-quill`) apuntando a `quill.cli.app:run`.
- *Alternativas descartadas:*
  - `argparse`: verboso, menos ergonómico para UX moderna y ayuda coloreada.
  - `click` puro: potente, pero requiere más código repetitivo que `typer` (que se apoya en `click` por debajo).

### 4. `rich>=13.9.0`
- Renderiza tablas de hallazgos de seguridad (`SEC-001`–`SEC-012` + `SEC-FILE`), paneles de diff, comparaciones de propuestas de commit y estados de progreso con excelente contraste tanto en PowerShell/Windows Terminal como en terminales POSIX.
- Detecta automáticamente si la salida está redirigida (no-TTY) evitando secuencias ANSI rotas en scripts CI.
- *Alternativa descartada:* `print()` + códigos ANSI manuales (frágil en Windows y difícil de mantener).

### 5. `questionary>=2.1.0`
- Proporciona selección con flechas, confirmaciones `y/N` y edición inline sobre `prompt_toolkit`, ofreciendo una experiencia interactiva fluida en el flujo por defecto y en el fallback offline.
- Nota de tipado: `pyproject.toml` incluye `ignore_missing_imports = true` en `[[tool.mypy.overrides]]` porque `questionary` no distribuye stubs completos.
- *Alternativas descartadas:*
  - `input()` nativo: UX pobre para editar mensajes de commit o elegir acciones.
  - `inquirer`: menor compatibilidad con Windows Terminal frente a `prompt_toolkit`/`questionary`.

### 6. `httpx>=0.28.0`
- Cliente HTTP moderno con soporte estricto de timeouts diferenciados (conexión, lectura), verificación TLS por defecto y API limpia para reintentos controlados.
- **`httpx.MockTransport`:** permite probar en `tests/unit/test_openrouter.py` respuestas 200, 401, 429, 5xx, timeouts y ciclos de retry de *Conventional Commits* **sin acceder a la red ni depender de monkeypatches frágiles**.
- *Alternativas descartadas:*
  - `requests`: sin soporte nativo de `MockTransport` tan limpio ni modernización async futura.
  - `urllib.request`: API excesivamente verbosa y manejo incómodo de errores/timeouts.

### 7. `pyperclip>=1.9.0`
- Permite copiar al portapapeles la descripción de PR (`--pr`) o mensajes generados en Windows y Linux.
- Dado que en servidores Linux/SSH/WSL *headless* puede faltar `xclip`, `xsel` o `wl-copy`, el adaptador `src/quill/adapters/clipboard.py` envuelve las llamadas con fallback graceful (muestra la salida en consola sin fallar la ejecución).
- Nota de tipado: `pyperclip` está incluido en `[[tool.mypy.overrides]]` con `ignore_missing_imports = true`.
- *Alternativa descartada:* invocar manualmente `clip.exe` / `pbcopy` / `xclip` (mayor deuda de mantenimiento por plataforma).

### 8. OpenRouter API (proveedor LLM)
- Expone una API REST compatible con formato estándar de chat completions, permitiendo cambiar de modelo desde `~/.config/quill/config.json` o `.quill.json` sin modificar el código de `quill`.
- Se autentica exclusivamente mediante `OPENROUTER_API_KEY` (sin acoplar al proyecto a un SDK propietario pesado de un solo proveedor).
- *Alternativa descartada:* SDKs específicos por proveedor (`openai`, `anthropic`, `google-genai`): añaden múltiples dependencias transitivas y rigidez innecesaria para una CLI ligera.

### 9. `gh` CLI (opcional, integración PR)
- Se utiliza únicamente cuando el usuario solicita `--pr --open`.
- Se invoca mediante `gh pr create --body-file -` pasando el contenido Markdown por `stdin` y con `shell=False`, delegando la autenticación GitHub al llavero seguro de `gh` en lugar de almacenar tokens de GitHub en `quill`.
- Si `gh` no está instalado o no está autenticado, `quill` reporta un error accionable (`ExitCode 1`) y mantiene disponible la salida/portapapeles de `--pr`.

### 10. Suite de calidad (`pytest`, `ruff`, `mypy`)
- **`pytest>=8.3.0`:** configurado con `testpaths = ["tests"]`, `pythonpath = ["src"]` y `addopts = "-ra -q"`.
- **`ruff>=0.9.0`:** reemplaza `flake8`, `isort` y `bandit` básico con un único binario ultrarrápido. Reglas activas en `pyproject.toml`:
  - `E`, `F`, `W` (pycodestyle/pyflakes)
  - `I` (orden de imports)
  - `N` (convenciones PEP 8)
  - `UP` (modernización Python 3.11+)
  - `B` (bugbear)
  - `S` (seguridad estática tipo bandit; detecta `shell=True`, secretos obvios, etc.; `S101` permitido solo en `tests/**` para `assert`)
  - `SIM` (simplificación)
  - `RUF` (reglas propias de Ruff)
  - `line-length = 100`, `target-version = "py311"`
- **`mypy>=1.14.0`:** configurado con `strict = true`, `warn_return_any = true`, `warn_unused_configs = true`, `mypy_path = "src"`. Garantiza contratos fiables entre `domain/`, `core/`, `adapters/` y `cli/`.

---

## Estrategia de compatibilidad Windows / Linux

| Aspecto | Decisión técnica | Impacto cross-platform |
| :--- | :--- | :--- |
| Rutas de archivos | Uso exclusivo de `pathlib.Path` | Maneja separadores `\` / `/`, espacios y `~/.config/quill/config.json` en ambos SO |
| Codificación | `encoding="utf-8"` explícito (y `errors="replace"` cuando aplique en diffs externos) | Evita `UnicodeDecodeError` por `cp1252` en Windows PowerShell/CMD |
| Subprocesos | Lista de argumentos con `shell=False` | Elimina diferencias de escapado entre `cmd.exe`, PowerShell y `bash`, además de mitigar inyección de comandos |
| Entrypoints | `[project.scripts]` (`quill`, `git-quill`) vía `uv tool install` | Genera shims `.exe` en Windows y ejecutables en Linux automáticamente en `PATH` |
| Cuerpo de PR | `gh pr create --body-file -` vía `stdin` | Evita límites de longitud de línea de comandos y problemas de saltos de línea/comillas |
| Portapapeles | `pyperclip` con try/except + fallback a terminal | Funciona en escritorios Windows/Linux y no rompe en SSH/WSL/CI sin servidor gráfico |
| Salida ANSI | `rich.Console` | Soporte nativo para Windows Terminal, PowerShell moderno, Bash y redirección no-TTY |
| Cancelación | Captura de `KeyboardInterrupt` → `ExitCode 130` | Semántica estándar POSIX respetada en ambos sistemas |
