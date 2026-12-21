# Arquitectura del Sistema — `quill`

> **Fase:** 0 (Especificación Arquitectónica) · **Estado:** Aprobado  
> **Repositorio:** `https://github.com/Anderson-Oloroso/quill` · **Entrypoints duales:** `quill` y `git-quill` (`quill.cli.app:run`)  
> **Referencias:** [pyproject.toml](../pyproject.toml) · [ENTITY.md](./ENTITY.md) · [SECURITY.md](./SECURITY.md) · [DECISIONS.md](./DECISIONS.md) · [STACK_TECH.md](./STACK_TECH.md) · [ROADMAP.md](./ROADMAP.md) · [TASK.md](./TASK.md)

---

## 1. Principios Arquitectónicos y Grafo DAG

La arquitectura de `quill` aplica **SOLID** y **Puertos/Adaptadores (Hexagonal ligera)** en un grafo acíclico dirigido (**DAG**) estrictamente en una sola dirección:

- **S (Single Responsibility):** cada módulo resuelve una sola responsabilidad (configuración, sanitización, validación, planificación, Git/GH, OpenRouter, portapapeles, CLI, UI).
- **O (Open/Closed):** añadir un nuevo proveedor LLM o una nueva regla `SEC-*` no exige modificar el flujo de orquestación en `core/planner.py`.
- **L (Liskov Substitution):** cualquier fake de test o adaptador alternativo que cumpla los `Protocol` consumidos por `core/` es intercambiable sin efectos secundarios.
- **I (Interface Segregation):** puertos pequeños y específicos (`GitPort`, `LLMPort`, `ClipboardPort`), nunca una fachada monolítica.
- **D (Dependency Inversion):** `core/` depende únicamente de `domain/` y abstracciones `Protocol`; `cli/app.py` actúa como **Composition Root** inyectando `adapters/` concretos.

### Reglas del DAG (sin ciclos permitidos)

```mermaid
flowchart LR
    CLI["cli/ (app.py, ui.py) — Composition Root"]
    ADAPTERS["adapters/ (git_client.py, openrouter.py, clipboard.py)"]
    CORE["core/ (config.py, sanitizer.py, validator.py, planner.py)"]
    DOMAIN["domain/ (models.py, errors.py)"]
    STDLIB["Python 3.11+ stdlib"]
    EXT["Externos: typer, rich, questionary, httpx, pyperclip, subprocess"]

    CLI --> CORE
    CLI --> ADAPTERS
    CLI --> DOMAIN
    CLI --> EXT
    ADAPTERS --> DOMAIN
    ADAPTERS --> EXT
    CORE --> DOMAIN
    CORE --> STDLIB
    DOMAIN --> STDLIB
```

| Capa | Puede importar | Prohibido importar |
|---|---|---|
| `domain/` | stdlib (`dataclasses`, `enum`, `re`, `typing`) | `core/`, `adapters/`, `cli/`, `pathlib`, `subprocess`, librerías de terceros |
| `core/` | `domain/`, stdlib (`json`, `hashlib`, `pathlib`, `re`, `os`, `typing`) | `adapters/`, `cli/`, `typer`, `rich`, `questionary`, `httpx`, `pyperclip`, `subprocess` |
| `adapters/` | `domain/`, stdlib (`subprocess`, `shutil`, `os`, `json`), `httpx`, `pyperclip` | `core/` (salvo tipos/funciones puras si aplica — preferible pasar ya validado desde `cli/`), `cli/`, `typer`, `rich`, `questionary` |
| `cli/` | `domain/`, `core/`, `adapters/`, `typer`, `rich`, `questionary` | Lógica de negocio duplicada, regex `SEC-*`, llamadas directas a `subprocess` o `httpx` |

> **Nota sobre `cli/app.py`:** al ser el *Composition Root*, instancia `AppConfig` vía `core/config.py`, construye `GitClient`, `OpenRouterClient` y `ClipboardAdapter`, los inyecta en `core/planner.py`, delega la presentación a `cli/ui.py` y traduce toda excepción `QuillError` o `KeyboardInterrupt` al `ExitCode` exacto. Fija `pretty_exceptions_show_locals=False` en Typer para evitar fugas de secretos en tracebacks.

