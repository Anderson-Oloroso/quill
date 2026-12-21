# Modelo de Dominio y Entidades — `quill`

> **Fase:** 0 (Especificación Arquitectónica) · **Estado:** Aprobado  
> **Módulos objetivo:** `src/quill/domain/models.py` y `src/quill/domain/errors.py`  
> **Dependencias permitidas:** únicamente librería estándar de Python 3.11+ (`dataclasses`, `enum`, `re`, `typing`) — **cero imports externos** ni I/O.  
> **Referencias:** [pyproject.toml](../pyproject.toml) · [ARCHITECTURE.md](./ARCHITECTURE.md) · [DECISIONS.md](./DECISIONS.md) · [SECURITY.md](./SECURITY.md)

---

## 1. Principios de Diseño del Dominio

1. **Inmutabilidad estricta:** todos los *Value Objects* se definen con `@dataclass(frozen=True, slots=True)` para impedir mutaciones accidentales entre capas, reducir consumo de memoria y garantizar seguridad con `mypy --strict`.
2. **Enums semánticos tipados:**
   - Todos los enums de dominio heredan de `StrEnum` (Python 3.11+) para serialización limpia y compatibilidad directa con comparaciones de texto.
   - `ExitCode` hereda de `IntEnum` porque el sistema operativo (POSIX/Windows) y `typer.Exit(code=...)` requieren un entero de proceso.
3. **Secrecy by Design (`repr=False`):** los campos que pueden transportar credenciales o diffs sin sanear (`GlobalConfig.openrouter_api_key`, `AppConfig.openrouter_api_key`, `DiffContext.raw_diff`, `SanitizationResult.sanitized_diff`) declaran `repr=False` para impedir fugas accidentales en tracebacks o logs.
4. **Invariantes verificables en construcción:** `__post_init__` valida restricciones intrínsecas (rangos numéricos, formatos de ruta/regla, coherencia `HEAD` detached, ausencia de secretos en campos de reporte).
5. **Colecciones inmutables:** se usan `tuple[...]` y `frozenset[...]` en lugar de `list[...]` o `set[...]` para evitar mutación externa post-construcción.

---

## 2. Enumeraciones (`src/quill/domain/models.py`)

### 2.1 `ExitCode(IntEnum)`

| Miembro | Valor | Significado | Disparador típico |
|---|---:|---|---|
| `OK` | `0` | Ejecución exitosa | Commit/PR completado, `--check` limpio o `--version` |
| `RUNTIME_ERROR` | `1` | Error de ejecución o Git | Repo inexistente, fallo de red no degradable, `ConfigError` o `GitError` |
| `USAGE_ERROR` | `2` | Error de uso o flags CLI | `--open` sin `--pr`, argumentos inválidos o incompatibles |
| `SECURITY_BLOCK` | `3` | Bloqueo de seguridad Pre-flight | Hallazgo `CRITICAL`/`HIGH` (o `MEDIUM` en `--strict`) en `pre_llm` o `pre_commit` |
| `PROTECTED_BRANCH` | `4` | Rama protegida sin autorización | Commit directo sobre `main`, `master`, `develop` (o configuradas) sin `-b` ni `--force-main` |
| `CANCELLED` | `130` | Cancelación por el usuario | `Ctrl+C` (`KeyboardInterrupt`, estándar POSIX `128 + SIGINT`) o rechazo en confirmación interactiva |

### 2.2 `FileStatus(StrEnum)`

Alineado con la salida máquina `git status --porcelain=v1 -z`:

| Miembro | Valor | Descripción |
|---|---|---|
| `ADDED` | `"A"` | Archivo añadido al índice |
| `MODIFIED` | `"M"` | Archivo modificado |
| `DELETED` | `"D"` | Archivo eliminado |
| `RENAMED` | `"R"` | Archivo renombrado (`original_path` obligatorio) |
| `COPIED` | `"C"` | Archivo copiado (`original_path` obligatorio) |
| `UNTRACKED` | `"?"` | Archivo sin seguimiento |
| `TYPE_CHANGED` | `"T"` | Cambio de tipo (p. ej. archivo regular ↔ symlink) |
| `UNMERGED` | `"U"` | Archivo en conflicto de merge |

### 2.3 `ChangeArea(StrEnum)`

