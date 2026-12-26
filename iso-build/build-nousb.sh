#!/usr/bin/env bash
# build-nousb.sh - Generate No-USB artifacts (initramfs-nousb-lts, grubx64.efi, jumpos-nousb.apkovl.tar.gz, apks.tar.gz)
set -euo pipefail

JUMPOS_SRC="${1:-/home/tungpc/jumpos-lab/src}"
ISO_BUILD_DIR="${2:-/home/tungpc/jumpos-lab/iso-build}"
OUT_DIR="${3:-/home/tungpc/jumpos-lab/releases/v0.2}"
ISO_NAME="${4:-jumpos-v0.2.iso}"

echo "=== Building No-USB artifacts in $OUT_DIR (ISO=${ISO_NAME}) ==="
docker run --rm \
    -e ISO_NAME="$ISO_NAME" \
    -v "$JUMPOS_SRC:/work/src:ro" \
    -v "$ISO_BUILD_DIR:/work/iso-build:ro" \
    -v "$OUT_DIR:/out" \
    alpine:3.25 sh -eu -c '
apk add --no-cache cpio gzip zstd xz file kmod grub grub-efi fakeroot openssl python3 >/dev/null

echo "[1/4] Unpacking /out/initramfs-lts..."
rm -rf /tmp/initrd /tmp/kmods /tmp/apkovl_work
mkdir -p /tmp/initrd /tmp/kmods /tmp/apkovl_work
echo "initramfs-lts type: $(file -b /out/initramfs-lts)"
(
    cd /tmp/initrd
    if file -b /out/initramfs-lts | grep -qi zstd; then
        zstd -dc /out/initramfs-lts | cpio -idm --quiet
    elif file -b /out/initramfs-lts | grep -qi xz; then
        xz -dc /out/initramfs-lts | cpio -idm --quiet
    else
        gzip -dc /out/initramfs-lts | cpio -idm --quiet
    fi
)
KVER="$(ls /tmp/initrd/lib/modules | head -n 1)"
echo "Kernel modules dir inside initrd: $KVER"

echo "[2/4] Injecting ntfs3 + NLS kernel modules into initramfs..."
apk update >/dev/null
apk fetch --stdout linux-lts | tar -C /tmp/kmods -xz \
    "lib/modules/$KVER/kernel/fs/ntfs3" \
    "lib/modules/$KVER/kernel/fs/nls/nls_utf8.ko.gz" \
    "lib/modules/$KVER/kernel/fs/nls/nls_cp437.ko.gz" \
    "lib/modules/$KVER/kernel/fs/nls/nls_ascii.ko.gz"
cp -a "/tmp/kmods/lib/modules/$KVER/kernel/fs/ntfs3" "/tmp/initrd/lib/modules/$KVER/kernel/fs/"
mkdir -p "/tmp/initrd/lib/modules/$KVER/kernel/fs/nls"
cp -a "/tmp/kmods/lib/modules/$KVER/kernel/fs/nls/"*.ko.gz "/tmp/initrd/lib/modules/$KVER/kernel/fs/nls/"
depmod -b /tmp/initrd "$KVER"

echo "[3/4] Adding NTFS /JumpOS/ discovery hook to /init..."
python3 - << "PY"
from pathlib import Path

p = Path("/tmp/initrd/init")
src = p.read_text(encoding="utf-8")
marker = "# locate boot media and mount it"
if marker not in src:
    raise RuntimeError("Marker not found in initramfs /init")

old_nlplug = """# locate boot media and mount it
ebegin "Mounting boot media"
# shellcheck disable=SC2086
$MOCK nlplug-findfs $cryptopts -p /sbin/mdev ${KOPT_debug_init:+-d} \\
	${KOPT_usbdelay:+-t $((KOPT_usbdelay*1000))} \\
	${KOPT_uevent_buf_size:+-U $KOPT_uevent_buf_size} \\
	$repoopts -a "$ROOT"/tmp/apkovls
eend $?"""

if old_nlplug not in src:
    raise RuntimeError("nlplug-findfs block not found in initramfs /init")