---

## 2. Árbol Completo del Repositorio

Refleja los artefactos existentes de **Fase 0** y la estructura exacta planificada para las **Fases 1–4**:

```text
quill/
├── pyproject.toml                  # [Fase 0] hatchling, scripts quill/git-quill, deps, ruff/mypy/pytest
├── .gitignore                      # [Fase 0] Caches, secretos (.env*, *.pem, *.key, *.p12), .quill.local.json
├── README.md                       # [Fase 0] Guía de usuario, instalación PATH y referencia rápida
├── docs/                           # [Fase 0] Suite documental completa (7 archivos)
│   ├── ARCHITECTURE.md             #   Este documento: capas, DAG, matriz CLI y 4 flujos
│   ├── DECISIONS.md                #   ADRs (ADR-001..ADR-007)
│   ├── ENTITY.md                   #   Value Objects, enums, ExitCode, QuillError y diagramas
│   ├── ROADMAP.md                  #   Plan incremental Fases 0–4
│   ├── SECURITY.md                 #   Catálogo SEC-001–SEC-012 + SEC-FILE y threat model
│   ├── STACK_TECH.md               #   Justificación del stack y compatibilidad Windows/Linux
│   └── TASK.md                     #   Checklist granular sincronizado con ROADMAP.md
├── src/quill/                      # [Fases 1–3]
│   ├── __init__.py                 #   Metadatos y __version__ = "0.1.0"
│   ├── domain/                     #   [Fase 1] Núcleo puro sin dependencias externas
│   │   ├── __init__.py
│   │   ├── models.py               #     GlobalConfig, LocalConfig, AppConfig, FileChange,
│   │   │                           #     DiffContext, SecurityFinding, SanitizationResult,
│   │   │                           #     CommitProposal, PRDescription, ExitCode y enums
│   │   └── errors.py               #     QuillError, ConfigError, GitError, SecurityBlockError,
│   │                               #     ProtectedBranchError, LLMError
│   ├── core/                       #   [Fase 1] Reglas de negocio y puertos Protocol
│   │   ├── __init__.py
│   │   ├── config.py               #     Fusión en cascada, allowlist estricta y permisos
│   │   ├── sanitizer.py            #     Doble compuerta SEC-001–SEC-012 + SEC-FILE, anti-ANSI/bidi, truncado 8,000 chars
│   │   ├── validator.py            #     Regex Conventional Commits, ramas protegidas/válidas, retry/offline
│   │   └── planner.py              #     Orquestación de --check, --auto, interactivo, -b, --atomic, --amend, --undo, --pr
│   ├── adapters/                   #   [Fase 2] Implementaciones de infraestructura
│   │   ├── __init__.py
│   │   ├── git_client.py           #     git y gh vía subprocess (shell=False, --, stdin, GIT_TERMINAL_PROMPT=0)
│   │   ├── openrouter.py           #     Cliente httpx a https://openrouter.ai/api/v1/chat/completions
│   │   └── clipboard.py            #     pyperclip con degradación controlada en entornos headless
│   └── cli/                        #   [Fase 3] Capa de presentación y Composition Root
│       ├── __init__.py
│       ├── app.py                  #     App Typer + run() (entrypoints quill y git-quill)
│       └── ui.py                   #     Tablas/paneles Rich (escape obligatorio) y prompts Questionary
└── tests/                          # [Fases 1–4]
    ├── conftest.py                 #   Fixtures compartidas y repositorios Git temporales
    ├── unit/
    │   ├── test_config.py          #   Precedencia, allowlist, JSON inválido, .quill.local.json y env
    │   ├── test_sanitizer.py       #   SEC-001–SEC-012 + SEC-FILE, detección > 8,000 chars, anti-ANSI
    │   ├── test_validator.py       #   Regex Conventional Commits, ramas protegidas y máx. 2 reintentos
    │   ├── test_git_client.py      #   shell=False, --, stdin, bloqueo --amend/--undo pusheado, gh pr create
    │   └── test_openrouter.py      #   httpx.MockTransport: 200, retry, 401/429/5xx, timeout, tope 128 KiB
    └── integration/
        └── test_cli.py             #   CliRunner E2E: flags, subcomandos y ExitCode (0, 1, 2, 3, 4, 130)
```