| Miembro | Valor | Descripción |
|---|---|---|
| `STAGED` | `"staged"` | Cambio preparado en el *index* de Git |
| `UNSTAGED` | `"unstaged"` | Cambio en el *working tree* no preparado |
| `UNTRACKED` | `"untracked"` | Archivo nuevo aún no añadido al *index* |

### 2.4 `Severity(StrEnum)`

| Miembro | Valor | Comportamiento por defecto | Comportamiento con `--strict` |
|---|---|---|---|
| `CRITICAL` | `"CRITICAL"` | Bloquea (`ExitCode.SECURITY_BLOCK = 3`) | Bloquea (`3`) |
| `HIGH` | `"HIGH"` | Bloquea (`ExitCode.SECURITY_BLOCK = 3`) | Bloquea (`3`) |
| `MEDIUM` | `"MEDIUM"` | Advertencia y enmascaramiento antes del LLM | Bloquea (`3`) |

### 2.5 `ContextCategory(StrEnum)`

Clasificación de contexto de archivo utilizada por el sanitizador para reportes auditables y calibración de falsos positivos (nunca para omitir secretos reales de severidad `CRITICAL`):

| Miembro | Valor | Ejemplos |
|---|---|---|
| `SOURCE_CODE` | `"source_code"` | `.py`, `.ts`, `.js`, `.go`, `.java` |
| `TEST` | `"test"` | `tests/**`, `*.spec.*`, `*_test.py` |
| `DOCUMENTATION` | `"documentation"` | `*.md`, `docs/**`, `README*` |
| `CONFIG` | `"config"` | `*.json`, `*.toml`, `*.yaml`, `Dockerfile` |
| `ENV_FILE` | `"env_file"` | `.env`, `.env.local`, `.env.production` |
| `EXAMPLE_TEMPLATE` | `"example_template"` | `.env.example`, `*.sample`, `*.template` |
| `LOCKFILE` | `"lockfile"` | `uv.lock`, `package-lock.json`, `poetry.lock` |
| `UNKNOWN` | `"unknown"` | Cualquier otra ruta sin clasificación específica |

### 2.6 `CommitType(StrEnum)`

Subconjunto exacto permitido por la expresión regular canónica de Conventional Commits:

`^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9-]+\))?!?: .{1,72}$`

| Miembro | Valor | Propósito |
|---|---|---|
| `FEAT` | `"feat"` | Nueva funcionalidad |
| `FIX` | `"fix"` | Corrección de bug |
| `DOCS` | `"docs"` | Documentación |
| `STYLE` | `"style"` | Formato sin cambio de lógica |
| `REFACTOR` | `"refactor"` | Refactorización sin cambios funcionales |
| `PERF` | `"perf"` | Mejora de rendimiento |
| `TEST` | `"test"` | Pruebas unitarias o de integración |
| `BUILD` | `"build"` | Sistema de build o empaquetado |
| `CI` | `"ci"` | Integración continua |
| `CHORE` | `"chore"` | Tareas de mantenimiento |
| `REVERT` | `"revert"` | Reversión de un commit previo |

### 2.7 `ProposalSource(StrEnum)`

| Miembro | Valor | Descripción |
|---|---|---|
| `LLM` | `"llm"` | Respuesta válida de OpenRouter en el primer intento (`attempt = 1`) |
| `LLM_RETRY` | `"llm_retry"` | Respuesta válida tras 1 o 2 reintentos correctivos (`attempt = 2` o `3`) |
| `OFFLINE_FALLBACK` | `"offline_fallback"` | Propuesta determinista local generada sin API key, sin red o tras agotar reintentos (`attempt = 0..3`) |
| `USER_EDITED` | `"user_edited"` | Propuesta editada manualmente por el usuario en modo interactivo y revalidada |

---

## 3. Value Objects (`src/quill/domain/models.py`)

### 3.1 Configuración: `GlobalConfig`, `LocalConfig`, `AppConfig`

La precedencia de carga y fusión la resuelve `core/config.py` en orden ascendente:

`Valores por defecto < ~/.config/quill/config.json < .quill.json < .quill.local.json < env OPENROUTER_API_KEY < flags CLI`

#### `GlobalConfig`

Representa `~/.config/quill/config.json` (propiedad del usuario, fuera de cualquier repositorio).

