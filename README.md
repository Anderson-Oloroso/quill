# quill

> CLI interactivo y dual (`quill` / `git quill`) que automatiza flujos de trabajo Git con protección de ramas, escaneo de secretos Pre-flight, generación de *Conventional Commits* vía OpenRouter y descripciones de Pull Request.

[![Python](https://img.shields.io/badge/Python-%3E%3D3.11-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![uv](https://img.shields.io/badge/package%20manager-uv-DE5FE9)](https://docs.astral.sh/uv/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](https://opensource.org/licenses/MIT)
[![Status](https://img.shields.io/badge/Status-v0.2.1-brightgreen)](#estado-del-proyecto)

---

## Estado del proyecto

> **v0.2.1 — Instaladores rápidos `install.ps1` / `install.sh`, plantillas de PR y mejoras de `--pr`.**
> `quill` está implementado, verificado (`ruff`, `mypy --strict`, suite `pytest` en verde) e instalado globalmente en el `PATH` con los ejecutables `quill` y `git-quill` (ver [CHANGELOG.md](CHANGELOG.md), [ROADMAP.md](docs/ROADMAP.md) y [TASK.md](docs/TASK.md)).

---

## Objetivo

**quill** reduce la fricción y los errores humanos en el ciclo diario de Git sin sacrificar seguridad ni control:

1. **Protege ramas críticas** (`main`, `master`, `develop` por defecto) impidiendo commits accidentales sin creación explícita de rama (`-b`) o confirmación consciente (`--force-main`).
2. **Blinda el diff antes de salir de tu máquina** mediante una doble compuerta de escaneo de secretos (`SEC-001`–`SEC-012` + `SEC-FILE`) tanto **Pre-LLM** (antes de truncar el diff a `8,000` caracteres) como **Pre-commit**.
3. **Estandariza el historial** generando mensajes *Conventional Commits* en inglés, modo imperativo, minúscula inicial y sin punto final, validados contra una expresión regular estricta con hasta 2 reintentos automáticos y fallback offline interactivo.
4. **Acelera la colaboración** generando descripciones estructuradas de Pull Request (`--pr`) con opción de crearlas directamente vía `gh` CLI (`--pr --open`).

---

## Características principales

- **Invocación dual nativa:** gracias a los entrypoints `quill` y `git-quill` en `pyproject.toml`, funciona igual como `quill <comando>` o como subcomando nativo de Git `git quill <comando>`.
- **Flujo interactivo por defecto:** revisa estado, valida seguridad, propone mensaje de commit con `questionary` + `rich` y permite aceptar, editar, regenerar o cancelar limpiamente (`ExitCode` `130`).
- **Modo auditoría seguro (`--check`):** inspecciona rama, archivos y secretos sin modificar el repositorio ni llamar al LLM. **Tiene prioridad absoluta sobre `--auto`.**
- **Planificación atómica (`--atomic`):** separa cambios heterogéneos en múltiples commits cohesivos.
- **Protección de historial (`--amend` y `--undo`):** permite enmendar o deshacer el último commit **únicamente si no ha sido pusheado** al remoto.
- **Configuración en capas:** soporte de configuración global (`~/.config/quill/config.json`), configuración compartida del repo (`.quill.json`) y override personal gitignored (`.quill.local.json`), más `OPENROUTER_API_KEY`.
- **Multiplataforma:** compatibilidad Windows y Linux usando `pathlib`, UTF-8 explícito, `shell=False` en subprocesos y fallback graceful cuando el portapapeles no está disponible (entornos *headless*).
- **Transparencia de comandos Git (modo aprendizaje):** antes de ejecutar cualquier comando real de Git o `gh` desde `subprocess`, imprime el comando exacto en texto tenue con `Rich` (`[dim]→ git checkout -b feat/openrouter-client[/dim]`, `[dim]→ git push -u origin feat/openrouter-client[/dim]`). Está **activado por defecto** en todos los modos (incluido `--auto`). En `--check` (*dry-run*) muestra los comandos simulados como `[dim][dry-run] → git commit -m "..."[/dim]`. Puede desactivarse con `-q` / `--quiet`.
- **Sin secretos persistidos:** la documentación y las plantillas jamás almacenan claves reales.

---

## Uso dual (`quill` / `git quill`)

En `[project.scripts]` de `pyproject.toml` se declaran dos scripts que apuntan al mismo punto de entrada (`quill.cli.app:run`):

```toml
[project.scripts]
quill = "quill.cli.app:run"
git-quill = "quill.cli.app:run"
```

Como Git descubre automáticamente cualquier ejecutable llamado `git-<subcomando>` disponible en `PATH`, ambos comandos son equivalentes:

```bash
quill --check
git quill --check
quill --help
git-quill --help   # Nota: Git intercepta `git quill --help` buscando página man/html local.
```

---

## Stack técnico

| Capa | Tecnología / Versión (`pyproject.toml`) | Rol |
| :--- | :--- | :--- |
| Lenguaje | `Python >=3.11` | Tipado moderno, `StrEnum`/`IntEnum`, mejoras de rendimiento |
| Empaquetado | `uv` + `hatchling` | Gestión rápida de entorno, resolución e instalación global en `PATH` |
| CLI | `typer>=0.15.0` | Comandos, flags y ayuda autodocumentada |
| Renderizado | `rich>=13.9.0` | Tablas, paneles de diff, alertas de seguridad y spinners |
| Prompts TUI | `questionary>=2.1.0` | Menús interactivos, confirmaciones y edición en terminal |
| HTTP / LLM | `httpx>=0.28.0` | Cliente HTTP hacia OpenRouter API (timeouts, retries, mocks) |
| Portapapeles | `pyperclip>=1.9.0` | Copia de mensajes/PR con fallback en entornos *headless* |
| Integración PR | `gh` CLI *(opcional)* | Publicación directa con `gh pr create --body-file -` (`shell=False`) |
| Calidad | `pytest>=8.3.0`, `ruff>=0.9.0`, `mypy>=1.14.0` | Pruebas, lint/seguridad estática (`S`) y tipado estricto (`strict = true`) |

Consulta la justificación técnica completa y comparativas en [docs/STACK_TECH.md](docs/STACK_TECH.md).

---

## Instalación global en `PATH`

### Instalación rápida (1 comando, recomendada)

Los instaladores verifican si existe `uv` (lo instalan automáticamente si falta), descargan el wheel del último Release de GitHub (con *fallback* a `git+https`) y exponen tanto `quill` como `git-quill` en tu `PATH`:

**Windows (PowerShell):**
```powershell
irm https://raw.githubusercontent.com/Anderson-Oloroso/quill/main/install.ps1 | iex
```

**Linux / macOS (Bash/Zsh):**
```bash
curl -LsSf https://raw.githubusercontent.com/Anderson-Oloroso/quill/main/install.sh | sh
```

**Fijar una versión específica:**
```powershell
# Windows (PowerShell)
$env:QUILL_VERSION = "v0.2.1"; irm https://raw.githubusercontent.com/Anderson-Oloroso/quill/main/install.ps1 | iex
```
```bash
# Linux / macOS
curl -LsSf https://raw.githubusercontent.com/Anderson-Oloroso/quill/main/install.sh | QUILL_VERSION=v0.2.1 sh
```

**O directamente con `uv` desde el `.whl` del Release:**
```bash
uv tool install https://github.com/Anderson-Oloroso/quill/releases/download/v0.2.1/quill-0.2.1-py3-none-any.whl
```

### Prerrequisitos (instalación manual desde el repo)

- Python `>=3.11`
- `uv` instalado y disponible en `PATH`
- `git` disponible en `PATH`
- *(Opcional)* `gh` (GitHub CLI) autenticado si deseas usar `--pr --open`

### Opción A: Instalación editable para desarrollo (recomendada en local)

```bash
# Desde C:\Users\Henrik\Music\Projects\quill (Windows) o el directorio del repo (Linux)
uv tool install --editable .
```

### Opción B: Instalación estándar desde el repositorio

```bash
uv tool install .
```

### Verificación en `PATH`

**Windows (PowerShell):**
```powershell
Get-Command quill, git-quill
quill --help
git-quill --help
```

**Linux / macOS (Bash/Zsh):**
```bash
which quill git-quill
quill --help
git-quill --help
```

*(En caso de que el directorio de binarios de `uv` no esté en `PATH`, ejecuta `uv tool update-shell` y reinicia la terminal).*

---

## Configuración inicial

quill resuelve su configuración en tres niveles (más variable de entorno):

1. **Global de usuario:** `~/.config/quill/config.json` (en Windows: `%USERPROFILE%\.config\quill\config.json`).
2. **Local del repositorio (versionable):** `.quill.json`.
3. **Override local personal (ignorado por Git en `.gitignore`):** `.quill.local.json`.
4. **Variable de entorno:** `OPENROUTER_API_KEY` *(tiene prioridad para credenciales; no se versiona nunca)*.

### Asistente global (`quill config`)

Configura el modelo de OpenRouter, preferencias por defecto y verificación de API key:

```bash
quill config
# equivalente:
git quill config
```

### Inicialización por repositorio (`quill init`)

Crea `.quill.json` con la política del repositorio (por ejemplo, ramas protegidas como `main`, `master`, `develop`, convenciones de alcance o rama base de PR):

```bash
quill init
# equivalente:
git quill init
```

### Variables de entorno (placeholder sintético)

**Windows (PowerShell):**
```powershell
$env:OPENROUTER_API_KEY = "<TU_OPENROUTER_API_KEY>"
```

**Linux / macOS (Bash/Zsh):**
```bash
export OPENROUTER_API_KEY="<TU_OPENROUTER_API_KEY>"
```

---

## Tabla completa de comandos y flags

Todos los comandos y flags son válidos tanto con `quill` como con `git quill`:

| Comando / Flag | Descripción | Comportamiento clave |
| :--- | :--- | :--- |
| *(sin flags)* | Modo interactivo por defecto | Analiza cambios, ejecuta escaneo de secretos, propone *Conventional Commit*, permite editar/aceptar/cancelar |
| `--check` | Auditoría Pre-flight en modo solo lectura | **Prioridad absoluta sobre `--auto`**. Reporta rama, estado, hallazgos `SEC-*` y comandos simulados con `[dry-run] → ...` sin modificar Git ni llamar al LLM |
| `-b [nombre]` | Crea/cambia a una rama de trabajo | Desbloquea operaciones desde ramas protegidas (`main`, `master`, `develop`). Si se omite `[nombre]`, sugiere uno |
| `--auto` | Ejecución no interactiva | Acepta la propuesta validada y hace commit; combinado con `-b --auto` ejecuta `git push -u origin <rama>` |
| `--pr` | Genera descripción de Pull Request | Usa `<base>...HEAD`, detecta `pull_request_template.md` (`.github/`, `PULL_REQUEST_TEMPLATE/`, `docs/` o raíz), extrae `Closes #N`, ofrece revisión interactiva y copia al portapapeles |
| `--pr --open` | Crea la PR en GitHub | Verifica/empuja la rama si es local y ejecuta `gh pr create --body-file -` con `shell=False` usando la descripción generada |
| `--base <rama>` | Rama destino para diff/PR | Define la rama base usada al construir el contexto de `--pr` (por defecto la rama base configurada) |
| `--template <nombre>` | Plantilla de PR explícita | Selecciona una plantilla cuando existen varias en `.github/PULL_REQUEST_TEMPLATE/` (requiere `--pr`) |
| `--draft` | Abre el PR como borrador | Pasa `--draft` a `gh pr create` (requiere `--pr --open`) |
| `--label <etiqueta>` | Añade etiqueta(s) al PR | Repetible; pasa `--label` de forma segura a `gh pr create` (requiere `--pr --open`) |
| `--reviewer <usuario>` | Solicita revisor(es) al PR | Repetible; pasa `--reviewer` de forma segura a `gh pr create` (requiere `--pr --open`) |
| `--atomic` | Planificación en commits atómicos | Agrupa cambios por responsabilidad lógica para evitar commits monolíticos |
| `--body` | Incluye cuerpo detallado en el commit | Añade contexto técnico (`body`) debajo del encabezado *Conventional Commit* |
| `--amend` | Enmienda el último commit | Reescribe el mensaje/contenido del commit previo **solo si no ha sido pusheado** |
| `--undo` | Revierte el último commit (`soft`) | Deshace el último commit conservando los cambios **solo si no ha sido pusheado** |
| `--force-main` | Permite commit directo en rama protegida | Omite el bloqueo `ExitCode 4` de forma explícita y consciente (no desactiva el escaneo de secretos) |
| `-q`, `--quiet` | Oculta la traza de comandos Git/`gh` | Desactiva el modo aprendizaje (transparencia de comandos) para salida mínima; por defecto está desactivado |
| `config` | Gestión de configuración global | Crea/edita `~/.config/quill/config.json` y valida `OPENROUTER_API_KEY` |
| `init` | Inicialización del repositorio | Crea `.quill.json` con políticas locales y ramas protegidas por defecto |

### Códigos de salida (`ExitCode`)

| Código | Significado |
| :---: | :--- |
| `0` | Operación completada correctamente |
| `1` | Error de ejecución, Git o fallo no recuperable |
| `2` | Error de uso o flags CLI inválidos |
| `3` | Bloqueo de seguridad Pre-flight (secreto o archivo prohibido detectado) |
| `4` | Bloqueo de rama protegida sin `-b` ni `--force-main` |
| `130` | Cancelación por el usuario (`Ctrl+C` / rechazo interactivo) |

---

## Ejemplos de uso

```bash
# 1. Auditoría rápida antes de cualquier commit (solo lectura, prioridad sobre --auto)
quill --check
git quill --check --auto

# 2. Flujo interactivo guiado en la rama actual
quill
git quill

# 3. Crear rama nueva, generar commit válido y subirla automáticamente
quill -b feat/auth-refresh --auto
git quill -b --auto

# 4. Planificar cambios en commits atómicos con cuerpo explicativo
quill --atomic --body

# 5. Generar descripción de PR contra develop y abrirla con gh CLI
quill --pr --base develop --open
git quill --pr --base develop

# 6. Enmendar o deshacer el último commit no pusheado
quill --amend
git quill --undo

# 7. Commit explícito en rama protegida (solo bajo responsabilidad del autor)
quill --force-main --body

# 8. Salida mínima ocultando los comandos Git/gh (desactiva el modo aprendizaje)
quill --auto --quiet
git quill -b feat/cache-layer --auto -q

# 9. Configuración inicial
quill config
git quill init
```

### Estándar de mensajes *Conventional Commits*

quill valida cada propuesta generada por el LLM contra esta expresión regular estricta (inglés, verbo en imperativo, minúscula inicial, sin punto final):

```regex
^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9-]+\))?!?: .{1,72}$
```

Si la respuesta no cumple la regla, se ejecutan hasta **2 reintentos automáticos** con retroalimentación; si persiste el error o no hay conexión, quill activa un **fallback offline interactivo**.

---

## Arquitectura y árbol del proyecto

El diseño sigue arquitectura por capas (`domain` → `core` → `adapters` → `cli`). Árbol real implementado en `v0.1.0`:

```text
quill/
├── pyproject.toml                  # [Fase 0 - existente] Metadatos, scripts, deps, ruff/mypy/pytest
├── .gitignore                      # [Fase 0 - existente] Excluye caches, secretos y .quill.local.json
├── README.md                       # [Fase 0 - existente] Guía principal de usuario y referencia
├── docs/                           # [Fase 0 - existente] Documentación técnica completa
│   ├── ENTITY.md                   #   Modelo de dominio, entidades y esquemas de config
│   ├── ROADMAP.md                  #   Plan incremental por fases (Fase 0–4)
│   ├── ARCHITECTURE.md             #   Capas, flujo de datos y diagramas de secuencia
│   ├── STACK_TECH.md               #   Justificación del stack y compatibilidad OS
│   ├── SECURITY.md                 #   Reglas SEC-001–SEC-012 + SEC-FILE y threat model
│   ├── DECISIONS.md                #   ADRs (Architecture Decision Records)
│   └── TASK.md                     #   Checklist granular sincronizado con ROADMAP.md
├── src/quill/                      # [Implementado: Fases 1–3]
│   ├── __init__.py                 #   [Fase 1] Metadatos y versión del paquete
│   ├── domain/                     #   [Fase 1] Tipos puros y jerarquía de errores
│   │   ├── __init__.py
│   │   ├── models.py               #     GlobalConfig, LocalConfig, AppConfig, FileChange,
│   │   │                           #     DiffContext, SecurityFinding, SanitizationResult,
│   │   │                           #     CommitProposal, PRDescription, ExitCode
│   │   └── errors.py               #     QuillError, ConfigError, GitError,
│   │                               #     SecurityBlockError, ProtectedBranchError, LLMError
│   ├── core/                       #   [Fase 1] Lógica de negocio sin I/O acoplado
│   │   ├── __init__.py
│   │   ├── config.py               #     Carga y fusión de config global/local/env
│   │   ├── pr_template.py          #     Descubrimiento seguro de PR templates, issues y render offline
│   │   ├── sanitizer.py            #     Doble compuerta SEC-001–SEC-012 + SEC-FILE y truncado 8,000 chars
│   │   ├── validator.py            #     Regex estricta Conventional Commits y reglas de rama
│   │   └── planner.py              #     Orquestación de flujo interactivo, --auto y --atomic
│   ├── adapters/                   #   [Fase 2] Integraciones externas
│   │   ├── __init__.py
│   │   ├── git_client.py           #     Wrapper seguro de git y gh (shell=False, UTF-8)
│   │   ├── openrouter.py           #     Cliente httpx a OpenRouter + reintentos
│   │   └── clipboard.py            #     pyperclip con fallback headless
│   └── cli/                        #   [Fase 3] Capa de presentación e interacción
│       ├── __init__.py
│       ├── app.py                  #     Aplicación Typer (entrypoints quill y git-quill)
│       └── ui.py                   #     Componentes Rich y prompts Questionary
└── tests/                          # [Implementado: Fases 1–4]
    ├── conftest.py                 #   Fixtures compartidas y repos Git temporales
    ├── unit/
    │   ├── test_config.py          #   [Fase 1] Precedencia y validación de configuración
    │   ├── test_sanitizer.py       #   [Fase 1] Reglas SEC-001–SEC-012, SEC-FILE y truncado
    │   ├── test_validator.py       #   [Fase 1] Regex Conventional Commits y casos borde
    │   ├── test_git_client.py      #   [Fase 2] Comandos Git/gh con fakes y shell=False
    │   └── test_openrouter.py      #   [Fase 2] Respuestas, reintentos y errores (MockTransport)
    └── integration/
        └── test_cli.py             #   [Fase 3] Flujos E2E, flags y ExitCode (0,1,2,3,4,130)
```

---

## Controles de seguridad resumidos

- **Doble compuerta de escaneo (`SEC-001`–`SEC-012` + `SEC-FILE`):**
  1. **Pre-LLM:** inspecciona el diff **completo antes** de truncarlo a `8,000` caracteres; cualquier secreto bloquea el envío a OpenRouter (`ExitCode 3`).
  2. **Pre-commit:** revalida archivos preparados (`.env`, claves privadas, certificados, etc.) antes de crear el commit.
- **Ejecución segura de subprocesos:** todas las llamadas a `git` y `gh` utilizan listas de argumentos con `shell=False` y paso del cuerpo de PR por `stdin` (`gh pr create --body-file -`).
- **Prevención de daños en historial:** `--amend` y `--undo` verifican que el commit no haya sido publicado en el remoto antes de ejecutar cambios.
- **Protección de secretos en config:** `.quill.local.json` y `.env*` están excluidos en `.gitignore`; la API key se recomienda vía variable de entorno `OPENROUTER_API_KEY`.

Detalle completo en [docs/SECURITY.md](docs/SECURITY.md).

---

## Calidad de código

Las verificaciones configuradas en `pyproject.toml` (también ejecutadas automáticamente en GitHub Actions `.github/workflows/ci.yml` en Ubuntu/Windows con Python `3.11` y `3.12`) son:

```bash
# Linting y reglas de seguridad estática (E, F, W, I, N, UP, B, S, SIM, RUF)
uv run ruff check .

# Verificación estricta de tipos (mypy strict = true)
uv run mypy src/

# Pruebas unitarias e integración
uv run pytest
```

---

## Versionado y Releases

`quill` sigue [Semantic Versioning 2.0.0](https://semver.org/lang/es/) y mantiene el historial en [CHANGELOG.md](CHANGELOG.md) bajo [Keep a Changelog 1.1.0](https://keepachangelog.com/es-ES/1.1.0/).

Para publicar una nueva versión (controlado automáticamente por `.github/workflows/release.yml` y `.github/release.yml`):

1. Actualiza la versión en `pyproject.toml` y `src/quill/__init__.py`.
2. Mueve los cambios de `[Unreleased]` a `## [X.Y.Z] - YYYY-MM-DD` en [CHANGELOG.md](CHANGELOG.md).
3. Haz commit en `main`, crea el tag anotado y súbelo:
   ```bash
   git tag -a vX.Y.Z -m "release: vX.Y.Z"
   git push origin main --follow-tags
   ```
El workflow verifica la consistencia del tag contra `pyproject.toml`, `__init__.py` y `CHANGELOG.md`, corre `ruff`, `mypy --strict` y `pytest`, construye el *wheel* y *sdist* con `uv build`, y publica el GitHub Release con las notas extraídas del changelog.

---

## Documentación técnica

| Documento | Contenido |
| :--- | :--- |
| [CHANGELOG.md](CHANGELOG.md) | Historial de versiones bajo *Keep a Changelog* y *SemVer* |
| [docs/ENTITY.md](docs/ENTITY.md) | Entidades de dominio, errores y esquemas JSON de configuración |
| [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) | Arquitectura por capas, responsabilidades y flujos de ejecución |
| [docs/SECURITY.md](docs/SECURITY.md) | Catálogo `SEC-001`–`SEC-012` + `SEC-FILE`, doble compuerta y mitigaciones |
| [docs/STACK_TECH.md](docs/STACK_TECH.md) | Justificación del stack, comparativas y soporte Windows/Linux |
| [docs/DECISIONS.md](docs/DECISIONS.md) | ADRs (Decisiones de Arquitectura registradas) |
| [docs/ROADMAP.md](docs/ROADMAP.md) | Plan incremental por fases (Fases 0–4) y criterios de aceptación |
| [docs/TASK.md](docs/TASK.md) | Checklist granular de tareas (`T0.x`–`T4.x`) sincronizado con el roadmap |

---

## Autoría y licencia

- **Autor:** Henrik Anderson Oloroso García ([`Anderson-Oloroso`](https://github.com/Anderson-Oloroso))
- **Repositorio:** [https://github.com/Anderson-Oloroso/quill](https://github.com/Anderson-Oloroso/quill)
- **Licencia:** [MIT](LICENSE)