---

## 3. Contratos y Prohibiciones por Módulo

| Módulo | Responsabilidad / Contrato | Prohibiciones estrictas |
|---|---|---|
| `domain/models.py` | Definir *Value Objects* `@dataclass(frozen=True, slots=True)`, `StrEnum` y `ExitCode(IntEnum)` con invariantes de construcción | I/O, red, logs, imports externos, exponer secretos en `repr()` |
| `domain/errors.py` | Definir `QuillError` y subclases (`ConfigError`, `GitError`, `SecurityBlockError`, `ProtectedBranchError`, `LLMError`) con `exit_code` | Capturar/silenciar excepciones, incluir API keys o diffs crudos en mensajes |
| `core/config.py` | Cargar y fusionar `defaults < ~/.config/quill/config.json < .quill.json < .quill.local.json < env OPENROUTER_API_KEY < flags CLI`; verificar tope `64 KiB`, symlinks y allowlist estricta | Aceptar `api_key`, endpoints, headers, proxies o comandos en `.quill.json` / `.quill.local.json`; escribir secretos en repo |
| `core/sanitizer.py` | Ejecutar compuerta `pre_llm` (sobre diff completo **sin truncar**), excluir lockfiles/binarios, limpiar ANSI/OSC/bidi, redactar con `***REDACTED*** (sha256:<12 hex>)`, truncar a `8,000` chars post-escaneo y ejecutar compuerta `pre_commit` | Truncar *antes* de escanear; mostrar secreto literal o parcial; permitir bypass con `--auto` o `--force-main` |
| `core/validator.py` | Validar ramas protegidas (`main`, `master`, `develop`), regex de nombres de rama (`^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,79}$`), regex Conventional Commits, reglas semánticas (inglés, imperativo, minúscula inicial, sin punto final) y lógica de `max 2` reintentos + Fallback Offline | Llamar directamente a OpenRouter o Git; aceptar headers `> 72` chars o con punto final |
| `core/planner.py` | Orquestar casos de uso contra puertos `Protocol`: precedencia `--check > --auto`, interactivo, `-b [nombre]`, `--atomic`, `--body`, `--amend`, `--undo`, `--force-main`, `--pr` y `--pr --open` | Importar `typer`, `rich`, `questionary`, `httpx` o `subprocess`; omitir `pre_llm` o `pre_commit` |
| `adapters/git_client.py` | Ejecutar `git` y `gh` vía `subprocess.run(argv, shell=False, encoding="utf-8", errors="replace")` con `shutil.which()`, `--` antes de rutas, `stdin` para `-F -` y `--body-file -`, timeouts, `GIT_TERMINAL_PROMPT=0`, env limpio sin `OPENROUTER_API_KEY` y hook opcional `on_command: Callable[[Sequence[str], bool], None] \| None = None` para emitir cada comando antes de ejecutarlo (`dry_run=False`) o simularlo en `--check` (`dry_run=True`) | `shell=True`, concatenación de strings para comandos, importar `Rich`, pasar cuerpos de PR por argumento CLI, heredar `OPENROUTER_API_KEY` al subproceso |
| `adapters/openrouter.py` | Llamar `POST https://openrouter.ai/api/v1/chat/completions` con `httpx`, `verify=True`, `follow_redirects=False`, timeout explícito y límite de respuesta `128 KiB`; mapear fallos a `LLMError` | Redirigir endpoint desde `.quill.json`, seguir redirects HTTP, loguear cabecera `Authorization` o `OPENROUTER_API_KEY` |
| `adapters/clipboard.py` | Copiar únicamente texto ya sanitizado mediante `pyperclip`, capturando fallos en entornos *headless* (Linux/SSH/WSL) | Invocar shells (`clip.exe`, `xclip` por `shell=True`), abortar el flujo `--pr` si falta servidor gráfico |
| `cli/ui.py` | Renderizar tablas/paneles `Rich` con `rich.markup.escape()` obligatorio en todo dato dinámico, `render_command(argv, *, dry_run=False, quiet=False)` usando `shlex.join` en formato `[dim]→ <cmd>[/dim]` o `[dim][dry-run] → <cmd>[/dim]` (sin imprimir `stdin` ni secretos), y manejar prompts `Questionary` + `Ctrl+C` (`ExitCode 130`) | Imprimir datos sin escape Rich, mostrar secretos redactados incorrectamente, imprimir payloads de `stdin`, ejecutar comandos Git |
| `cli/app.py` | Composition Root Typer; expone `run()` para `quill` y `git-quill`; define subcomandos `config`/`init` y flags (incluido `-q`/`--quiet`, `False` por defecto); conecta `ui.render_command` al hook `on_command` de `GitClient`; desactiva `pretty_exceptions_show_locals=False`; mapea `QuillError` a `ExitCode` | Duplicar lógica de validación/sanitización o usar `exit code 2` para bloqueos de seguridad |