| Campo | Tipo | Default | `repr` | Invariantes |
|---|---|---|---|---|
| `openrouter_api_key` | `str \| None` | `None` | `False` | No se persiste nunca en `.quill.json`; si es cadena vacía se normaliza a `None` |
| `default_model` | `str` | `"google/gemini-2.0-flash-001"` | `True` | No vacío tras `.strip()`; slug compatible con OpenRouter |
| `fallback_model` | `str \| None` | `None` | `True` | Si no es `None`, no vacío |
| `request_timeout_s` | `float` | `20.0` | `True` | `1.0 <= request_timeout_s <= 120.0` |
| `protected_branches` | `tuple[str, ...]` | `("main", "master", "develop")` | `True` | Ningún nombre vacío ni con whitespace |
| `max_diff_chars` | `int` | `8000` | `True` | Default canónico `8000`; rango configurable `1000 <= max_diff_chars <= 32000` |
| `auto_fetch_before_push` | `bool` | `True` | `True` | — |
| `strict_medium_findings` | `bool` | `False` | `True` | — |

#### `LocalConfig`

Representa tanto `.quill.json` (versionado en Git, **estrictamente sin API key**, máx. `64 KiB`, no symlink) como `.quill.local.json` (override local incluido en `.gitignore`).

| Campo | Tipo | Default | Invariantes |
|---|---|---|---|
| `protected_branches` | `tuple[str, ...] \| None` | `None` | Si se define, no contiene cadenas vacías |
| `allowed_scopes` | `tuple[str, ...]` | `()` | Cada elemento cumple `^[a-z0-9-]+$` |
| `default_model` | `str \| None` | `None` | Si se define, no vacío |
| `fallback_model` | `str \| None` | `None` | Si se define, no vacío |
| `max_diff_chars` | `int \| None` | `None` | Si se define, `1000 <= value <= 32000` (default canónico `8000`) |
| `request_timeout_s` | `float \| None` | `None` | Si se define, `1.0 <= value <= 120.0` |
| `auto_fetch_before_push` | `bool \| None` | `None` | — |
| `strict_medium_findings` | `bool \| None` | `None` | — |
| `ignore_paths` | `tuple[str, ...]` | `()` | Rutas relativas POSIX; nunca eximen archivos staged de reglas `SEC-*` de severidad `CRITICAL`/`HIGH` |
| `base_branch` | `str \| None` | `None` | Rama base sugerida para `--pr` |

> **Regla de seguridad de configuración:** `LocalConfig` **no define ningún campo para API keys, tokens, endpoints, headers, proxies ni comandos**. `core/config.py` aplica una *allowlist* estricta sobre las claves JSON crudas de `.quill.json` / `.quill.local.json` y rechaza con `ConfigError` cualquier clave fuera de lista (incluyendo `openrouter_api_key`, `api_key`, `token`, `secret`).

#### `AppConfig`

Configuración efectiva e inmutable inyectada desde `cli/app.py` hacia `core/` y `adapters/`.

| Campo / Propiedad | Tipo | Default | `repr` | Invariantes / Semántica |
|---|---|---|---|---|
| `openrouter_api_key` | `str \| None` | `None` | `False` | Solo proviene de `GlobalConfig` o env `OPENROUTER_API_KEY` |
| `model` | `str` | `"google/gemini-2.0-flash-001"` | `True` | No vacío |
| `fallback_model` | `str \| None` | `None` | `True` | Opcional |
| `request_timeout_s` | `float` | `20.0` | `True` | `1.0 <= value <= 120.0` |
| `protected_branches` | `frozenset[str]` | `frozenset({"main", "master", "develop"})` | `True` | Conjunto efectivo de ramas protegidas |
| `allowed_scopes` | `tuple[str, ...]` | `()` | `True` | Cada scope cumple `^[a-z0-9-]+$` |
| `max_diff_chars` | `int` | `8000` | `True` | Default canónico `8000`; rango `1000 <= max_diff_chars <= 32000` |
| `max_llm_retries` | `int` | `2` | `True` | `0 <= max_llm_retries <= 2` |
| `auto_fetch_before_push` | `bool` | `True` | `True` | Activa `git fetch` previo al push |
| `strict_medium_findings` | `bool` | `False` | `True` | Activable también con flag `--strict` |
| `ignore_paths` | `tuple[str, ...]` | `()` | `True` | Exclusiones de contexto no críticas |
| `base_branch` | `str \| None` | `None` | `True` | Override de rama base para `--pr` |
| `config_sources` | `tuple[str, ...]` | `()` | `True` | Rutas/orígenes efectivamente cargados (auditable sin secretos) |
| `has_api_key` *(property)* | `bool` | — | — | `bool(self.openrouter_api_key)` sin exponer el secreto |
| `is_protected_branch(branch)` *(method)* | `bool` | — | — | Normaliza `refs/heads/` y compara contra `protected_branches` |
| `masked_api_key` *(property)* | `str` | — | — | Devuelve `"<not set>"` o `"***REDACTED*** (sha256:<primeros 12 hex>)"` (nunca prefijos/sufijos parciales) |

