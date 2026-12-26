#!/bin/sh -e
# genapkovl-jumpos.sh - Generate JumpOS custom Alpine apkovl overlay

HOSTNAME="$1"
if [ -z "$HOSTNAME" ]; then
	echo "usage: $0 hostname"
	exit 1
fi

SCRIPTDIR="$(cd "$(dirname "$0")" && pwd)"
JUMPOS_SRC="${JUMPOS_SRC:-/work/src}"

cleanup() {
	rm -rf "$tmp"
}

makefile() {
	OWNER="$1"
	PERMS="$2"
	FILENAME="$3"
	mkdir -p "$(dirname "$FILENAME")"
	cat > "$FILENAME"
	chown "$OWNER" "$FILENAME"
	chmod "$PERMS" "$FILENAME"
}

rc_add() {
	mkdir -p "$tmp/etc/runlevels/$2"
	ln -sf "/etc/init.d/$1" "$tmp/etc/runlevels/$2/$1"
}

tmp="$(mktemp -d)"
trap cleanup EXIT

# Basic system identity
makefile root:root 0644 "$tmp/etc/hostname" <<EOF
$HOSTNAME
EOF

makefile root:root 0644 "$tmp/etc/hosts" <<EOF
127.0.0.1	localhost $HOSTNAME
::1		localhost
EOF

# Loopback only in /etc/network/interfaces; dhcpcd auto-configures ALL real NICs
makefile root:root 0644 "$tmp/etc/network/interfaces" <<EOF
auto lo
iface lo inet loopback
EOF

# Keep DHCP client fast and quiet
makefile root:root 0644 "$tmp/etc/dhcpcd.conf" <<EOF
hostname
clientid
persistent
option rapid_commit
option domain_name_servers, domain_name, domain_search, host_name
option classless_static_routes
option interface_mtu
require dhcp_server_identifier
slaac private
nohook lookup-hostname
timeout 10
EOF

# Online repos configured for optional OpenCode/apk usage after boot
makefile root:root 0644 "$tmp/etc/apk/repositories" <<EOF
https://dl-cdn.alpinelinux.org/alpine/v3.25/main
https://dl-cdn.alpinelinux.org/alpine/v3.25/community
EOF

# Embedded JumpOS world packages (installed offline from ISO /apks into RAM!)
makefile root:root 0644 "$tmp/etc/apk/world" <<EOF
alpine-base
arch-install-scripts
bash
binutils
blkid
busybox
ca-certificates
chrony
coreutils
curl
debootstrap
dhcpcd
doas
dosfstools
dpkg
e2fsprogs
efibootmgr
findmnt
gpgv
grub
grub-efi
iproute2
iw
libstdc++
lsblk
ntfs-3g-progs
openssh
openssl
partx
perl
python3
sfdisk
tar
tzdata
util-linux
wimlib
wipefs
wireless-tools
wpa_supplicant
xz
zstd
EOF

# Auto-login root on tty1 (keep tty2-6 normal)
makefile root:root 0644 "$tmp/etc/inittab" <<EOF
::sysinit:/sbin/openrc sysinit
::sysinit:/sbin/openrc boot
::wait:/sbin/openrc default

tty1::respawn:/sbin/agetty --autologin root --noclear tty1 38400 linux
tty2::respawn:/sbin/getty 38400 tty2
tty3::respawn:/sbin/getty 38400 tty3
tty4::respawn:/sbin/getty 38400 tty4
tty5::respawn:/sbin/getty 38400 tty5
tty6::respawn:/sbin/getty 38400 tty6

::ctrlaltdel:/sbin/reboot
::shutdown:/sbin/openrc shutdown
EOF

# OpenRC service: copy modloop into RAM and detach live boot medium
makefile root:root 0755 "$tmp/etc/init.d/jumpos-ramcopy" <<'EOF'
#!/sbin/openrc-run

description="Copy Alpine modloop into RAM and unmount boot medium (100% RAM mode)"

depend() {
	after modloop
	before hwdrivers modules hwclock localmount
	keyword -vserver -lxc
}

find_modloop_backing() {
	local dev
	dev="$(awk '$2 == "/.modloop" {print $1; exit}' /proc/mounts)"
	[ -n "$dev" ] || return 1
	cat "/sys/block/${dev#/dev/}/loop/backing_file" 2>/dev/null
}

