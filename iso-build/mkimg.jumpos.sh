profile_jumpos() {
	profile_standard
	title="JumpOS"
	desc="JumpOS v0.2 - AI-Assisted Safe OS Installer.
		Boots 100% into RAM with jumpos-ctl, jumpos-agent, jumpos-winjump, Wi-Fi tools, and UEFI/BIOS support."
	profile_abbrev="jumpos"
	arch="x86_64"
	output_format="iso"
	image_ext="iso"
	hostname="jumpos"
	apkovl="genapkovl-jumpos.sh"
	initfs_cmdline="modules=loop,squashfs,sd-mod,usb-storage quiet"
	kernel_cmdline=""
	syslinux_timeout="10"
	syslinux_prompt="1"
	apks="$apks
		alpine-base busybox chrony dhcpcd doas e2fsprogs dosfstools
		tzdata ca-certificates openssl curl bash tar libstdc++
		python3 util-linux lsblk sfdisk wipefs blkid findmnt partx
		grub grub-efi efibootmgr
		iw wpa_supplicant wireless-tools iproute2
		openssh
		debootstrap dpkg perl binutils gpgv zstd xz coreutils arch-install-scripts
		ntfs-3g-progs wimlib
		"
}