---

### 3.2 Estado Git y Diff: `FileChange`, `DiffContext`

#### `FileChange`

| Campo | Tipo | Default | Invariantes |
|---|---|---|---|
| `path` | `str` | *(obligatorio)* | Ruta relativa POSIX (`/`), no vacía |
| `status` | `FileStatus` | *(obligatorio)* | Miembro válido de `FileStatus` |
| `area` | `ChangeArea` | *(obligatorio)* | Miembro válido de `ChangeArea` |
| `original_path` | `str \| None` | `None` | Obligatorio si `status` es `RENAMED` o `COPIED`; `None` en otro caso |
| `is_binary` | `bool` | `False` | Si `True`, no se inspecciona diff textual (sí aplica `SEC-FILE`) |
| `additions` | `int` | `0` | `additions >= 0` |
| `deletions` | `int` | `0` | `deletions >= 0` |

#### `DiffContext`

| Campo | Tipo | Default | `repr` | Invariantes |
|---|---|---|---|---|
| `repo_root` | `str` | *(obligatorio)* | `True` | Ruta absoluta resuelta al root de Git |
| `branch` | `str \| None` | *(obligatorio)* | `True` | `None` únicamente si `is_detached_head` es `True` |
| `upstream_branch` | `str \| None` | `None` | `True` | p. ej. `"origin/feat/login"` o `None` |
| `is_detached_head` | `bool` | `False` | `True` | Coherente con `branch is None` |
| `files` | `tuple[FileChange, ...]` | `()` | `True` | Cambios detectados en el alcance analizado |
| `raw_diff` | `str` | `""` | `False` | Diff completo **sin truncar**; fuente obligatoria del escáner Pre-LLM y Pre-commit |
| `truncated_diff` | `str` | `""` | `False` | Solo poblado **después** de superar el escaneo Pre-LLM; `len <= max_diff_chars` (default `8000`) |
| `was_truncated` | `bool` | `False` | `True` | `True` cuando `len(raw_diff) > max_diff_chars` |
| `total_diff_chars` | `int` | `0` | `True` | `total_diff_chars >= 0` (`len(raw_diff)`) |
| `base_branch` | `str \| None` | `None` | `True` | Utilizado en flujo `--pr` |
| `recent_commits` | `tuple[str, ...]` | `()` | `True` | Asuntos recientes para contexto de PR/estilo |

---

### 3.3 Seguridad Pre-flight: `SecurityFinding`, `SanitizationResult`

> **Contrato compatible con `docs/SECURITY.md`:** `ENTITY.md` define únicamente la estructura de datos y sus invariantes; el catálogo autoritativo de patrones, heurísticas de entropía y falsos positivos de las reglas **`SEC-001`–`SEC-012` + `SEC-FILE`** reside exclusivamente en [SECURITY.md](./SECURITY.md) para evitar duplicación y desincronización.

#### `SecurityFinding`