start() {
	local backing mnt size_kb avail_kb ram_img="/lib/.modloop-ram.squashfs"
	backing="$(find_modloop_backing || true)"
	if [ -z "$backing" ] || [ ! -f "$backing" ]; then
		return 0
	fi
	case "$backing" in
		/media/*) ;;
		*) return 0 ;;
	esac

	mnt="$(echo "$backing" | cut -d/ -f1-3)"
	size_kb="$(du -k "$backing" | awk '{print $1}')"
	avail_kb="$(df -k /lib | awk 'NR==2 {print $4}')"

	if [ "${avail_kb:-0}" -lt $((size_kb + 196608)) ]; then
		ewarn "JumpOS: RAM tmpfs tight (${avail_kb}K free, modloop ${size_kb}K); keeping media mounted."
		return 0
	fi

	ebegin "Copying JumpOS modloop (${size_kb}K) into RAM"
	cp "$backing" "$ram_img" || { rm -f "$ram_img"; eend 1; return 0; }
	eend 0

	ebegin "Switching /.modloop to RAM copy"
	umount -d /.modloop || { eend 1; return 0; }
	mount -o loop,ro "$ram_img" /.modloop || {
		mount -o loop,ro "$backing" /.modloop || true
		rm -f "$ram_img"
		eend 1
		return 0
	}
	eend 0

	# Detach live boot medium so USB can be unplugged or disks can be wiped freely
	sync
	if umount "$mnt" 2>/dev/null; then
		einfo "JumpOS: 100% RAM mode active (unmounted $mnt)."
		printf "ram_copy=true\nbacking=%s\nunmounted=%s\nsize_kb=%s\n" "$backing" "$mnt" "$size_kb" > /run/jumpos-ram-mode
	else
		ewarn "JumpOS: modloop moved to RAM, but $mnt is still busy."
		printf "ram_copy=true\nbacking=%s\nunmounted=busy:%s\nsize_kb=%s\n" "$backing" "$mnt" "$size_kb" > /run/jumpos-ram-mode
	fi
	return 0
}
EOF

# Install JumpOS payload files into apkovl
mkdir -p "$tmp/opt/jumpos/bin" "$tmp/usr/local/bin" "$tmp/root"
cp "$JUMPOS_SRC/bin/jumpos-ctl" "$tmp/opt/jumpos/bin/jumpos-ctl"
cp "$JUMPOS_SRC/bin/jumpos-agent.py" "$tmp/opt/jumpos/bin/jumpos-agent.py"
cp "$JUMPOS_SRC/bin/jumpos-winjump" "$tmp/opt/jumpos/bin/jumpos-winjump"
cp "$JUMPOS_SRC/PROMPT.md" "$tmp/opt/jumpos/PROMPT.md"
chown root:root "$tmp/opt/jumpos/bin/jumpos-ctl" "$tmp/opt/jumpos/bin/jumpos-agent.py" "$tmp/opt/jumpos/bin/jumpos-winjump" "$tmp/opt/jumpos/PROMPT.md"
chmod 0755 "$tmp/opt/jumpos/bin/jumpos-ctl" "$tmp/opt/jumpos/bin/jumpos-agent.py" "$tmp/opt/jumpos/bin/jumpos-winjump"
chmod 0644 "$tmp/opt/jumpos/PROMPT.md"

ln -sf /opt/jumpos/bin/jumpos-ctl "$tmp/usr/local/bin/jumpos-ctl"
ln -sf /opt/jumpos/bin/jumpos-agent.py "$tmp/usr/local/bin/jumpos-agent"
ln -sf /opt/jumpos/bin/jumpos-winjump "$tmp/usr/local/bin/jumpos-winjump"

cp "$SCRIPTDIR/jumpos-wifi-setup" "$tmp/usr/local/bin/jumpos-wifi-setup"
cp "$SCRIPTDIR/jumpos-menu" "$tmp/usr/local/bin/jumpos-menu"
chown root:root "$tmp/usr/local/bin/jumpos-wifi-setup" "$tmp/usr/local/bin/jumpos-menu"
chmod 0755 "$tmp/usr/local/bin/jumpos-wifi-setup" "$tmp/usr/local/bin/jumpos-menu"

# Auto-launch JumpOS menu on tty1 login only (once per boot)
makefile root:root 0644 "$tmp/root/.profile" <<'EOF'
if [ "$(tty 2>/dev/null)" = "/dev/tty1" ] && [ ! -f /run/jumpos-menu-shown ]; then
    touch /run/jumpos-menu-shown
    /usr/local/bin/jumpos-menu --auto
fi
EOF

# Also include host build signing pubkeys (if provided) so offline APKINDEX/modloop verify cleanly
if [ -d /etc/apk/keys ]; then
	mkdir -p "$tmp/etc/apk/keys"
	cp -f /etc/apk/keys/*.pub "$tmp/etc/apk/keys/" 2>/dev/null || true
fi

# OpenRC runlevels
rc_add devfs sysinit
rc_add dmesg sysinit
rc_add mdev sysinit
rc_add modloop sysinit
rc_add jumpos-ramcopy sysinit
rc_add hwdrivers sysinit

rc_add hwclock boot
rc_add modules boot
rc_add sysctl boot
rc_add hostname boot
rc_add bootmisc boot
rc_add syslog boot
rc_add networking boot
rc_add dhcpcd boot

rc_add mount-ro shutdown
rc_add killprocs shutdown
rc_add savecache shutdown

tar -c -C "$tmp" etc opt usr root | gzip -9n > "${HOSTNAME}.apkovl.tar.gz"