replacement = """# locate boot media and mount it (JumpOS No-USB falls through to NTFS hook)
ebegin "Mounting boot media"
if grep -qw "jumpos_nousb=1" "$ROOT"/proc/cmdline 2>/dev/null; then
	# Let nlplug-findfs load storage/NIC drivers without aborting if .boot_repository is inside NTFS /JumpOS/
	# shellcheck disable=SC2086
	$MOCK nlplug-findfs $cryptopts -p /sbin/mdev ${KOPT_debug_init:+-d} \\
		${KOPT_usbdelay:+-t $((KOPT_usbdelay*1000))} \\
		${KOPT_uevent_buf_size:+-U $KOPT_uevent_buf_size} \\
		$repoopts -a "$ROOT"/tmp/apkovls >/dev/null 2>&1 || true
	$MOCK modprobe -q nls_utf8 2>/dev/null || true
	$MOCK modprobe -q nls_cp437 2>/dev/null || true
	$MOCK modprobe -q nls_ascii 2>/dev/null || true
	$MOCK modprobe -q ntfs3 2>/dev/null || true
	mkdir -p "$ROOT"/media/jumpos-win
	_found_win=""
	_win_uuid=""
	for _opt in $(cat "$ROOT"/proc/cmdline 2>/dev/null); do
		case "$_opt" in
			jumpos_win_uuid=*) _win_uuid="${_opt#jumpos_win_uuid=}" ;;
		esac
	done
	for _try in 1 2 3 4 5; do
		_candidates=""
		if [ -n "$_win_uuid" ]; then
			_by_uuid="$(findfs "UUID=$_win_uuid" 2>/dev/null || true)"
			[ -n "$_by_uuid" ] && _candidates="$_by_uuid"
		fi
		for _dev in $(blkid 2>/dev/null | grep -i ntfs | cut -d: -f1); do
			case " $_candidates " in
				*" $_dev "*) ;;
				*) _candidates="$_candidates $_dev" ;;
			esac
		done
		for _dev in $_candidates; do
			[ -b "$_dev" ] || continue
			if $MOCK mount -t ntfs3 -o ro "$_dev" "$ROOT"/media/jumpos-win 2>/dev/null; then
				if [ -f "$ROOT"/media/jumpos-win/JumpOS/modloop-lts ]; then
					_found_win="$_dev"
					echo "$_dev" > "$ROOT"/tmp/jumpos-win-dev
					break
				fi
				$MOCK umount "$ROOT"/media/jumpos-win 2>/dev/null || true
			fi
		done
		[ -n "$_found_win" ] && break
		sleep 1
	done
	if [ -n "$_found_win" ]; then
		if [ -f "$ROOT"/media/jumpos-win/JumpOS/jumpos.apkovl.tar.gz ] && [ -z "$KOPT_apkovl" ]; then
			echo "$ROOT/media/jumpos-win/JumpOS/jumpos.apkovl.tar.gz" > "$ROOT"/tmp/apkovls
		fi
		# Zero-touch Wi-Fi Handoff: copy temporary PBKDF2-derived wpa_supplicant conf into RAM before C: is unmounted
		if [ -f "$ROOT"/media/jumpos-win/JumpOS/wifi.conf ]; then
			mkdir -p "$ROOT"/etc
			cp "$ROOT"/media/jumpos-win/JumpOS/wifi.conf "$ROOT"/etc/jumpos-wifi.conf 2>/dev/null || true
			chmod 600 "$ROOT"/etc/jumpos-wifi.conf 2>/dev/null || true
		fi
		eend 0
	else
		eend 1 "Could not find /JumpOS/modloop-lts on any NTFS partition"
	fi
else
	# shellcheck disable=SC2086
	$MOCK nlplug-findfs $cryptopts -p /sbin/mdev ${KOPT_debug_init:+-d} \\
		${KOPT_usbdelay:+-t $((KOPT_usbdelay*1000))} \\
		${KOPT_uevent_buf_size:+-U $KOPT_uevent_buf_size} \\
		$repoopts -a "$ROOT"/tmp/apkovls
	eend $?
fi"""

src = src.replace(old_nlplug, replacement, 1)
p.write_text(src, encoding="utf-8")
PY
sh -n /tmp/initrd/init

echo "Repacking /out/initramfs-nousb-lts..."
(cd /tmp/initrd && find . -print0 | cpio --null -o -H newc --quiet | gzip -9) > /out/initramfs-nousb-lts