---

## 4. Matriz Completa de Comandos, Flags y `ExitCode`

Todas las invocaciones funcionan de manera idéntica como **`quill ...`** o **`git quill ...`** (resuelto por el ejecutable `git-quill` en `PATH`).

### 4.1 Precedencia de modos y políticas

1. **`--check` > `--auto` (precedencia absoluta):** si ambos flags se suministran simultáneamente, `quill` emite un aviso informativo y se ejecuta **estrictamente en modo solo lectura** (sin stagear, sin crear ramas, sin commitear, sin pushear y sin llamar a OpenRouter).
2. **Compuertas Pre-flight innegociables:** ni `--auto` ni `--force-main` desactivan las compuertas `pre_llm` o `pre_commit`.
3. **Protección de ramas:** en ramas protegidas (`main`, `master`, `develop` por defecto, extensibles vía configuración), todo intento de commit directo (incluido `--auto`) aborta con **`ExitCode 4`**, salvo que se especifique `-b [nombre]` o `--force-main`.
4. **Historial remoto protegido:** `--amend` y `--undo` verifican previamente que `HEAD` no haya sido publicado en el remoto; si ya fue pusheado, abortan con `ExitCode 1`.

### 4.2 Comandos y flags

| Comando / Flag | Alcance | Efecto | Interacción / Restricción clave |
|---|---|---|---|
| *(sin flags)* | Flujo raíz | Modo interactivo | Inspecciona diff, corre Pre-flight, propone *Conventional Commit*, permite aceptar/editar/cancelar |
| `--check` | Flujo raíz | Auditoría Pre-flight solo lectura | **Prevalece sobre `--auto`**. Reporta rama, estado, hallazgos `SEC-*` y comandos simulados `[dry-run] → ...` (`0` limpio, `3` bloqueado) |
| `-b [nombre]` | Flujo raíz | Crea/cambia a nueva rama | Desbloquea flujos desde ramas protegidas. Si se omite `[nombre]`, sugiere uno válido. Validado con regex + `git check-ref-format --branch` |
| `--auto` | Flujo raíz | Modo no interactivo | Omite `Questionary`; si se combina con `-b --auto`, ejecuta `git fetch` previo + `git push -u origin <rama>` |
| `--pr` | Flujo raíz | Genera `PRDescription` Markdown | Compara `<base>...HEAD` (merge-base), detecta `pull_request_template.md`, extrae `Closes #N`, ofrece revisión interactiva y copia al portapapeles |
| `--open` | Con `--pr` | Crea PR en GitHub | Verifica/pushea rama si es local e invoca `gh pr create --body-file -` vía `stdin` (`shell=False`). Usado sin `--pr` retorna `ExitCode 2` |
| `--base <rama>` | Con `--pr` | Define rama base de comparación | Sobrescribe `base_branch` de `.quill.json` y autodescubrimiento |
| `--template <nombre>` | Con `--pr` | Selecciona plantilla de PR | Elige una plantilla de `.github/PULL_REQUEST_TEMPLATE/` (validada sin symlinks ni path traversal) |
| `--draft` / `--label` / `--reviewer` | Con `--pr --open` | Metadatos de PR en GitHub | Pasa flags seguros sin `shell=True`; valores que inicien con `-` se rechazan con `ExitCode 2` |
| `--atomic` | Flujo raíz | Planifica commits atómicos | Agrupa cambios en unidades lógicas coherentes antes de ejecutar cada par de compuertas |
| `--body` | Flujo raíz | Añade cuerpo técnico al commit | Complementa el encabezado *Conventional Commit* con contexto multi-línea |
| `--amend` | Flujo raíz | Enmienda el último commit | Solo permitido si `HEAD` **no** ha sido pusheado; re-ejecuta Pre-flight |
| `--undo` | Flujo raíz | Revierte el último commit (`--soft`) | Conserva cambios en staging; solo permitido si `HEAD` **no** ha sido pusheado |
| `--force-main` | Flujo raíz | Autoriza commit directo en rama protegida | Omite **únicamente** `ExitCode 4`; **no** omite `ExitCode 3` (secretos) |
| `-q`, `--quiet` | Flujo raíz | Oculta traza de comandos Git/`gh` | `False` por defecto (modo aprendizaje activo en todos los modos, incluido `--auto`); suprime `[dim]→ ...[/dim]` y `[dim][dry-run] → ...[/dim]` |
| `config` | Subcomando | Gestiona `~/.config/quill/config.json` | Asistente de modelo y verificación segura de `OPENROUTER_API_KEY` (permisos `0600` / ACL) |
| `init` | Subcomando | Crea `.quill.json` en el repositorio | Política versionable **sin** API key ni claves prohibidas |
| `--help` / `--version` | Global | Ayuda / versión (`0.1.0`) | Retornan `ExitCode 0` |