| Campo | Tipo | Default | Invariantes |
|---|---|---|---|
| `rule_id` | `str` | *(obligatorio)* | Cumple `^(SEC-(00[1-9]|01[0-2])|SEC-FILE)$` |
| `severity` | `Severity` | *(obligatorio)* | `CRITICAL`, `HIGH` o `MEDIUM` |
| `category` | `ContextCategory` | *(obligatorio)* | Contexto del archivo afectado |
| `file_path` | `str` | *(obligatorio)* | Ruta relativa POSIX al repositorio |
| `line_number` | `int \| None` | `None` | `line_number >= 1` si aplica; `None` para `SEC-FILE` (detección por nombre/ruta) |
| `title` | `str` | *(obligatorio)* | Descripción breve de la regla sin valores secretos |
| `redacted_excerpt` | `str` | *(obligatorio)* | Extracto redactado según [SECURITY.md](./SECURITY.md): `***REDACTED*** (sha256:<primeros 12 hex>)`; **prohibido** incluir el secreto literal o parcial |
| `remediation` | `str` | *(obligatorio)* | Acción sugerida para resolver el bloqueo o advertencia |
| `gate` | `Literal["pre_llm", "pre_commit"]` | `"pre_llm"` | Compuerta exacta donde se originó el hallazgo |

#### `SanitizationResult`

| Campo / Propiedad | Tipo | Default | `repr` | Invariantes / Semántica |
|---|---|---|---|---|
| `findings` | `tuple[SecurityFinding, ...]` | `()` | `True` | Ordenados por severidad (`CRITICAL` → `HIGH` → `MEDIUM`), `file_path` y `line_number` |
| `gate` | `Literal["pre_llm", "pre_commit"]` | *(obligatorio)* | `True` | Identifica compuerta Pre-LLM o Pre-commit |
| `scanned_files` | `int` | `0` | `True` | `>= 0` |
| `scanned_chars` | `int` | `0` | `True` | `>= 0`; en `pre_llm` igual a `len(raw_diff)` **antes** del truncado a `8,000` chars |
| `sanitized_diff` | `str` | `""` | `False` | Solo válido cuando `not is_blocked`; truncado a `<= max_diff_chars` (default `8000`) en `pre_llm` |
| `was_truncated` | `bool` | `False` | `True` | Indica si se recortó para el prompt LLM |
| `strict_medium` | `bool` | `False` | `True` | Indica si `MEDIUM` también bloquea |
| `critical_count` *(property)* | `int` | — | — | Número de hallazgos `CRITICAL` |
| `high_count` *(property)* | `int` | — | — | Número de hallazgos `HIGH` |
| `medium_count` *(property)* | `int` | — | — | Número de hallazgos `MEDIUM` |
| `is_blocked` *(property)* | `bool` | — | — | `True` si `critical_count > 0 or high_count > 0 or (strict_medium and medium_count > 0)` |
| `has_warnings` *(property)* | `bool` | — | — | `True` si `medium_count > 0 and not is_blocked` |

---

### 3.4 Propuestas de Commit y PR: `CommitProposal`, `PRDescription`

#### `CommitProposal`

| Campo / Propiedad / Método | Tipo | Default | Invariantes / Semántica |
|---|---|---|---|
| `commit_type` | `CommitType` | *(obligatorio)* | Tipo Conventional Commit válido |
| `scope` | `str \| None` | `None` | Si no es `None`, cumple `^[a-z0-9-]+$` |
| `breaking` | `bool` | `False` | Añade `!` antes de `: ` cuando es `True` |
| `subject` | `str` | *(obligatorio)* | En inglés, imperativo, minúscula inicial, sin punto final (`.`), sin saltos de línea, `1 <= len(subject) <= 72` |
| `body` | `str \| None` | `None` | Cuerpo opcional (sin líneas de encabezado duplicadas) |
| `footer` | `str \| None` | `None` | Pie opcional (p. ej. `BREAKING CHANGE: ...`) |
| `source` | `ProposalSource` | *(obligatorio)* | Trazabilidad del origen |
| `attempt` | `int` | `1` | `0 <= attempt <= 3` (`0`: fallback directo sin llamada LLM; `1`: intento inicial; `2`: retry 1; `3`: retry 2) |
| `header` *(property)* | `str` | — | Compone `<type>[([scope])][!]: <subject>` |
| `format_message()` *(method)* | `str` | — | Serializa header, body y footer separados por línea en blanco |

> **Validación de doble nivel:** `__post_init__` garantiza integridad estructural (`subject` no vacío, `<= 72`, `scope` en kebab-case, `attempt` en `0..3`), mientras que `core/validator.py` ejecuta la validación canónica completa contra la regex `^(feat|fix|docs|style|refactor|perf|test|build|ci|chore|revert)(\([a-z0-9-]+\))?!?: .{1,72}$`, minúscula inicial, ausencia de punto final y heurística de verbo imperativo en inglés.  
> **Nota sobre nombres de rama:** `core/validator.py` valida cualquier rama creada vía `-b` con la regex `^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,79}$` seguida de verificación `git check-ref-format --branch` en `adapters/git_client.py`.

