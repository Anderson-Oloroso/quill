#!/bin/sh
set -eu

REPO="Anderson-Oloroso/quill"
GIT_URL="https://github.com/${REPO}.git"
API_BASE="https://api.github.com/repos/${REPO}/releases"
VERSION="${QUILL_VERSION:-}"

if [ -n "$VERSION" ]; then
    if ! printf '%s\n' "$VERSION" | grep -Eq '^v?[0-9]+\.[0-9]+\.[0-9]+([.-][0-9A-Za-z]+)*$'; then
        printf "Error: invalid version format '%s'. Expected SemVer (e.g. v0.2.1 or 0.2.1).\n" "$VERSION" >&2
        exit 1
    fi
    case "$VERSION" in
        v*) ;;
        *) VERSION="v${VERSION}" ;;
    esac
fi

# 1. Ensure uv is installed.
if ! command -v uv >/dev/null 2>&1; then
    printf "uv not found. Installing uv...\n"
    if command -v curl >/dev/null 2>&1; then
        curl -LsSf https://astral.sh/uv/install.sh | sh
    elif command -v wget >/dev/null 2>&1; then
        wget -qO- https://astral.sh/uv/install.sh | sh
    else
        printf "Error: neither curl nor wget is available to install uv.\n" >&2
        exit 1
    fi
    export PATH="${HOME}/.local/bin:${HOME}/.cargo/bin:${PATH}"
    if ! command -v uv >/dev/null 2>&1; then
        printf "Error: uv was installed but is not yet in PATH. Restart your shell and retry.\n" >&2
        exit 1
    fi
fi

# 2. Resolve wheel asset from GitHub Releases (fallback to git+https).
if [ -n "$VERSION" ]; then
    API_URL="${API_BASE}/tags/${VERSION}"
else
    API_URL="${API_BASE}/latest"
fi

WHEEL_URL=""
if command -v curl >/dev/null 2>&1; then
    RELEASE_JSON="$(curl -fsSL -H "User-Agent: quill-installer" "$API_URL" 2>/dev/null || true)"
    if [ -n "$RELEASE_JSON" ]; then
        WHEEL_URL="$(printf '%s' "$RELEASE_JSON" \
            | grep -Eo '"browser_download_url"[[:space:]]*:[[:space:]]*"[^"]+\.whl"' \
            | head -n 1 \
            | sed -E 's/.*"([^"]+\.whl)"/\1/' || true)"
    fi
fi

if [ -n "$WHEEL_URL" ]; then
    INSTALL_SOURCE="$WHEEL_URL"
else
    printf "Warning: could not resolve wheel asset from GitHub Releases. Falling back to Git repository.\n" >&2
    if [ -n "$VERSION" ]; then
        INSTALL_SOURCE="git+${GIT_URL}@${VERSION}"
    else
        INSTALL_SOURCE="git+${GIT_URL}"
    fi
fi

# 3. Install quill (exposes both 'quill' and 'git-quill').
printf "Installing quill from: %s\n" "$INSTALL_SOURCE"
uv tool install --force --upgrade "$INSTALL_SOURCE"
uv tool update-shell >/dev/null 2>&1 || true

BIN_DIR="$(uv tool dir --bin 2>/dev/null || printf '%s/.local/bin' "$HOME")"
export PATH="${BIN_DIR}:${PATH}"

# 4. Verify installation.
INSTALLED_VERSION="$(quill --version)"
printf "Installed successfully: %s\n\n" "$INSTALLED_VERSION"
printf "Next steps:\n"
printf "  1. quill config        # Configure your OpenRouter API key and default model\n"
printf "  2. quill --help        # Explore available commands and flags\n"
printf "  3. git quill --check   # Preview changes safely without modifying Git\n"