### 4.3 Códigos de salida (`ExitCode`)

| Código | Nombre | Significado |
|---:|---|---|
| `0` | `OK` | Ejecución exitosa o `--check` sin hallazgos bloqueantes |
| `1` | `RUNTIME_ERROR` | Error operativo, Git/`gh`, configuración inválida, `--amend`/`--undo` sobre commit ya pusheado |
| `2` | `USAGE_ERROR` | Error de sintaxis o combinación inválida de flags CLI (reservado exclusivamente a uso CLI) |
| `3` | `SECURITY_BLOCK` | Bloqueo de seguridad Pre-flight (`SEC-001`–`SEC-012` o `SEC-FILE`) en `pre_llm` o `pre_commit` |
| `4` | `PROTECTED_BRANCH` | Intento de commit directo en rama protegida sin `-b` ni `--force-main` |
| `130` | `CANCELLED` | Cancelación voluntaria del usuario (`Ctrl+C` / `KeyboardInterrupt` o rechazo en confirmación) |

---

## 5. Flujos Principales del Sistema

### 5.1 Flujo 1: Interactivo vs `--check` vs `--auto`

**Resumen estructurado:**
1. `cli/app.py` carga `AppConfig` (`core/config.py`) y normaliza flags.
2. Si `--check` está activo (incluso junto con `--auto`), se muestra aviso de precedencia y se ejecuta **solo lectura**: inspección de estado/diff + compuerta `pre_llm` → salida `0` (limpio) o `3` (bloqueado), sin llamar a OpenRouter ni mutar Git.
3. Si el flujo solicita `--amend` o `--undo`, `git_client` verifica que `HEAD` no esté publicado en el remoto antes de continuar.
4. Si la rama actual está protegida y el flujo creará commit sin `-b` ni `--force-main`, se aborta con **`ExitCode 4`** (`ProtectedBranchError`).
5. Si existe `-b [nombre]`, se valida la referencia y se crea/cambia de rama antes de commitear.
6. Se genera `CommitProposal` (pasando por `pre_llm` + LLM/retry/fallback), y se ejecuta **Pre-commit (`pre_commit`)** antes de `git commit -F -` (`stdin`).
7. En modo interactivo, el usuario confirma, edita o cancela (`130`); en modo `--auto`, se confirma la propuesta válida automáticamente y, si se invocó `-b --auto`, se ejecuta pre-push `git fetch` + `git push -u origin <rama>`.