echo "[4/4] Building standalone /out/grubx64.efi & updated /out/jumpos-nousb.apkovl.tar.gz..."
cat > /tmp/grub-early.cfg << "EOF"
search --no-floppy --set=root --file /EFI/JumpOS/grub.cfg
set prefix=($root)/EFI/JumpOS
configfile ($root)/EFI/JumpOS/grub.cfg
EOF
grub-mkimage \
    --config=/tmp/grub-early.cfg \
    --directory=/usr/lib/grub/x86_64-efi \
    --prefix=/EFI/JumpOS \
    --output=/out/grubx64.efi \
    --format=x86_64-efi \
    --compression=xz \
    all_video disk part_gpt part_msdos linux normal configfile search search_label search_fs_uuid search_fs_file efi_gop fat ntfs iso9660 cat echo ls test true help gzio

# Rebuild jumpos-nousb.apkovl.tar.gz with latest JumpOS scripts, PROMPT.md, and menu
mkdir -p /tmp/orig_ovl
tar -xzf /out/jumpos.apkovl.tar.gz -C /tmp/orig_ovl
cp /work/src/bin/jumpos-ctl /tmp/orig_ovl/opt/jumpos/bin/jumpos-ctl
cp /work/src/bin/jumpos-agent.py /tmp/orig_ovl/opt/jumpos/bin/jumpos-agent.py
cp /work/src/bin/jumpos-winjump /tmp/orig_ovl/opt/jumpos/bin/jumpos-winjump
cp /work/src/PROMPT.md /tmp/orig_ovl/opt/jumpos/PROMPT.md
cp /work/iso-build/jumpos-menu /tmp/orig_ovl/usr/local/bin/jumpos-menu
cp /work/iso-build/jumpos-wifi-setup /tmp/orig_ovl/usr/local/bin/jumpos-wifi-setup
ln -sf /opt/jumpos/bin/jumpos-winjump /tmp/orig_ovl/usr/local/bin/jumpos-winjump
chmod 0755 \
    /tmp/orig_ovl/opt/jumpos/bin/jumpos-ctl \
    /tmp/orig_ovl/opt/jumpos/bin/jumpos-agent.py \
    /tmp/orig_ovl/opt/jumpos/bin/jumpos-winjump \
    /tmp/orig_ovl/usr/local/bin/jumpos-menu \
    /tmp/orig_ovl/usr/local/bin/jumpos-wifi-setup
chmod 0644 /tmp/orig_ovl/opt/jumpos/PROMPT.md
tar -c -C /tmp/orig_ovl etc opt usr root | gzip -9n > /out/jumpos-nousb.apkovl.tar.gz

# Make sure permissions are readable by HTTP server
chmod 644 /out/initramfs-nousb-lts /out/grubx64.efi /out/jumpos-nousb.apkovl.tar.gz

# Pack flat apks.tar.gz for GitHub Releases alongside directory-listed apks/
if [ -d /out/apks ]; then
    tar -czf /out/apks.tar.gz -C /out apks
    chmod 644 /out/apks.tar.gz
fi

# Update SHA256SUMS (regenerate cleanly for ISO_NAME)
cd /out
SUM_FILES="${ISO_NAME} vmlinuz-lts initramfs-lts initramfs-nousb-lts modloop-lts grubx64.efi jumpos.apkovl.tar.gz jumpos-nousb.apkovl.tar.gz"
[ -f apks.tar.gz ] && SUM_FILES="$SUM_FILES apks.tar.gz"
sha256sum $SUM_FILES > SHA256SUMS
ls -lh /out/vmlinuz-lts /out/initramfs-nousb-lts /out/grubx64.efi /out/modloop-lts /out/jumpos-nousb.apkovl.tar.gz
[ -f /out/apks.tar.gz ] && ls -lh /out/apks.tar.gz
cat /out/SHA256SUMS
'

# Expose releases/ under HTTP lab server src/releases symlink
ln -sfn /home/tungpc/jumpos-lab/releases /home/tungpc/jumpos-lab/src/releases
echo "=== HTTP CHECK ==="
for f in vmlinuz-lts initramfs-nousb-lts grubx64.efi modloop-lts jumpos-nousb.apkovl.tar.gz SHA256SUMS; do
    curl -s -o /dev/null -w "http://192.168.122.1:8000/releases/v0.1/$f => HTTP %{http_code}\n" "http://192.168.122.1:8000/releases/v0.1/$f"
done