#### `PRDescription`

| Campo / Método | Tipo | Default | Invariantes / Semántica |
|---|---|---|---|
| `title` | `str` | *(obligatorio)* | Sin saltos de línea, `1 <= len(title) <= 72` |
| `summary` | `str` | *(obligatorio)* | Resumen no vacío en Markdown |
| `changes` | `tuple[str, ...]` | `()` | Lista de cambios clave |
| `testing` | `tuple[str, ...]` | `()` | Pruebas/verificaciones ejecutadas o pendientes |
| `breaking_changes` | `tuple[str, ...]` | `()` | Impactos incompatibles (si existen) |
| `base_branch` | `str` | *(obligatorio)* | Rama destino no vacía |
| `head_branch` | `str` | *(obligatorio)* | Rama origen no vacía |
| `source` | `ProposalSource` | *(obligatorio)* | Trazabilidad (`LLM`, `LLM_RETRY`, `OFFLINE_FALLBACK`, `USER_EDITED`) |
| `rendered_body` | `str \| None` | `None` | Cuerpo Markdown final cuando el PR se adapta a una plantilla o se edita manualmente |
| `template_path` | `str \| None` | `None` | Ruta relativa POSIX de la plantilla de PR utilizada (si aplica) |
| `to_markdown()` *(method)* | `str` | — | Devuelve `rendered_body` si existe; en otro caso renderiza Markdown estándar para portapapeles y `stdin` de `gh pr create --body-file -` |

---

## 4. Jerarquía de Errores (`src/quill/domain/errors.py`)

Todos los errores de dominio heredan de `QuillError` y transportan su `ExitCode` canónico para que `cli/app.py` (Composition Root) traduzca excepciones a códigos de salida de forma determinista y sin `try/except` duplicados.

| Excepción | Hereda de | `exit_code` | Atributos extra | Cuándo se lanza |
|---|---|---|---|---|
| `QuillError` | `Exception` | `ExitCode.RUNTIME_ERROR (1)` | `message: str`, `exit_code: ExitCode`, `hint: str \| None` | Base abstracta de todos los errores controlados |
| `ConfigError` | `QuillError` | `ExitCode.RUNTIME_ERROR (1)` | `source_path: str \| None` | JSON corrupto, clave prohibida (`api_key`) en `.quill.json`, o invariante de config inválida |
| `GitError` | `QuillError` | `ExitCode.RUNTIME_ERROR (1)` | `command: tuple[str, ...]`, `returncode: int \| None`, `stderr_excerpt: str \| None` | Repo inexistente, comando `git` o `gh` con fallo, conflicto en push/fetch |
| `SecurityBlockError` | `QuillError` | `ExitCode.SECURITY_BLOCK (3)` | `result: SanitizationResult` | Compuerta `pre_llm` o `pre_commit` detecta hallazgo bloqueante |
| `ProtectedBranchError` | `QuillError` | `ExitCode.PROTECTED_BRANCH (4)` | `branch: str`, `protected_branches: frozenset[str]` | Intento de commit en rama protegida sin `-b` ni `--force-main` |
| `LLMError` | `QuillError` | `ExitCode.RUNTIME_ERROR (1)` | `status_code: int \| None`, `retryable: bool` | Timeout, HTTP 4xx/5xx, respuesta vacía o malformada de OpenRouter (capturado por `core/planner.py` para degradar a Fallback Offline) |

> Los errores de uso/flags incompatibles de CLI (por ejemplo `--open` sin `--pr`) se traducen en `cli/app.py` a `ExitCode.USAGE_ERROR (2)` vía `typer.Exit(code=int(ExitCode.USAGE_ERROR))`.

---

## 5. Diagrama de Clases del Dominio (`classDiagram`)

