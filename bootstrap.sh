#!/bin/sh
# JumpOS Bootstrap Script (Alpine Linux RAM live environment)
set -eu

JUMPOS_SERVER="${JUMPOS_SERVER:-http://192.168.122.1:8000}"
JUMPOS_DIR="/opt/jumpos"
JUMPOS_AGENT_MODE="${JUMPOS_AGENT_MODE:-}"   # agent | opencode | none
JUMPOS_NO_AGENT="${JUMPOS_NO_AGENT:-0}"
OPENCODE_DEFAULT_MODEL="${OPENCODE_DEFAULT_MODEL:-opencode/deepseek-v4.1-flash-free}"

echo "==========================================="
echo "  JumpOS v0.1 - RAM Bootstrap Technician"
echo "==========================================="

if [ "$(id -u)" -ne 0 ]; then
    echo "ERROR: Please run as root."
    exit 1
fi

echo "[1/5] Checking internet & lab server..."
if ! ping -c 1 -W 2 192.168.122.1 >/dev/null 2>&1 && ! ping -c 1 -W 2 1.1.1.1 >/dev/null 2>&1; then
    echo "Network appears offline. Run: setup-interfaces -a -r"
    exit 1
fi

echo "[2/5] Enabling Alpine main + community repos & installing installer deps..."
ALPINE_VER="$(cut -d. -f1-2 /etc/alpine-release 2>/dev/null || echo latest-stable)"
if [ "$ALPINE_VER" != "latest-stable" ]; then
    REPO_BASE="https://dl-cdn.alpinelinux.org/alpine/v${ALPINE_VER}"
else
    REPO_BASE="https://dl-cdn.alpinelinux.org/alpine/latest-stable"
fi
touch /etc/apk/repositories
if ! grep -qE "^https?://.*/main/?$" /etc/apk/repositories 2>/dev/null; then
    echo "${REPO_BASE}/main" >> /etc/apk/repositories
fi
if ! grep -qE "^https?://.*/community/?$" /etc/apk/repositories 2>/dev/null; then
    echo "${REPO_BASE}/community" >> /etc/apk/repositories
fi
apk update >/dev/null
apk add --no-cache \
    python3 curl bash ca-certificates \
    util-linux lsblk sfdisk wipefs \
    e2fsprogs dosfstools blkid grub grub-efi efibootmgr >/dev/null

echo "[3/5] Fetching jumpos-ctl, jumpos-agent & PROMPT.md from ${JUMPOS_SERVER}..."
mkdir -p "${JUMPOS_DIR}/bin"
curl -fsSL "${JUMPOS_SERVER}/bin/jumpos-ctl" -o "${JUMPOS_DIR}/bin/jumpos-ctl"
curl -fsSL "${JUMPOS_SERVER}/bin/jumpos-agent.py" -o "${JUMPOS_DIR}/bin/jumpos-agent.py"
curl -fsSL "${JUMPOS_SERVER}/PROMPT.md" -o "${JUMPOS_DIR}/PROMPT.md"
chmod +x "${JUMPOS_DIR}/bin/jumpos-ctl" "${JUMPOS_DIR}/bin/jumpos-agent.py"
ln -sf "${JUMPOS_DIR}/bin/jumpos-ctl" /usr/local/bin/jumpos-ctl
ln -sf "${JUMPOS_DIR}/bin/jumpos-agent.py" /usr/local/bin/jumpos-agent

echo "[4/5] System summary:"
jumpos-ctl sysinfo
echo "--- Disks ---"
jumpos-ctl list-disks

launch_opencode_free() {
    echo ""
    echo "[OpenCode] Installing OpenCode (native musl, ~260 MiB tmpfs + ~320 MiB RAM)..."
    apk add --no-cache tar libstdc++ >/dev/null
    curl -fsSL https://opencode.ai/install | bash
    export PATH="/root/.opencode/bin:${PATH}"
    mkdir -p /root/.config/opencode
    cp "${JUMPOS_DIR}/PROMPT.md" /root/.config/opencode/AGENTS.md
    cp "${JUMPOS_DIR}/PROMPT.md" "${JUMPOS_DIR}/AGENTS.md"
    echo "[OpenCode] Loaded PROMPT.md -> AGENTS.md."
    echo "[OpenCode] Note: OpenCode exposes a general bash tool. Prefer jumpos-agent for strict tool sandboxing."
    cd "${JUMPOS_DIR}"
    exec /root/.opencode/bin/opencode --prompt "Hello! Please inspect this system and list available disks using jumpos-ctl, then ask me which disk I want to install Alpine Linux onto." -m "${OPENCODE_DEFAULT_MODEL}"
}

echo ""
echo "[5/5] AI Technician setup:"
echo "==========================================="
echo "  JumpOS ready!"
echo "  - Safe tool : jumpos-ctl"
echo "  - Light AI  : jumpos-agent  (Python stdlib, ~23 KB, strict tool allowlist)"
echo "  - AI rules  : ${JUMPOS_DIR}/PROMPT.md"
echo "==========================================="

if [ "${JUMPOS_NO_AGENT}" = "1" ] || [ "${JUMPOS_AGENT_MODE}" = "none" ]; then
    echo "Skipping AI auto-launch (JUMPOS_NO_AGENT=1 / JUMPOS_AGENT_MODE=none)."
    echo "Run anytime: jumpos-agent"
    exit 0
fi

CHOICE=""
if [ "${JUMPOS_AGENT_MODE}" = "agent" ]; then
    CHOICE="1"
elif [ "${JUMPOS_AGENT_MODE}" = "opencode" ]; then
    CHOICE="2"
elif [ -t 0 ]; then
    echo ""
    echo "Select AI Technician mode:"
    echo "  [1] jumpos-agent  (Recommended: lightweight, OpenRouter/DeepSeek/NVIDIA/OpenAI/Custom)"
    echo "  [2] OpenCode Free (No API key needed, native musl, ~260 MiB RAM/tmpfs)"
    echo "  [3] Drop to shell (use jumpos-ctl manually or run 'jumpos-agent' later)"
    printf "Choice [1-3] (default 1): "
    read -r CHOICE || CHOICE="3"
    CHOICE="${CHOICE:-1}"
else
    echo "Non-interactive stdin detected; skipping agent auto-launch."
    echo "Run 'jumpos-agent' anytime to start chatting with the AI technician."
    exit 0
fi

case "${CHOICE}" in
    1)
        exec jumpos-agent
        ;;
    2)
        launch_opencode_free
        ;;
    *)
        echo "Exited to shell. Run 'jumpos-agent' anytime to begin."
        exit 0
        ;;
esac