```mermaid
flowchart TD
    START["Inicio: quill / git quill"] --> CFG["Cargar AppConfig (cascada + allowlist)"]
    CFG --> CHK_FLAG{"--check presente?"}

    CHK_FLAG -- "Si (gana sobre --auto)" --> READONLY["Aviso si venia --auto; inspeccionar diff completo"]
    READONLY --> SCAN_CHK["Escaneo Pre-flight SEC-FILE + SEC-001..012"]
    SCAN_CHK -- "Hallazgo bloqueante" --> E3_CHK["Mostrar tabla REDACTED -> ExitCode 3"]
    SCAN_CHK -- "Limpio" --> E0_CHK["Resumen de estado/rama -> ExitCode 0"]

    CHK_FLAG -- "No" --> HIST_FLAG{"--amend o --undo?"}
    HIST_FLAG -- "Si" --> CHECK_PUSHED{"HEAD ya pusheado?"}
    CHECK_PUSHED -- "Si" --> E1_HIST["GitError -> ExitCode 1"]
    CHECK_PUSHED -- "No" --> UNDO_CHK{"Es --undo?"}
    UNDO_CHK -- "Si" --> DO_UNDO["git reset --soft HEAD~1 -> ExitCode 0"]
    UNDO_CHK -- "No" --> PROT_CHK

    HIST_FLAG -- "No" --> PROT_CHK{"Rama protegida?"}
    PROT_CHK -- "Si y sin -b ni --force-main" --> E4["ProtectedBranchError -> ExitCode 4"]
    PROT_CHK -- "No, o con -b / --force-main" --> BR_OPT{"Flag -b presente?"}
    BR_OPT -- "Si" --> NEW_BR["Validar ref y crear rama"]
    BR_OPT -- "No" --> GEN["Pre-LLM + Generar CommitProposal (LLM / retry / fallback)"]
    NEW_BR --> GEN

    GEN -- "Secreto detectado" --> E3["SecurityBlockError -> ExitCode 3"]
    GEN -- "Propuesta valida" --> MODE{"Modo --auto?"}

    MODE -- "No (Interactivo)" --> UI_REV["Rich panel + Questionary (aprobar / editar / cancelar)"]
    UI_REV -- "Cancelar / Ctrl+C" --> E130["ExitCode 130"]
    UI_REV -- "Editar" --> REVAL["Revalidar Conventional Commit"]
    REVAL --> PRE_COM["Compuerta 2: Pre-commit"]
    UI_REV -- "Aprobar" --> PRE_COM

    MODE -- "Si (--auto)" --> PRE_COM
    PRE_COM -- "Secreto detectado" --> E3
    PRE_COM -- "Limpio" --> COMMIT["git commit -F - (stdin, shell=False)"]
    COMMIT --> PUSH_CHK{"Combinacion -b --auto?"}
    PUSH_CHK -- "Si" --> PUSH["git fetch + git push -u origin <rama>"]
    PUSH_CHK -- "No" --> E0["ExitCode 0"]
    PUSH --> E0
```

---

### 5.2 Flujo 2: Seguridad Pre-flight (Doble Compuerta)

**Garantía clave:** la **Compuerta 1 (`pre_llm`)** inspecciona el **diff completo sin truncar** *antes* de recortarlo a `8,000` caracteres (evitando que un secreto ubicado en el carácter `8,500` pase al commit o se filtre). La **Compuerta 2 (`pre_commit`)** vuelve a validar rutas, diff staged y mensaje final justo antes de `git commit`, cubriendo ediciones manuales y *Fallback Offline*. El catálogo exacto de patrones `SEC-001`–`SEC-012` y `SEC-FILE` se define en [SECURITY.md](./SECURITY.md).