```mermaid
classDiagram
    class ExitCode {
        <<IntEnum>>
        OK = 0
        RUNTIME_ERROR = 1
        USAGE_ERROR = 2
        SECURITY_BLOCK = 3
        PROTECTED_BRANCH = 4
        CANCELLED = 130
    }

    class FileStatus {
        <<StrEnum>>
        ADDED
        MODIFIED
        DELETED
        RENAMED
        COPIED
        UNTRACKED
        TYPE_CHANGED
        UNMERGED
    }

    class ChangeArea {
        <<StrEnum>>
        STAGED
        UNSTAGED
        UNTRACKED
    }

    class Severity {
        <<StrEnum>>
        CRITICAL
        HIGH
        MEDIUM
    }

    class ContextCategory {
        <<StrEnum>>
        SOURCE_CODE
        TEST
        DOCUMENTATION
        CONFIG
        ENV_FILE
        EXAMPLE_TEMPLATE
        LOCKFILE
        UNKNOWN
    }

    class CommitType {
        <<StrEnum>>
        FEAT
        FIX
        DOCS
        STYLE
        REFACTOR
        PERF
        TEST
        BUILD
        CI
        CHORE
        REVERT
    }

    class ProposalSource {
        <<StrEnum>>
        LLM
        LLM_RETRY
        OFFLINE_FALLBACK
        USER_EDITED
    }

    class GlobalConfig {
        <<frozen dataclass>>
        +openrouter_api_key: str | None
        +default_model: str
        +fallback_model: str | None
        +request_timeout_s: float
        +protected_branches: tuple~str~
        +max_diff_chars: int
        +auto_fetch_before_push: bool
        +strict_medium_findings: bool
    }

    class LocalConfig {
        <<frozen dataclass>>
        +protected_branches: tuple~str~ | None
        +allowed_scopes: tuple~str~
        +default_model: str | None
        +fallback_model: str | None
        +max_diff_chars: int | None
        +request_timeout_s: float | None
        +auto_fetch_before_push: bool | None
        +strict_medium_findings: bool | None
        +ignore_paths: tuple~str~
        +base_branch: str | None
    }

    class AppConfig {
        <<frozen dataclass>>
        +openrouter_api_key: str | None
        +model: str
        +fallback_model: str | None
        +request_timeout_s: float
        +protected_branches: frozenset~str~
        +allowed_scopes: tuple~str~
        +max_diff_chars: int
        +max_llm_retries: int
        +auto_fetch_before_push: bool
        +strict_medium_findings: bool
        +ignore_paths: tuple~str~
        +base_branch: str | None
        +config_sources: tuple~str~
        +has_api_key: bool
        +masked_api_key: str
        +is_protected_branch(branch: str) bool
    }

    class FileChange {
        <<frozen dataclass>>
        +path: str
        +status: FileStatus
        +area: ChangeArea
        +original_path: str | None
        +is_binary: bool
        +additions: int
        +deletions: int
    }

    class DiffContext {
        <<frozen dataclass>>
        +repo_root: str
        +branch: str | None
        +upstream_branch: str | None
        +is_detached_head: bool
        +files: tuple~FileChange~
        +raw_diff: str
        +truncated_diff: str
        +was_truncated: bool
        +total_diff_chars: int
        +base_branch: str | None
        +recent_commits: tuple~str~
    }

    class SecurityFinding {
        <<frozen dataclass>>
        +rule_id: str
        +severity: Severity
        +category: ContextCategory
        +file_path: str
        +line_number: int | None
        +title: str
        +redacted_excerpt: str
        +remediation: str
        +gate: str
    }

    class SanitizationResult {
        <<frozen dataclass>>
        +findings: tuple~SecurityFinding~
        +gate: str
        +scanned_files: int
        +scanned_chars: int
        +sanitized_diff: str
        +was_truncated: bool
        +strict_medium: bool
        +critical_count: int
        +high_count: int
        +medium_count: int
        +is_blocked: bool
        +has_warnings: bool
    }

    class CommitProposal {
        <<frozen dataclass>>
        +commit_type: CommitType
        +scope: str | None
        +breaking: bool
        +subject: str
        +body: str | None
        +footer: str | None
        +source: ProposalSource
        +attempt: int
        +header: str
        +format_message() str
    }

    class PRDescription {
        <<frozen dataclass>>
        +title: str
        +summary: str
        +changes: tuple~str~
        +testing: tuple~str~
        +breaking_changes: tuple~str~
        +base_branch: str
        +head_branch: str
        +source: ProposalSource
        +to_markdown() str
    }

    class QuillError {
        <<Exception>>
        +message: str
        +exit_code: ExitCode
        +hint: str | None
    }

    class ConfigError {
        +source_path: str | None
    }

    class GitError {
        +command: tuple~str~
        +returncode: int | None
        +stderr_excerpt: str | None
    }

    class SecurityBlockError {
        +result: SanitizationResult
    }

    class ProtectedBranchError {
        +branch: str
        +protected_branches: frozenset~str~
    }

    class LLMError {
        +status_code: int | None
        +retryable: bool
    }

    GlobalConfig ..> AppConfig : fusiona
    LocalConfig ..> AppConfig : sobrescribe
    DiffContext *-- FileChange : contiene
    FileChange --> FileStatus
    FileChange --> ChangeArea
    SanitizationResult *-- SecurityFinding : agrupa
    SecurityFinding --> Severity
    SecurityFinding --> ContextCategory
    CommitProposal --> CommitType
    CommitProposal --> ProposalSource
    PRDescription --> ProposalSource

    QuillError --> ExitCode
    QuillError <|-- ConfigError
    QuillError <|-- GitError
    QuillError <|-- SecurityBlockError
    QuillError <|-- ProtectedBranchError
    QuillError <|-- LLMError
    SecurityBlockError --> SanitizationResult
```

