#!/usr/bin/env bash
# build-in-docker.sh - Build JumpOS v0.1 custom hybrid BIOS+UEFI Alpine ISO + boot artifacts
set -euo pipefail

JUMPOS_SRC="${1:-/home/tungpc/jumpos-lab/src}"
ISO_BUILD_DIR="${2:-/home/tungpc/jumpos-lab/iso-build}"
OUT_DIR="${3:-/home/tungpc/jumpos-lab/releases/v0.1}"

mkdir -p "$OUT_DIR"

echo "=== Building jumpos-v0.1.iso inside alpine:3.25 container ==="
docker run --rm \
    -v "$JUMPOS_SRC:/work/src:ro" \
    -v "$ISO_BUILD_DIR:/work/iso-build:ro" \
    -v "$OUT_DIR:/out" \
    alpine:3.25 sh -eu -c '
echo "[1/5] Installing Alpine ISO build dependencies..."
apk add --no-cache \
    alpine-sdk alpine-conf build-base apk-tools openssl mkinitfs \
    xorriso squashfs-tools syslinux grub grub-efi mtools dosfstools \
    fakeroot git rsync >/dev/null

echo "[2/5] Setting up non-root builder user & ephemeral abuild signing key..."
adduser -D -G abuild builder
mkdir -p /home/builder/.abuild /tmp/iso-out
openssl genrsa -out /home/builder/.abuild/jumpos-build.rsa 2048 2>/dev/null
openssl rsa -in /home/builder/.abuild/jumpos-build.rsa -pubout -out /home/builder/.abuild/jumpos-build.rsa.pub 2>/dev/null
printf "PACKAGER_PRIVKEY=/home/builder/.abuild/jumpos-build.rsa\nPACKAGER_PUBKEY=/home/builder/.abuild/jumpos-build.rsa.pub\n" > /home/builder/.abuild/abuild.conf
cp -f /home/builder/.abuild/jumpos-build.rsa.pub /etc/apk/keys/
chown -R builder:abuild /home/builder/.abuild /tmp/iso-out
echo "Signing key: /home/builder/.abuild/jumpos-build.rsa.pub"

echo "[3/5] Fetching Alpine 3.25 aports/scripts..."
git clone --depth 1 --branch 3.25-stable --filter=blob:none --sparse \
    https://gitlab.alpinelinux.org/alpine/aports.git /tmp/aports >/dev/null 2>&1
cd /tmp/aports
git sparse-checkout set scripts >/dev/null

# Copy JumpOS profile & apkovl generator
cp /work/iso-build/mkimg.jumpos.sh scripts/mkimg.jumpos.sh
cp /work/iso-build/genapkovl-jumpos.sh scripts/genapkovl-jumpos.sh
cp /work/iso-build/jumpos-wifi-setup scripts/jumpos-wifi-setup
cp /work/iso-build/jumpos-menu scripts/jumpos-menu
chmod +x scripts/genapkovl-jumpos.sh scripts/jumpos-wifi-setup scripts/jumpos-menu
chown -R builder:abuild /tmp/aports

echo "[4/5] Running mkimage.sh --profile jumpos as builder..."
su -s /bin/sh builder -c "
    set -eu
    cd /tmp/aports
    export JUMPOS_SRC=/work/src
    export PACKAGER_PRIVKEY=/home/builder/.abuild/jumpos-build.rsa
    export PACKAGER_PUBKEY=/home/builder/.abuild/jumpos-build.rsa.pub
    export HOME=/home/builder
    sh scripts/mkimage.sh \
        --tag v3.25 \
        --hostkeys \
        --outdir /tmp/iso-out \
        --arch x86_64 \
        --repository https://dl-cdn.alpinelinux.org/alpine/v3.25/main \
        --repository https://dl-cdn.alpinelinux.org/alpine/v3.25/community \
        --profile jumpos
"

RAW_ISO="$(ls /tmp/iso-out/alpine-jumpos-*.iso | head -n 1)"
echo "Built raw ISO: $RAW_ISO"
cp "$RAW_ISO" /out/jumpos-v0.1.iso

echo "[5/5] Extracting Step 4 No-USB boot artifacts..."
rm -rf /out/boot /out/apks /out/jumpos.apkovl.tar.gz /out/BOOT-INFO.txt /out/SHA256SUMS
mkdir -p /out/boot
xorriso -osirrox on -indev /out/jumpos-v0.1.iso \
    -extract /boot/vmlinuz-lts /out/boot/vmlinuz-lts \
    -extract /boot/initramfs-lts /out/boot/initramfs-lts \
    -extract /boot/modloop-lts /out/boot/modloop-lts \
    -extract /jumpos.apkovl.tar.gz /out/jumpos.apkovl.tar.gz \
    -extract /apks /out/apks \
    -extract /boot/grub/grub.cfg /out/boot/grub.cfg \
    -extract /boot/syslinux/syslinux.cfg /out/boot/syslinux.cfg

# Also copy top-level convenience symlinks/files in /out/
cp /out/boot/vmlinuz-lts /out/vmlinuz-lts
cp /out/boot/initramfs-lts /out/initramfs-lts
cp /out/boot/modloop-lts /out/modloop-lts

cat > /out/BOOT-INFO.txt <<EOF
JumpOS v0.1 Release Artifacts (Alpine Linux 3.25 x86_64)
=========================================================
ISO (Hybrid BIOS + UEFI) : jumpos-v0.1.iso
Kernel                   : vmlinuz-lts (also boot/vmlinuz-lts)
Initramfs                : initramfs-lts (also boot/initramfs-lts)
Modules/Firmware SquashFS: modloop-lts (also boot/modloop-lts)
JumpOS Overlay           : jumpos.apkovl.tar.gz
Offline Package Repo     : apks/x86_64/

Recommended Kernel Cmdline (for Step 4 JumpOS.exe / GRUB):
  modules=loop,squashfs,sd-mod,usb-storage quiet

Notes:
  - Root runs 100% in RAM (tmpfs).
  - OpenRC service jumpos-ramcopy copies modloop-lts to RAM and unmounts /media/*.
  - Auto-login root on tty1, auto-DHCP via dhcpcd, Wi-Fi menu if offline, auto-launch jumpos-menu.
EOF

echo "=== ISO El Torito / Partition Inspection ==="
xorriso -indev /out/jumpos-v0.1.iso -report_el_torito plain -report_system_area plain 2>&1 || true

cd /out
sha256sum jumpos-v0.1.iso vmlinuz-lts initramfs-lts modloop-lts jumpos.apkovl.tar.gz > SHA256SUMS
chmod -R a+rX /out
ls -lh /out /out/boot
cat /out/SHA256SUMS
'