```mermaid
flowchart TD
    RAW["DiffContext.raw_diff (COMPLETO, sin truncar) + rutas"] --> G1_FILE["Compuerta 1 (pre_llm): evaluar SEC-FILE sobre rutas normalizadas"]
    G1_FILE --> G1_SEC["Evaluar SEC-001..SEC-012 sobre TODO raw_diff (incluye > 8,000 chars)"]
    G1_SEC --> G1_RES{"Bloqueo? (CRITICAL/HIGH o MEDIUM en --strict)"}
    G1_RES -- "Si" --> BLOCK1["Redactar ***REDACTED*** (sha256:12 hex) -> ExitCode 3 (LLM NO invocado)"]
    G1_RES -- "No" --> SAN["Excluir lockfiles/binarios + limpiar ANSI/OSC/bidi"]
    SAN --> TRUNC["Truncar a max_diff_chars (default 8,000 chars)"]
    TRUNC --> LLM_STEP["Enviar diff seguro a OpenRouter o Fallback Offline"]
    LLM_STEP --> MSG_READY["CommitProposal o PRDescription lista"]
    MSG_READY --> G2["Compuerta 2 (pre_commit): re-escanear archivos staged + diff + mensaje"]
    G2 --> G2_RES{"Bloqueo?"}
    G2_RES -- "Si" --> BLOCK2["Redactar ***REDACTED*** (sha256:12 hex) -> ExitCode 3 (git commit abortado)"]
    G2_RES -- "No" --> OK_COMMIT["Autorizar git commit -F - / copia portapapeles / gh pr create"]
```

---

### 5.3 Flujo 3: Generación IA con Validación Regex, Máx. 2 Reintentos y Fallback Offline

**Regla canónica validada en `core/validator.py`:**
`^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9-]+\))?!?: .{1,72}$`
Además: idioma inglés, verbo en imperativo, minúscula inicial en `<subject>` y sin punto final.

```mermaid
sequenceDiagram
    participant P as "core/planner.py"
    participant S as "core/sanitizer.py"
    participant V as "core/validator.py"
    participant O as "adapters/openrouter.py"
    participant UI as "cli/ui.py"

    P->>S: scan_pre_llm(diff_context)
    S-->>P: SanitizationResult (limpio, <= 8000 chars)

    alt Sin OPENROUTER_API_KEY
        P->>V: build_offline_proposal(diff_context)
        V-->>P: CommitProposal (OFFLINE_FALLBACK, attempt=0)
    else Con OPENROUTER_API_KEY
        loop attempt = 1..3 (1 inicial + max 2 reintentos)
            P->>O: generate_commit_message(sanitized_diff, feedback)
            alt Error red / timeout / HTTP 4xx-5xx (LLMError)
                O-->>P: LLMError (sin exponer API key)
                P->>V: build_offline_proposal(diff_context)
                V-->>P: CommitProposal (OFFLINE_FALLBACK)
            else Respuesta recibida (<= 128 KiB)
                O-->>P: raw_header (+ body si --body)
                P->>S: strip_ansi_and_bidi(raw_header)
                P->>V: validate_commit_message(clean_header)
                alt Valida regex + reglas semanticas
                    V-->>P: CommitProposal (LLM o LLM_RETRY)
                else Invalida y attempt < 3
                    V-->>P: validation_feedback para prompt correctivo
                else Invalida y attempt == 3
                    V-->>P: build_offline_proposal(diff_context) -> OFFLINE_FALLBACK
                end
            end
        end
    end
    P-->>UI: CommitProposal garantizadamente valida
```

---

### 5.4 Flujo 4: `--pr` / `--pr --open` (`gh pr create --body-file -`) y Pre-push `git fetch`

**Resumen estructurado:**
1. En `--pr`, `core/planner.py` resuelve `base_branch` (`--base` > `.quill.json` > autodescubrimiento de `origin/HEAD`).
2. `git_client` ejecuta `git fetch` (si `auto_fetch_before_push=True`) para comprobar estado remoto/divergencia antes de empujar cambios o comparar contra la rama base actualizada.
3. El diff `<base>...HEAD` y commits recientes pasan por la **Compuerta 1 (`pre_llm`)** antes de truncarse a `8,000` chars y enviarse a OpenRouter (o Fallback Offline determinista).
4. La `PRDescription` resultante se sanitiza contra ANSI/OSC/bidi y se copia con `adapters/clipboard.py` (`pyperclip`, con fallback silencioso a consola en entornos *headless*).
5. Solo si se indicó `--open`, `git_client` verifica `shutil.which("gh")`, arma `["gh", "pr", "create", "--base", base_branch, "--title", title, "--body-file", "-"]` con **`shell=False`** y entrega el cuerpo Markdown por **`stdin`** (eliminando el secreto `OPENROUTER_API_KEY` del entorno hijo).