---

## 6. Ciclo de Vida de `CommitProposal` (`stateDiagram-v2`)

Modela el flujo determinista de generación, validación regex/semántica, hasta **2 reintentos automáticos** con retroalimentación del error y **Fallback Offline** garantizado.

```mermaid
stateDiagram-v2
    [*] --> PreLLMGate : DiffContext listo

    PreLLMGate --> SecurityBlocked : CRITICAL o HIGH (o MEDIUM en --strict)
    PreLLMGate --> CheckApiKey : Limpio (diff truncado a <= 8000 chars)

    CheckApiKey --> OfflineFallback : Sin OPENROUTER_API_KEY
    CheckApiKey --> LLMRequest : API key presente (attempt = 1)

    LLMRequest --> OfflineFallback : LLMError no recuperable o timeout
    LLMRequest --> ValidateProposal : Respuesta recibida

    ValidateProposal --> ValidLLM : Cumple regex + reglas semanticas
    ValidateProposal --> RetryFeedback : Fallo validacion y attempt < 3
    ValidateProposal --> OfflineFallback : Fallo validacion y attempt == 3

    RetryFeedback --> LLMRequest : Prompt correctivo (attempt + 1)

    OfflineFallback --> ValidateFallback : Construccion heuristica determinista
    ValidateFallback --> ReadyForReview : Siempre valida (ProposalSource.OFFLINE_FALLBACK)

    ValidLLM --> ReadyForReview : LLM (attempt 1) o LLM_RETRY (attempt 2..3)

    ReadyForReview --> PreCommitGate : Modo --auto
    ReadyForReview --> UserReview : Modo interactivo

    UserReview --> ReadyForReview : Editar manualmente (revalidar)
    UserReview --> Cancelled : Rechazo o Ctrl+C (ExitCode 130)
    UserReview --> PreCommitGate : Aprobado (USER_EDITED o sin cambios)

    PreCommitGate --> SecurityBlocked : Hallazgo bloqueante (ExitCode 3)
    PreCommitGate --> Committed : Limpio (git commit ejecutado)

    SecurityBlocked --> [*] : ExitCode 3
    Cancelled --> [*] : ExitCode 130
    Committed --> [*] : ExitCode 0
```

---

## 7. Checklist de Cumplimiento para Implementación

- [ ] `src/quill/domain/models.py` pasa `mypy --strict` y `ruff check` sin `# type: ignore`.
- [ ] Cero imports de `typer`, `rich`, `questionary`, `httpx`, `pyperclip`, `subprocess` o `pathlib` en `src/quill/domain/`.
- [ ] `repr(global_config)`, `repr(app_config)` y `repr(diff_context)` nunca exponen `openrouter_api_key` ni `raw_diff`.
- [ ] `SecurityFinding.rule_id` valida el formato compatible con `SEC-001`–`SEC-012` y `SEC-FILE`.
- [ ] `CommitProposal.header` es invariablemente aceptado por `core/validator.py` bajo la regex canónica de Conventional Commits.
