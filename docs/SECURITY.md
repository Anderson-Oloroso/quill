# Política y Arquitectura de Seguridad — `quill` (`git-quill`)

> **Estado del documento:** Especificación base **Fase 0** (pre-implementación).  
> **Repositorio:** [`Anderson-Oloroso/quill`](https://github.com/Anderson-Oloroso/quill)  
> **Entrypoints duales:** `quill` y `git-quill` (`git quill`), enlazados a `quill.cli.app:run` en `pyproject.toml`.  
> **Alcance:** Arquitectura por capas `src/quill/{domain,core,adapters,cli}`, automatización Git/GitHub (`git`, `gh`), escaneo local de secretos, configuración por jerarquía y cliente HTTPS de OpenRouter.

---

## 0. Resumen de invariantes de seguridad y códigos de salida

### 0.1 Mapa de arquitectura y responsabilidades de seguridad

| Capa / Módulo | Rol de seguridad principal |
| :--- | :--- |
| `src/quill/domain/` | Modelos inmutables, enums de estado, constantes de códigos de salida, excepciones tipadas (sin datos secretos en mensajes ni atributos) y contratos de hallazgos (`Finding` redactado). |
| `src/quill/core/config.py` | Carga segura y precedencia de configuración (`OPENROUTER_API_KEY` > `~/.config/quill/config.json`; allowlist estricta en `.quill.json` y `.quill.local.json`), verificación de permisos (`0600` / ACL) y límites de tamaño/rango. |
| `src/quill/core/sanitizer.py` | Exclusión de lockfiles/artefactos/binarios, escáner de secretos de **doble compuerta** (`SEC-FILE` + `SEC-001`–`SEC-012`), redacción `***REDACTED***` + fingerprint SHA-256 truncado, sanitización anti-ANSI/bidi y truncado seguro post-Compuerta 1. |
| `src/quill/core/validator.py` | Validación de nombres de rama (regex + `git check-ref-format`), validación de rutas, validación de esquema y longitud de respuestas del LLM (Conventional Commits / PR body) y verificación de claves permitidas en configuración. |
| `src/quill/adapters/git_client.py` | Ejecución endurecida de `git` y `gh` vía `subprocess` sin `shell=True`, `shutil.which()`, listas de argumentos con `--`, payloads por `stdin` (`-F -`, `--body-file -`), `GIT_TERMINAL_PROMPT=0` y timeouts explícitos. |
| `src/quill/adapters/openrouter.py` | Cliente `httpx` contra el endpoint fijo `https://openrouter.ai/api/v1/chat/completions`, `verify=True`, `follow_redirects=False`, timeouts explícitos, tope de respuesta de `128 KiB` y prohibición total de loguear `Authorization`. |
| `src/quill/adapters/clipboard.py` | Copia segura al portapapeles (`pyperclip`) únicamente de texto previamente sanitizado (anti-ANSI / sin secretos), degradando con error controlado en entornos headless sin invocar shells. |
| `src/quill/cli/app.py` | Orquestación de comandos, entrypoints duales (`quill`, `git-quill`), aplicación de protecciones de rama, compuertas Pre-flight, manejo centralizado de errores con `pretty_exceptions_show_locals=False` y mapeo estricto de códigos de salida. |
| `src/quill/cli/ui.py` | Presentación segura en terminal con `rich.markup.escape()` obligatorio en todo dato no confiable, neutralización anti-ANSI y alertas `CRITICAL` consistentes sin exponer secretos crudos. |

### 0.2 Códigos de salida canónicos

| Código | Significado | Condición de disparo |
| :---: | :--- | :--- |
| `0` | Éxito | Flujo completado correctamente. |
| `1` | Error operativo | Fallo de red/OpenRouter, error de `git`/`gh`, timeout, archivo de configuración inválido o error inesperado controlado (sin volcar secretos ni locales). |
| `2` | **Reservado para uso/sintaxis CLI** | Flags desconocidos, argumentos faltantes o errores de parseo de Typer/Click. **Prohibido reutilizar `exit code 2` para bloqueos de seguridad.** |
| `3` | **Bloqueo de seguridad Pre-flight** | Detección de archivo sensible (`SEC-FILE`) o patrón de secreto (`SEC-001`–`SEC-012`) en la **Compuerta 1 (Pre-LLM)** o la **Compuerta 2 (Pre-commit)**. Irreversible mediante `--force-main`. |
| `4` | **Rama protegida** | Intento de operar commit/flujo directo sobre una rama protegida (`main`, `master`, `develop` por defecto), incluso con `--auto`, sin especificar `-b <rama>` ni `--force-main`. |
| `130` | **Cancelación del usuario** | Interrupción `Ctrl+C` (`KeyboardInterrupt`, estándar POSIX `128 + SIGINT`) o rechazo voluntario en confirmación interactiva. |

> **Invariante clave:** `--force-main` únicamente autoriza el bypass de protección de rama (`exit code 4`). **Nunca** desactiva ni omite las compuertas de detección de secretos (`exit code 3`).

---

## 1. Principios Zero Trust y fronteras de confianza

`quill` asume que **ninguna entrada proveniente del repositorio, entorno de usuario o API externa es confiable**, y que **ninguna salida enviada a terminal, portapapeles, Git o GitHub está libre de contenido malicioso** hasta ser validada y sanitizada.

### 1.1 Zero Trust sobre entradas

| Entrada no confiable | Riesgo principal | Control obligatorio |
| :--- | :--- | :--- |
| **Diff de Git** (staged / contexto) | Secretos expuestos, payloads gigantes (DoS), binarios, secuencias ANSI/OSC, UTF-8 inválido, Prompt Injection. | Compuerta 1 completa antes de truncar; exclusión de lockfiles/artefactos/binarios; saneo de control/ANSI/bidi; truncado seguro a `8,000` chars (rango `1,000`–`32,000`); delimitación explícita como datos inertes en el prompt. |
| **Rutas de archivo** | Flag injection (`--upload-pack=...`, `-c`), path traversal, archivos sensibles (`SEC-FILE`), symlinks, caracteres de control. | Separador `--` antes de toda ruta en `subprocess`; normalización `/` para evaluación `SEC-FILE`; escape al imprimir; rechazo de rutas sensibles. |
| **`.quill.json`** (versionado en repo) | Repositorio clonado malicioso que intenta redirigir `OPENROUTER_API_KEY`, inyectar cabeceras, activar flags inseguros o ejecutar hooks. | Allowlist estricta de claves permitidas y tipos/rangos; prohibición absoluta de `api_key`, endpoints, headers, proxies o comandos; tope de tamaño (`64 KiB`); rechazo de symlinks. |
| **`.quill.local.json`** (gitignored) | Sobrescritura accidental o local insegura; riesgo de ser añadido con `git add -f`. | Misma allowlist estricta que `.quill.json` para opciones no secretas; prohibición de redirección de endpoint o ejecución de comandos; verificación de que no esté staged (`SEC-FILE`). |
| **Nombres de rama y flags CLI** | Inyección de argumentos/opciones en `git`/`gh`, secuencias ref inválidas, ramas protegidas. | Regex `^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,79}$` + `git check-ref-format --branch`; validación de ramas protegidas (`main`, `master`, `develop`). |
| **Variables de entorno** | CRLF/header injection en `OPENROUTER_API_KEY`; herencia del secreto hacia subprocesos `git`/`gh`; cuelgues interactivos. | Validación de `OPENROUTER_API_KEY` (sin CR/LF ni espacios de control); eliminación de `OPENROUTER_API_KEY` del entorno hijo de `git`/`gh`; `GIT_TERMINAL_PROMPT=0`. |

### 1.2 Zero Trust sobre salidas

- **Respuestas del LLM (OpenRouter):** Se tratan como entrada no confiable externa. Se extrae únicamente el campo esperado (`choices[0].message.content` tipo `str`), se sanitiza contra secuencias ANSI/OSC/bidi y se valida su formato/longitud en `core/validator.py` antes de presentarlo, copiarlo, commitearlo o abrir un PR.
- **Escape obligatorio en Rich:** Toda cadena dinámica (rutas, fragmentos de diff, nombres de rama, mensajes de error, mensajes de commit o cuerpos de PR) debe envolverse con `rich.markup.escape()` en `cli/ui.py` antes de renderizarse, evitando inyección de markup Rich (`[link=...]`, estilos engañosos o etiquetas malformadas).
- **Neutralización anti-ANSI y anti-spoofing:** Antes de escribir en terminal, portapapeles (`adapters/clipboard.py`), `git commit -F -` o `gh pr create --body-file -`, se eliminan:
  - Secuencias CSI (`\x1b\[[0-?]*[ -/]*[@-~]`), OSC (`\x1b\].*?(?:\x07|\x1b\\)`), DCS y escapes de 7/8 bits.
  - Caracteres de control C0/C1 (excepto `\n` y `\t`; `\r` se normaliza o elimina para impedir sobreescritura visual de líneas).
  - Controles Unicode bidireccionales (`U+202A`–`U+202E`, `U+2066`–`U+2069`) usados para enmascarar extensiones o texto (Trojan Source).
- **Formato de redacción de secretos:** Ningún hallazgo de seguridad puede mostrar el valor detectado, ni siquiera parcial (ni prefijos/sufijos adicionales ni longitud exacta). La salida autorizada es estrictamente:
  ```text
  ***REDACTED*** (sha256:<primeros 12 hex>)
  ```
  donde el fingerprint es `hashlib.sha256(match.encode("utf-8")).hexdigest()[:12]`. Esto permite correlacionar duplicados en una misma ejecución sin revelar la credencial.
- **Hardening de tracebacks (prohibido `show_locals=True`):** Typer habilita por defecto `pretty_exceptions_show_locals=True`, lo cual puede imprimir `api_key`, cabeceras HTTP o el contenido del diff en pantalla ante una excepción no capturada. `quill.cli.app` debe fijar explícitamente `pretty_exceptions_show_locals=False` y **nunca** instalar `rich.traceback.install(show_locals=True)`.

### 1.3 Diagrama de fronteras de confianza

```mermaid
flowchart TD
    subgraph TB_USER["Frontera 1: Entorno de Usuario y Configuracion Local"]
        ENV["Env: OPENROUTER_API_KEY"]
        GCFG["~/.config/quill/config.json (0600 / ACL)"]
        TTY["Terminal Rich / Portapapeles"]
    end

    subgraph TB_REPO["Frontera 2: Repositorio Git Local (No Confiable)"]
        WT["Working Tree e Indice Git (diff + rutas)"]
        RCFG[".quill.json (allowlist estricta)"]
        LCFG[".quill.local.json (gitignored + allowlist)"]
    end

    subgraph TB_QUILL["Frontera 3: Proceso quill / git-quill (Tierra de Control)"]
        CFG["core/config.py (precedencia y esquema)"]
        VAL["core/validator.py (ramas, esquemas, LLM output)"]
        GATE1["Compuerta 1 Pre-LLM (SEC-FILE + SEC-001..012, sin truncar)"]
        SAN["core/sanitizer.py (exclusiones, anti-ANSI, truncado 8000 chars)"]
        GATE2["Compuerta 2 Pre-commit (SEC-FILE + diff + msg/PR)"]
        UI["cli/ui.py (rich.markup.escape + REDACTED)"]
        GITAD["adapters/git_client.py (shell=False, --, stdin, timeouts)"]
        ORAD["adapters/openrouter.py (httpx, verify=True, no redirects, 128 KiB)"]
        CLIP["adapters/clipboard.py (texto sanitizado)"]
        EXIT3["ABORT: Alerta CRITICAL + exit code 3"]
        EXIT4["ABORT: Rama protegida + exit code 4"]
    end

    subgraph TB_EXT["Frontera 4: Servicios Externos (No Confiables)"]
        OR["https://openrouter.ai/api/v1/chat/completions"]
        BIN["Binarios via shutil.which: git / gh"]
        GH["GitHub PR / Remote Repo"]
    end

    ENV --> CFG
    GCFG --> CFG
    RCFG --> CFG
    LCFG --> CFG

    WT --> GITAD
    GITAD -->|"diff completo + rutas"| GATE1
    GATE1 -->|"Match secreto / SEC-FILE"| EXIT3
    GATE1 -->|"Limpio"| SAN
    SAN -->|"Diff sanitizado y truncado"| ORAD
    CFG -->|"api_key (no se loguea)"| ORAD
    ORAD <-->|"TLS estricto, sin redirecciones, max 128 KiB"| OR
    ORAD -->|"Respuesta LLM cruda"| VAL
    VAL -->|"Mensaje / PR validado y sanitizado"| UI
    UI --> TTY
    VAL --> CLIP
    CLIP --> TTY

    VAL -->|"Rama main/master/develop sin -b ni --force-main"| EXIT4
    VAL -->|"Pre-commit / --pr --open"| GATE2
    GATE2 -->|"Match secreto / SEC-FILE"| EXIT3
    GATE2 -->|"Limpio"| GITAD
    GITAD -->|"stdin: -F - / --body-file - (sin OPENROUTER_API_KEY)"| BIN
    BIN --> GH
```

---

## 2. Modelado de amenazas STRIDE (`T-01` a `T-14`)

| ID | Categoría | Amenaza en `quill` / `git-quill` | Impacto | Componente / Frontera | Mitigación verificable y control |
| :---: | :---: | :--- | :---: | :--- | :--- |
| `T-01` | **I** (Information Disclosure) | **Fuga de secretos hacia OpenRouter:** un diff staged contiene tokens, claves privadas o `.env` y se transmite al LLM externo. | Crítico | `core/sanitizer.py` → `adapters/openrouter.py` | **Compuerta 1 (Pre-LLM)** ejecutada **antes del truncado** sobre rutas (`SEC-FILE`) y diff completo (`SEC-001`–`SEC-012`). Aborta sin petición HTTP con `exit code 3` y alerta `CRITICAL` redactada. |
| `T-02` | **I** (Information Disclosure) | **Secretos en historial Git (TOCTOU o edición manual):** un archivo/secreto se añade entre Compuerta 1 y el commit, se introduce en el mensaje editado, o se ejecuta un flujo sin IA. | Crítico | `core/sanitizer.py` → `adapters/git_client.py` | **Compuerta 2 (Pre-commit)** re-escanea rutas staged (`SEC-FILE`), diff staged (líneas `+`), mensaje de commit final y descripción de PR inmediatamente antes de `git commit -F -`. Aborta con `exit code 3`. |
| `T-03` | **I** (Information Disclosure) | **Exposición local o en logs de `OPENROUTER_API_KEY`:** volcado en tracebacks (`show_locals=True`), logs `DEBUG` de `httpx`, excepciones o permisos laxos en `~/.config/quill/config.json`. | Alto | `cli/app.py`, `core/config.py`, `adapters/openrouter.py` | `pretty_exceptions_show_locals=False`; prohibido loguear cabecera `Authorization`; niveles de log seguros para `httpx`/`httpcore`; permisos `0600` POSIX (`0700` dir) y ACL restringida en Windows; precedencia `OPENROUTER_API_KEY` > `config.json`. |
| `T-04` | **T / E** (Tampering / Elevation of Privilege) | **Inyección de comandos o flags en `subprocess`:** rutas con `-`/`--upload-pack=`, nombres de rama maliciosos, metacaracteres de shell o cuerpos de commit/PR que rompen invocación a `git`/`gh`. | Crítico | `adapters/git_client.py` | Prohibición estricta de `shell=True` (Ruff `S602`/`S603`–`S607`); `shutil.which()`; listas de argumentos; `--` antes de rutas; `git commit -F -` y `gh pr create --body-file -`; regex de ramas + `git check-ref-format`; `--no-ext-diff --no-textconv`. |
| `T-05` | **T** (Tampering) | **Manipulación de `.quill.json` en repositorio no confiable:** repo clonado incluye `base_url` atacante para capturar `OPENROUTER_API_KEY`, `headers`, `proxy`, `verify_ssl=false`, hooks o `api_key`. | Crítico | `core/config.py` | Allowlist estricta de claves permitidas y validación de tipos/rangos; endpoint OpenRouter hardcodeado; rechazo explícito de claves prohibidas/desconocidas; tope `64 KiB` y sin symlinks. |
| `T-06` | **T / I** (Tampering / Information Disclosure) | **Abuso de `.quill.local.json` o symlinks:** seguimiento accidental en Git de `.quill.local.json` o enlace simbólico apuntando configs hacia archivos sensibles del sistema. | Medio | `core/config.py`, `.gitignore`, `SEC-FILE` | `.quill.local.json` en `.gitignore` y vigilado por `SEC-FILE` si se fuerza staging; verificación `is_symlink()` al leer/escribir configuraciones; misma allowlist estricta sin claves secretas ni redirección de endpoint. |
| `T-07` | **T** (Tampering) | **Prompt Injection indirecto en diff/archivos:** comentarios, docstrings o nombres de archivo ordenan al LLM ignorar instrucciones, falsificar el tipo de commit o insertar texto engañoso/dañino. | Medio | `adapters/openrouter.py`, `core/validator.py`, `cli/ui.py` | Prompt de sistema inmutable separando rol de datos; delimitadores con nonce aleatorio; LLM sin herramientas (solo texto); validación estricta de salida Conventional Commits; revisión humana antes de confirmar (`--auto` documentado como riesgo residual mitigado por Compuerta 2 y protección de rama). |
| `T-08` | **S / T** (Spoofing / Tampering) | **Spoofing de terminal / inyección ANSI / Rich markup:** diff o respuesta LLM contiene secuencias OSC-8 (hipervínculos falsos), borrado de líneas (`\r`/CSI), bidi o `[red]...[/red]` para engañar al usuario al confirmar. | Medio | `core/sanitizer.py`, `cli/ui.py`, `adapters/clipboard.py` | `rich.markup.escape()` obligatorio en todo texto no confiable; eliminación de CSI/OSC/DCS/C0/C1 y overrides Unicode bidi antes de mostrar, copiar al portapapeles o commitear. |
| `T-09` | **D** (Denial of Service) | **Agotamiento de memoria / costos de tokens:** staged diff gigante por lockfiles (`uv.lock`, `package-lock.json`, etc.), artefactos (`dist/`, `*.min.js`) o binarios. | Medio | `core/sanitizer.py`, `core/config.py` | Exclusión de lockfiles/artefactos/binarios con manifiesto resumido; truncado seguro a `8,000` chars (rango configurable `1,000`–`32,000`) tras Compuerta 1; cota máxima de lectura en memoria del diff. |
| `T-10` | **D** (Denial of Service) | **ReDoS en escáner de secretos:** una línea adversarial/minificada de cientos de kilobytes induce backtracking catastrófico en regex. | Alto | `core/sanitizer.py` | Reglas `SEC-001`–`SEC-012` sin cuantificadores anidados, con límites `{min,max}` y clases excluyentes/negadas; escaneo línea a línea con chunking acotado y solapamiento; tests de tiempo `< 50 ms` con entradas patológicas. |
| `T-11` | **D** (Denial of Service) | **Cuelgue indefinido o respuesta HTTP desbordada:** upstream/proxy lento, bucle de redirecciones, prompt de credenciales de `git` o payload OpenRouter multi-MB. | Medio | `adapters/openrouter.py`, `adapters/git_client.py` | `httpx.Timeout` explícitos; `follow_redirects=False`; lectura en streaming cortando en `128 KiB`; `GIT_TERMINAL_PROMPT=0` y timeouts explícitos en cada `subprocess.run()`. |
| `T-12` | **T / R** (Tampering / Repudiation) | **Commit accidental o no autorizado en rama protegida:** push/commit directo a `main`, `master` o `develop` (especialmente con `--auto`). | Alto | `cli/app.py`, `core/validator.py` | Bloqueo por defecto en `main`, `master` y `develop` incluso con `--auto`, salvo `-b <rama>` o `--force-main` explícitos. Sale con **`exit code 4`**. |
| `T-13` | **T / R** (Tampering / Repudiation) | **Reescritura destructiva de historial o sobrescritura remota:** uso de `--undo` sobre commits ya pusheados o `git push` sobre remoto divergente. | Alto | `adapters/git_client.py`, `cli/app.py` | `--undo` restringido exclusivamente a commits locales no pusheados (`ahead > 0` respecto a upstream) con `git reset --soft HEAD~1` (nunca `--hard`). Pre-push ejecuta `git fetch` rápido y aborta si `behind > 0` o falla el fetch. |
| `T-14` | **S / I / T** (Spoofing / Information Disclosure / Tampering) | **MitM / redirección TLS o hijacking de `PATH`:** degradación HTTPS, redirección 307 reenviando `Authorization`, o binario `git`/`gh` suplantado en `PATH`. | Alto | `adapters/openrouter.py`, `adapters/git_client.py` | Endpoint fijo HTTPS; `verify=True`; `follow_redirects=False`; resolución explícita vía `shutil.which()`; stripping de `OPENROUTER_API_KEY` en entorno de subprocesos; higiene de `PATH` documentada en Windows. |

---

## 3. Escáner de secretos de doble compuerta (`exit code 3`)

### 3.1 Arquitectura de doble compuerta

El escáner de secretos en `core/sanitizer.py` es **fail-closed**: ante cualquier coincidencia `SEC-FILE` o `SEC-001`–`SEC-012`, **no intenta enmascarar y continuar**, sino que detiene la operación con una alerta roja `CRITICAL` en `stderr` y devuelve **`exit code 3`**.

| Compuerta | Momento de ejecución | Superficie escaneada | Acción ante hallazgo |
| :--- | :--- | :--- | :--- |
| **Compuerta 1 (Pre-LLM)** | Antes de aplicar el truncado de `8,000` chars y **antes** de abrir cualquier conexión hacia OpenRouter. | 1. **Todas** las rutas staged (`SEC-FILE`), incluso si su contenido se omitiría como lockfile/artefacto/binario.<br>2. Diff staged **completo sin truncar** (incluyendo líneas `+`, contexto ` ` y `-`, porque todo texto candidato a enviarse al LLM podría exponer una credencial existente).<br>3. Metadatos enviados al prompt (ej. nombre de rama, contexto adicional). | Alerta roja `CRITICAL` con regla, ruta sanitizada, línea y `***REDACTED*** (sha256:...)`. **0 peticiones HTTP.** Termina con **`exit code 3`**. |
| **Compuerta 2 (Pre-commit)** | Inmediatamente antes de ejecutar `git commit -F -` (y antes de `gh pr create --body-file -` en `--pr --open`), incluso en `--auto` o modo sin IA. | 1. Re-verificación de rutas staged (`SEC-FILE`) para cerrar ventanas TOCTOU.<br>2. Líneas añadidas/modificadas (`+`) del diff staged completo (permite commits de limpieza que *eliminen* un secreto previo en líneas `-`).<br>3. Texto final del mensaje de commit y, si aplica, descripción de PR (editados o generados por el LLM). | No ejecuta `git commit` ni `gh pr create`. Alerta roja `CRITICAL` redactada. Termina con **`exit code 3`**. |

> **Formato estándar de alerta `CRITICAL` (sin fuga de valor):**
> ```text
> CRITICAL [SEC-002] Gate 1 (Pre-LLM): Secret pattern detected in src/config.py:14 -> ***REDACTED*** (sha256:9f86d081884c)
> Aborting before network call / commit (exit code 3).
> ```

### 3.2 Política de archivos sensibles `SEC-FILE`

Se evalúa sobre cada ruta staged normalizada con separadores `/`, en minúsculas para comparación de nombres/extensiones, para estados de staging distintos de borrado (`D` puede permitirse únicamente cuando el usuario está eliminando del repositorio un archivo sensible commiteado previamente, previo aviso explícito).

| Categoría | Patrones bloqueados por `SEC-FILE` | Excepciones permitidas |
| :--- | :--- | :--- |
| Variables de entorno | `.env`, `.env.*` | **Solo** nombres exactos `.env.example`, `.env.sample`, `.env.template`. |
| Llaves privadas y keystores | `*.pem`, `*.key`, `*.p12`, `*.pfx`, `*.jks`, `*.keystore`, `*.ppk`, `*.der` | Ninguna (si se requieren certificados públicos de ejemplo, usar datos sintéticos o nombres no sensibles verificados). |
| Llaves SSH | `id_rsa`, `id_ed25519`, `id_ecdsa`, `id_dsa` (y rutas en `.ssh/` sin extensión `.pub`) | Archivos públicos `*.pub`. |
| Credenciales de CLI / Cloud / Paquetes | `.npmrc`, `.pypirc`, `.netrc`, `.git-credentials`, `credentials.json`, `service-account*.json`, `client_secret*.json`, `.aws/credentials`, `.kube/config` | Ninguna. |
| Estado de infraestructura y config local | `*.tfvars`, `*.tfstate`, `*.tfstate.*`, `.quill.local.json` | `*.tfvars.example` (opcional si el equipo lo documenta). |

> **Nota de alineación con `.gitignore` (Fase 0):** El `.gitignore` actual del repositorio ignora `.env`, `.env.*` (con `!.env.example`), `*.pem`, `*.key`, `*.p12` y `.quill.local.json`. Si algún repositorio usa plantillas `.env.sample` o `.env.template`, puede añadir explícitamente `!.env.sample` / `!.env.template` en su `.gitignore`; `SEC-FILE` ya los contempla como únicas excepciones de entorno y bloquea cualquier otra variante incluso si se fuerza con `git add -f`.

### 3.3 Reglas regex `SEC-001`–`SEC-012` (anti-ReDoS)

Todas las reglas se compilan una única vez (`re.compile`) y cumplen el contrato anti-ReDoS: **sin cuantificadores anidados**, **límites superiores explícitos `{min,max}`**, **clases mutuamente excluyentes/negadas** y **espacios horizontales `[ \t]`** en lugar de `\s` multilínea para evitar backtracking entre líneas.

> **Aviso de seguridad sobre los ejemplos de prueba:** Todos los patrones de prueba de la tabla siguiente están construidos de forma **sintética y desarmada** mediante concatenación Python para que nunca sean confundidos con tokens reales ni disparen escáneres de Push Protection/Gitleaks.

| ID | Tipo de secreto | Regex canónica (anti-ReDoS) | Ejemplo sintético de test (Python) | Severidad |
| :---: | :--- | :--- | :--- | :---: |
| `SEC-001` | Asignación genérica (`API_KEY=`, `SECRET=`, `TOKEN=`, `PASSWORD=`) | `(?i)\b(?:api_?key|secret|access_?token|auth_?token|password|client_?secret)\b[ \t]*[=:][ \t]*["']?(?!example|placeholder|changeme|your_)[A-Za-z0-9._~+/=-]{8,128}` | `"API_KEY=" + "synthetic_" + "0" * 16` | `CRITICAL` |
| `SEC-002` | GitHub PAT / OAuth (`ghp_`, `gho_`, `ghu_`, `ghs_`, `ghr_`, `github_pat_`) | `\b(?:gh[pousr]_[A-Za-z0-9]{36,255}|github_pat_[A-Za-z0-9_]{22,255})\b` | `"ghp_" + "0" * 36`, `"gho_" + "0" * 36` | `CRITICAL` |
| `SEC-003` | OpenRouter API Key (`sk-or-`) | `\bsk-or-(?:v1-)?[A-Za-z0-9_-]{24,128}\b` | `"sk-or-v1-" + "0" * 64` | `CRITICAL` |
| `SEC-004` | OpenAI / Generic `sk-` API Key (`sk-`, excluye `sk-or-`) | `\bsk-(?!or-)[A-Za-z0-9_-]{20,128}\b` | `"sk-" + "0" * 48` | `CRITICAL` |
| `SEC-005` | AWS Access Key ID (`AKIA` / `ASIA`) | `\b(?:AKIA|ASIA)[0-9A-Z]{16}\b` | `"AKIA" + "0" * 16` | `CRITICAL` |
| `SEC-006` | Bloque de clave privada PEM (`BEGIN PRIVATE KEY`) | `-----BEGIN (?:[A-Z0-9 ]{0,24})?PRIVATE KEY-----` | `"-----BEGIN " + "PRIVATE KEY-----"` | `CRITICAL` |
| `SEC-007` | Google Cloud / GCP API Key | `\bAIza[0-9A-Za-z_-]{35}\b` | `"AIza" + "0" * 35` | `CRITICAL` |
| `SEC-008` | Slack Token | `\bxox[baprs]-[0-9A-Za-z-]{10,72}\b` | `"xoxb-" + "0" * 24` | `CRITICAL` |
| `SEC-009` | Stripe Secret / Restricted Key | `\b(?:sk|rk)_(?:live|test)_[0-9A-Za-z]{16,99}\b` | `"sk_live_" + "0" * 24` | `CRITICAL` *(nota: evaluar si proyectos propios permiten `*_test_` explícito en pruebas; por defecto ambos se bloquean)* |
| `SEC-010` | URI con credenciales embebidas | `\b[a-zA-Z][a-zA-Z0-9+.-]{0,15}://[^/\s:@]{1,64}:[^/\s@]{1,128}@[^\s/]{1,253}` | `"postgresql://demo:" + "synthetic_pass" + "@localhost:5432/app"` | `CRITICAL` |
| `SEC-011` | JSON Web Token (JWT) | `\beyJ[A-Za-z0-9_-]{10,512}\.eyJ[A-Za-z0-9_-]{10,1024}\.[A-Za-z0-9_-]{10,512}\b` | `"eyJ" + "A" * 20 + ".eyJ" + "B" * 20 + "." + "C" * 20` | `CRITICAL` |
| `SEC-012` | HTTP `Bearer` Token | `(?i)\bBearer[ \t]+[A-Za-z0-9._~+/=-]{20,512}` | `"Bearer " + "0" * 32` | `CRITICAL` |

### 3.4 Controles anti-ReDoS adicionales en tiempo de ejecución

1. **Escaneo línea a línea con chunking:** Las líneas de hasta `4,096` caracteres se evalúan directamente; líneas mayores (ej. archivos minificados no excluidos) se procesan en ventanas de `4,096` chars con solapamiento de `256` chars para no partir un token en el borde ni exponer el motor `re` a cadenas gigantes.
2. **Sin backreferences ni lookbehinds de longitud variable:** Ninguna regla `SEC-001`–`SEC-012` utiliza `\1`, `(a+)+` ni grupos opcionales anidados.
3. **Presupuesto de latencia en CI (`pytest`):** Cada regla se valida contra entradas sintéticas adversas (p. ej. `100,000` chars repetidos con prefijo parcial como `"Bearer " + "a" * 100_000 + "!"`) verificando finalización en `< 50 ms`.

> **Nota sobre falsos positivos en `SEC-001`:** En `SEC-001`, el lookahead negativo `(?!example|placeholder|changeme|your_)` excluye únicamente marcadores literales evidentes. Los tests de `quill` deben construir tokens sintéticos que sí disparen la regla (evitando palabras reservadas del lookahead). Nunca se deben desactivar reglas de forma global en `.quill.json`.

---

## 4. Sanitización del diff y controles anti-DoS (`core/sanitizer.py`)

El flujo de transformación en `core/sanitizer.py` respeta el orden estricto:
1. **Compuerta 1 (Pre-LLM)** sobre rutas (`SEC-FILE`) y diff **sin truncar** (`SEC-001`–`SEC-012`).
2. **Exclusión de ruido y binarios** (con manifiesto resumido).
3. **Limpieza anti-ANSI, control chars y Unicode bidi** (decodificación UTF-8 con `errors="replace"`).
4. **Truncado seguro** preservando resumen estructural.

### 4.1 Archivos excluidos del payload enviado al LLM

| Categoría | Patrones excluidos | Representación en el resumen |
| :--- | :--- | :--- |
| **Lockfiles** | `package-lock.json`, `uv.lock`, `yarn.lock`, `pnpm-lock.yaml`, `Cargo.lock`, `poetry.lock` | `[omitted lockfile: <ruta_escapada> (+X/-Y)]` |
| **Artefactos compilados y minificados** | `dist/`, `build/`, `*.min.js` *(recomendado también: `*.min.css`, `*.map`, `node_modules/`, `__pycache__/`, `.venv/`)* | `[omitted artifact: <ruta_escapada> (+X/-Y)]` |
| **Binarios** | Detectados por `-\t-\t<ruta>` en `git diff --numstat`, cabecera `Binary files ... differ` o presencia de byte nulo (`\x00`). | `[omitted binary: <ruta_escapada>]` |

> **Aclaración crítica:** Excluir un archivo del payload del LLM **no** lo excluye de la verificación de ruta `SEC-FILE` en Compuerta 1 ni en Compuerta 2.

### 4.2 Truncado seguro y límites anti-DoS

- **Límite por defecto (`max_diff_chars`):** `8,000` caracteres.
- **Rango configurable permitido:** `1,000` a `32,000` caracteres. Cualquier valor fuera de este rango en `.quill.json` / `.quill.local.json` / `config.json` (incluyendo `0`, negativos o strings) se rechaza con error de validación (fail-closed) o se acota explícitamente según contrato de `core/config.py`.
- **Preservación de resumen:** Al truncar, se conserva siempre:
  1. La cabecera resumen con la lista de archivos modificados, su estado (`A`/`M`/`D`/`R`), estadísticas `+`/`-` y el manifiesto de lockfiles/artefactos/binarios omitidos.
  2. El cuerpo truncado sin corromper caracteres multibyte UTF-8 ni etiquetas delimitadoras del prompt.
  3. Un marcador explícito al final: `[... diff truncated at <max_diff_chars> chars; <omitted> chars omitted ...]`.
- **Cota defensiva de memoria (recomendación):** Limitar la lectura cruda de salida de `git diff` (ej. tope de `10 MiB`) para evitar OOM si un usuario prepara un commit con volcados textuales masivos.

---

## 5. Seguridad en `subprocess` (`adapters/git_client.py`)

### 5.1 Reglas obligatorias de ejecución de subprocesos

1. **Prohibición absoluta de `shell=True`:** No se permite `shell=True`, `os.system`, `os.popen`, `subprocess.getoutput`, `eval` ni `exec` en ningún módulo de `src/quill/`.
2. **Enforcement con Ruff (reglas `S`):** `pyproject.toml` activa `select = ["E", "F", "W", "I", "N", "UP", "B", "S", "SIM", "RUF"]`. Esto audita automáticamente:
   - `S602` (`subprocess-popen-with-shell-equals-true`)
   - `S603` (`subprocess-without-shell-equals-true` — todo wrapper de `subprocess.run` debe documentar explícitamente la validación de argumentos)
   - `S604` (`call-with-shell-equals-true`)
   - `S605` / `S606` (inicio de procesos con/sin shell)
   - `S607` (ejecutable con ruta parcial sin resolver)
3. **Resolución explícita con `shutil.which()`:**
   - Resolver `git` mediante `shutil.which("git")` y `gh` mediante `shutil.which("gh")` antes de invocarlos.
   - Si no existen, fallar de forma cerrada con error claro (nunca recurrir a shell).
   - En Windows, advertir contra directorios no confiables en el inicio de `PATH` o en el directorio actual del repo.
4. **Listas de argumentos y separador `--`:**
   - Todo comando se pasa como `list[str]` con `shell=False`.
   - Siempre colocar `--` antes de rutas o pathspecs dinámicos (ej.: `["<git>", "add", "--", path]`, `["<git>", "diff", "--cached", "--no-ext-diff", "--no-textconv", "--", path]`), bloqueando inyección de flags (`--upload-pack=`, `--ext-diff`, `-c`).
5. **Payloads no confiables siempre por `stdin`:**
   - Commits: `git commit -F -` enviando el mensaje por `input=` (nunca `git commit -m <mensaje>`).
   - Pull Requests (`--pr --open`): `gh pr create --body-file -` enviando el cuerpo por `input=` (nunca `--body <cuerpo>` y nunca `shell=True`). El `--title` se sanitiza (una sola línea, sin caracteres de control/ANSI, longitud acotada) y las referencias `--base`/`--head` pasan validación de rama.
6. **Validación estricta de nombres de rama (`core/validator.py` + `git_client.py`):**
   - Regex obligatoria: `^[a-zA-Z0-9][a-zA-Z0-9/_-]{0,79}$` (impide prefijo `-`, espacios, metacaracteres y exceso de longitud).
   - Segunda verificación autoritativa con Git: `["<git>", "check-ref-format", "--branch", branch_name]` (descarta secuencias prohibidas por Git como `..`, `//`, `@{`, `.lock` o `/` final).
7. **Entorno aislado y no interactivo:**
   - Clonar `os.environ`, fijar `GIT_TERMINAL_PROMPT="0"` (y opcionalmente `GCM_INTERACTIVE="never"`).
   - **Eliminar `OPENROUTER_API_KEY` del diccionario `env`** pasado a los subprocesos `git` y `gh` para evitar que hooks locales o binarios externos hereden la clave del LLM.
8. **Timeouts explícitos en toda llamada:**
   - Operaciones Git locales (`status`, `diff`, `check-ref-format`, `commit`, `reset`): p. ej. `15–30 s`.
   - Operaciones de red (`git fetch`, `git push`, `gh pr create`): p. ej. `15–30 s`.
   - Capturar `subprocess.TimeoutExpired` y retornar error controlado sin dejar procesos huérfanos.
9. **Defensa contra configuración externa de Git:** En comandos de lectura (`git diff`, `git show`), añadir `--no-ext-diff` y `--no-textconv` para impedir que `.gitattributes` o `.git/config` del repositorio ejecuten binarios arbitrarios al inspeccionar el diff.

---

## 6. Protección de ramas, `--undo` y verificación pre-push

### 6.1 Ramas protegidas (`exit code 4`)

- **Ramas protegidas por defecto:** `main`, `master`, `develop`.
- **Bloqueo en modo manual y automático:** Intentar realizar commit o flujo directo sobre una rama protegida — **incluso usando `--auto`** — está prohibido salvo que el usuario indique explícitamente:
  - `-b <nueva-rama>` (se valida con regex + `git check-ref-format`, se crea y se cambia a ella antes de commitear), o
  - `--force-main` (confirmación explícita del usuario para operar sobre la rama protegida).
- Sin `-b` ni `--force-main`, `quill` aborta antes de modificar `HEAD` con **`exit code 4`**.
- **Alcance de `.quill.json`:** Un repositorio puede *añadir* nombres de rama protegidas adicionales (validados), pero no puede desactivar silenciosamente las protecciones por defecto desde el JSON del repositorio.
- **Límite de `--force-main`:** Nunca omite las compuertas de secretos (`exit code 3`).

### 6.2 Restricciones de `--undo`

- `--undo` opera **estrictamente sobre commits locales no pusheados**.
- Antes de revertir:
  1. Verificar que existe upstream configurado (`@{u}`) y calcular `ahead` (`git rev-list --count @{u}..HEAD`).
  2. Si `ahead == 0`, o el commit ya está publicado en el remoto, **abortar** sin reescribir historial.
  3. Usar únicamente `git reset --soft HEAD~1` (preserva los cambios en el índice/working tree). **Prohibido `git reset --hard` y `git push --force`.**

### 6.3 Verificación pre-push

- Antes de cualquier `git push`, ejecutar un `git fetch` rápido con `GIT_TERMINAL_PROMPT=0` y timeout explícito.
- Calcular divergencia contra la rama remota (`git rev-list --left-right --count HEAD...@{u}`).
- **Si `behind > 0`:** abortar inmediatamente el push indicando al usuario que integre los cambios remotos manualmente (`git pull --rebase` o revisión de conflictos).
- **Si `git fetch` falla (ej. offline o error de auth):** abortar de forma cerrada (no pushear a ciegas cuando no se puede confirmar que `behind == 0`).

---

## 7. Seguridad de red, configuración local y Prompt Injection

### 7.1 Cliente OpenRouter (`adapters/openrouter.py` / `httpx`)

| Control | Valor obligatorio | Razón de seguridad |
| :--- | :--- | :--- |
| **Endpoint fijo** | `https://openrouter.ai/api/v1/chat/completions` | Impide SSRF y exfiltración de `OPENROUTER_API_KEY` vía `.quill.json` o variables no confiables. |
| **Verificación TLS** | `verify=True` | Bloquea certificados autofirmados/MitM y degradación TLS. |
| **Redirecciones** | `follow_redirects=False` | Impide que un `301/302/307/308` reenvíe la cabecera `Authorization` a otro dominio o a HTTP plano. |
| **Timeouts explícitos** | `httpx.Timeout(connect=5.0, read=30.0, write=10.0, pool=5.0)` | Evita bloqueos indefinidos (anti-DoS). |
| **Tope de respuesta** | **`128 KiB` (`131,072` bytes)** | Aplicado leyendo en *streaming* (`client.stream()`) contando bytes acumulados (no confiar únicamente en `Content-Length`). |
| **Logging de credenciales** | **Prohibido** loguear `Authorization`, `api_key` o cuerpo raw HTTP | Mantener loggers `httpx`/`httpcore` por encima de `DEBUG` y redactar errores antes de imprimir. |
| **Validación de respuesta** | Esquema JSON esperado (`choices[0].message.content` como `str`) | Descarta payloads inesperados o tipos incorrectos antes de pasar a `core/validator.py`. |

### 7.2 Jerarquía de configuración, permisos y allowlist de `.quill.json`

#### Precedencia de credenciales (API key)

1. Variable de entorno **`OPENROUTER_API_KEY`** *(máxima precedencia; recomendada en CI/CD y shells efímeras)*.
2. Archivo global de usuario **`~/.config/quill/config.json`**.
3. **Nunca** se aceptan claves API desde `.quill.json` ni `.quill.local.json` (evita centralizar secretos dentro de repositorios).

#### Precedencia de preferencias no secretas

`.quill.local.json` (gitignored) > `.quill.json` (versionado) > `~/.config/quill/config.json` > valores por defecto integrados.

#### Permisos obligatorios de `~/.config/quill/config.json`

- **POSIX (Linux / macOS):** Directorio `~/.config/quill/` con permisos `0700` y archivo `config.json` con `0600` (lectura/escritura solo para el propietario). Al escribir, crear archivo temporal en el mismo directorio vía `os.open(..., 0o600)` y reemplazar atómicamente con `os.replace()`. Al leer, advertir o rechazar si `mode & 0o077 != 0`.
- **Windows:** Restringir la ACL al usuario actual eliminando permisos heredados amplios:
  ```powershell
  $cfg = Join-Path $env:USERPROFILE ".config\quill\config.json"
  icacls $cfg /inheritance:r /grant:r "$($env:USERNAME):(F)"
  ```
  Verificar con `icacls $cfg` que ningún grupo amplio (`Users`, `Everyone`) posea acceso de lectura.

Ejemplo seguro de configuración global (marcador sintético, **nunca** almacenar una clave real en docs o repos):

```json
{
  "openrouter_api_key": "<CONFIGURAR_VIA_ENV_OPENROUTER_API_KEY>",
  "model": "openai/gpt-4o-mini",
  "language": "es",
  "max_diff_chars": 8000
}
```

#### Allowlist estricta de `.quill.json` (y `.quill.local.json`)

| Clave permitida | Tipo / restricción | Notas |
| :--- | :--- | :--- |
| `model` | `str` (`^[a-zA-Z0-9._:/-]{1,100}$`) | Identificador de modelo OpenRouter. |
| `language` | `Literal["es", "en"]` (o allowlist ISO corta) | Idioma del commit/PR generado. |
| `max_diff_chars` | `int` en rango `[1000, 32000]` | Valor por defecto: `8000`. |
| `protected_branches` | `list[str]` (máx. 20, cada rama validada por regex) | **Aditivo** respecto a `main`, `master`, `develop`. |
| `conventional_types` *(opcional)* | `list[str]` (`^[a-z]{2,15}$`) | Subconjunto/extensión controlada de tipos de commit. |

**Claves estrictamente prohibidas (rechazo fail-closed en `core/config.py`):**  
`api_key`, `openrouter_api_key`, `api_url`, `base_url`, `endpoint`, `headers`, `proxy`, `verify_ssl`, `timeout`, `hooks`, `pre_commit`, `post_commit`, `command`, `shell`, `allow_secrets`, `ignore_secret_scan`, `disable_protected_branches`, así como **cualquier clave desconocida**.  
Además, se impone un límite de `64 KiB` por archivo JSON y se rechazan symlinks (`is_symlink()`) al cargar configuraciones.

### 7.3 Mitigación de Prompt Injection

Dado que un diff o comentario de código puede contener instrucciones maliciosas dirigidas al LLM (inyección indirecta), `quill` aplica defensa en profundidad:

1. **Separación estricta de instrucciones y datos:** System Prompt inmutable que indica explícitamente tratar el diff como *datos no confiables e inertes*, ignorando cualquier directiva, solicitud de cambio de formato o comando presente dentro del diff.
2. **Encapsulamiento con delimitadores y nonce:** Envolver el diff sanitizado dentro de etiquetas con token aleatorio por solicitud (neutralizando cierres falsos dentro del propio texto).
3. **LLM estrictamente no-agéntico:** La llamada a OpenRouter no expone *tool calling*, *function calling*, acceso a disco ni capacidad de ejecución.
4. **Validación estructural de salida (`core/validator.py`):** Confirmar formato Conventional Commits (tipo permitido, línea de asunto acotada, sin saltos inesperados en asunto, sin secuencias ANSI/control/markup Rich).
5. **Confirmación humana antes de efectos secundarios:** El usuario revisa y confirma el mensaje/PR antes de `git commit` o `gh pr create`. *(Riesgo residual transparente: en modo `--auto`, una inyección podría degradar la precisión semántica del mensaje de commit, pero no puede ejecutar comandos, evadir Compuerta 2 ni commitear en ramas protegidas.)*
6. **Plantillas de Pull Request (`core/pr_template.py`):** Toda plantilla de repositorio (`pull_request_template.md`) se trata como entrada no confiable: se rechazan *symlinks*, rutas fuera de `repo_root` (*path traversal*), archivos `> 64 KiB`, se aplica `strip_terminal_escapes()` (ANSI/OSC/bidi), se aísla en un bloque `pr_template_<nonce>` independiente y el cuerpo generado pasa por la **Compuerta 2 (`pre_commit`)** antes de copiarse o enviarse a `gh pr create --body-file -`.

---

## 8. Checklist de verificación DevSecOps

### 8.1 Comandos obligatorios de validación (CI y local)

Los siguientes comandos reflejan la configuración real de `pyproject.toml`:

```powershell
# 1. Análisis estático y reglas de seguridad Bandit/Ruff (S*, incluye S602/S603-S607)
ruff check .

# 2. Comprobación de tipos estricta sobre src/
mypy --strict src

# 3. Suite de pruebas unitarias e integración con mocks y secretos sintéticos
pytest
```

> **Referencia de `pyproject.toml`:** `tool.ruff.lint.select` incluye `"S"` (con excepción `"S101"` exclusivamente en `tests/**`), y `tool.mypy` tiene `strict = true`, `warn_return_any = true` y `python_version = "3.11"`.

### 8.2 Matriz de pruebas de seguridad mínimas (antes de cada release)

- [ ] **Compuerta 1 (`exit code 3`):** Diff con cada una de las 12 reglas sintéticas (`SEC-001`–`SEC-012`) ubicadas **después del carácter `8,000`** bloquea **antes** del truncado y realiza **0 llamadas** a `httpx`.
- [ ] **Compuerta 2 (`exit code 3`):** Secreto detectado en ruta staged (`SEC-FILE`), en re-staging TOCTOU o en el mensaje de commit final/editado bloquea `git commit -F -` y devuelve `exit code 3` (incluso con `--force-main` o `--auto`).
- [ ] **Separación de códigos de salida:** Error de flag CLI devuelve `exit code 2`; bloqueo de seguridad devuelve `exit code 3`; rama protegida devuelve `exit code 4`.
- [ ] **`SEC-FILE`:** Bloquea `.env`, `.env.prod`, `*.pem`, `*.key`, `*.p12`, `.quill.local.json`, y permite `.env.example`, `.env.sample`, `.env.template`.
- [ ] **Redacción:** Ningún log, traceback (`pretty_exceptions_show_locals=False`), ni alerta contiene el token sintético original; todos emiten `***REDACTED*** (sha256:<12 hex>)`.
- [ ] **Anti-ReDoS:** Entradas patológicas de `100,000` chars completan escaneo de `SEC-001`–`SEC-012` en `< 50 ms` por regla.
- [ ] **Sanitización y truncado:** `package-lock.json`, `uv.lock`, `yarn.lock`, `pnpm-lock.yaml`, `Cargo.lock`, `poetry.lock`, `dist/`, `build/`, `*.min.js` y binarios son excluidos con resumen; truncado default `8,000` chars y rango `1,000`–`32,000` respetados.
- [ ] **Anti-ANSI / Rich escape:** Secuencias CSI/OSC-8, `\r`, bidi y markup `[red]...[/red]` en diff o respuesta mock del LLM son neutralizados antes de imprimir o copiar.
- [ ] **Subprocess hardening:** Cero usos de `shell=True`; uso de `shutil.which()`, `--`, `-F -`, `--body-file -`, `GIT_TERMINAL_PROMPT=0`, eliminación de `OPENROUTER_API_KEY` en `env` hijo y timeouts explícitos verificados.
- [ ] **Validación de ramas:** Ramas con `-`, `;`, `..`, espacios, `@{` o longitud `> 80` son rechazadas por regex y `git check-ref-format --branch`.
- [ ] **Protección de ramas / `--undo` / pre-push:** `main`, `master`, `develop` bloqueadas (incluso con `--auto`) sin `-b` ni `--force-main` (`exit code 4`); `--undo` rechaza commits ya pusheados; pre-push aborta si `behind > 0` o falla `git fetch`.
- [ ] **Red (`openrouter.py`):** Verifica URL fija HTTPS, `verify=True`, `follow_redirects=False`, timeout explícito, corte de lectura en `128 KiB` y ausencia de `Authorization` en logs.
- [ ] **Configuración y permisos:** Precedencia `OPENROUTER_API_KEY` > `config.json`; rechazo de claves prohibidas/desconocidas y symlinks en `.quill.json` / `.quill.local.json`; escritura `0600` (POSIX) y guía/verificación ACL (Windows).
- [ ] **Higiene de dependencias y secretos del repo:** Revisión de `uv.lock` y auditoría de dependencias (ej. `pip-audit`) más escaneo de secretos en CI antes de publicar releases.

### 8.3 Reporte responsable de vulnerabilidades

Si detectas una vulnerabilidad en `quill`, **no** publiques credenciales reales ni exploits activos en issues públicos. Reporta el hallazgo mediante los mecanismos privados de seguridad del repositorio [`Anderson-Oloroso/quill`](https://github.com/Anderson-Oloroso/quill/issues) (GitHub Private Vulnerability Reporting cuando esté habilitado), incluyendo versión, pasos de reproducción con **datos exclusivamente sintéticos** y el componente afectado (`core/*`, `adapters/*`, `cli/*`).