```mermaid
sequenceDiagram
    participant CLI as "cli/app.py"
    participant P as "core/planner.py"
    participant G as "adapters/git_client.py"
    participant S as "core/sanitizer.py"
    participant O as "adapters/openrouter.py"
    participant C as "adapters/clipboard.py"
    participant GH as "gh CLI (subprocess shell=False)"

    CLI->>P: run_pr_flow(base_branch, open_pr)
    P->>G: fetch_origin(timeout, GIT_TERMINAL_PROMPT=0)
    G-->>P: estado actualizado (sin divergencia bloqueante)
    P->>G: get_pr_diff_and_commits(base_branch, head_branch)
    G-->>P: DiffContext (raw_diff completo)

    P->>S: scan_pre_llm(diff_context)
    alt Hallazgo bloqueante
        S-->>P: SecurityBlockError (ExitCode 3)
        P-->>CLI: Abortar sin llamar LLM ni gh
    else Limpio (sanitized_diff <= 8000 chars)
        S-->>P: SanitizationResult OK
        P->>O: generate_pr_description(sanitized_diff, commits)
        O-->>P: PRDescription (o OFFLINE_FALLBACK si falla)
        P->>S: sanitize_output_text(pr_markdown)
        P->>C: copy_text(sanitized_markdown)
        C-->>P: copied = True/False (graceful en headless)
        alt Flag --open presente
            P->>G: create_pr(base, title, sanitized_markdown)
            G->>GH: gh pr create --base <base> --title <title> --body-file - (stdin)
            GH-->>G: URL de Pull Request (exit 0) o error controlado (ExitCode 1)
            G-->>P: pr_url
        end
        P-->>CLI: ExitCode 0 + salida Markdown/URL
    end
```

---

## 6. Consideraciones Multiplataforma (Windows / Linux)

| Dimensión | Implementación en `quill` | Riesgo mitigado |
|---|---|---|
| **Rutas y config global** | `pathlib.Path.home() / ".config" / "quill" / "config.json"` y normalización POSIX (`/`) al evaluar reglas `SEC-FILE` | Diferencias entre `\` y `/`, `%USERPROFILE%`, espacios en rutas |
| **Permisos de `config.json`** | `0600` en POSIX y advertencia/verificación ACL en Windows | Lectura local no autorizada de `~/.config/quill/config.json` |
| **Codificación UTF-8** | `encoding="utf-8", errors="replace"` explícito en todas las llamadas a `subprocess` y lectura/escritura de archivos | `UnicodeDecodeError` por `cp1252` en PowerShell / CMD |
| **Ejecución de binarios** | `shutil.which("git")` / `shutil.which("gh")` + `subprocess.run(argv, shell=False)` + `--` antes de rutas | Inyección de comandos, diferencias de quoting entre PowerShell, CMD y bash |
| **Entorno hijo seguro** | `GIT_TERMINAL_PROMPT=0` y copia de `os.environ` **sin** `OPENROUTER_API_KEY` al invocar `git` y `gh` | Cuelgues interactivos de credenciales y fuga accidental del secreto |
| **Cuerpo largo de PR** | `gh pr create --body-file -` pasando Markdown por `stdin` | Límite de longitud de línea de comandos (`CreateProcess` en Windows) y escape de comillas |
| **Dual entrypoint en `PATH`** | `[project.scripts]` genera `quill.exe`/`git-quill.exe` en Windows y scripts POSIX en Linux tras `uv tool install --editable .` | Paridad total entre `quill` y `git quill` sin wrappers `.bat`/`.sh` |
| **Portapapeles *headless*** | `pyperclip` envuelto en `try/except` dentro de `adapters/clipboard.py` | Fallos en Linux/SSH/WSL/CI sin `xclip`, `xsel` o `wl-copy` |
| **Terminal y ANSI** | `rich.Console` con `rich.markup.escape()` y detección automática no-TTY; `pretty_exceptions_show_locals=False` | Secuencias ANSI rotas en CI, inyección de markup Rich y volcado de secretos en tracebacks |
| **Cancelación de proceso** | Captura de `KeyboardInterrupt` → `ExitCode.CANCELLED (130)` | Comportamiento uniforme entre Windows Terminal y POSIX |
