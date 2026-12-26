#!/usr/bin/env python3
"""
JumpOS.exe (No-USB Windows Boot Launcher) - v0.1

Downloads JumpOS v0.1 boot artifacts (or reads --local-dir), performs strict
UEFI / Secure Boot / BitLocker / disk-space safety checks, disables Windows
Fast Startup & Hibernation (`powercfg /h off`), places only ~38 MiB on the
Windows EFI System Partition (`\\EFI\\JumpOS\\`), places `modloop-lts` +
`apkovl` + offline `apks/` in `C:\\JumpOS\\`, and schedules a ONE-TIME UEFI
boot via `bcdedit /set {fwbootmgr} bootsequence {id}`.
"""

from __future__ import annotations

import argparse
import ctypes
import hashlib
import html.parser
import os
import re
import shutil
import string
import subprocess
import sys
import tarfile
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional, Tuple

VERSION = "0.2.0"
DEFAULT_SERVER = "https://github.com/CodeToiLam/JumpOS/releases/latest/download"
EFI_REL_DIR = Path("EFI") / "JumpOS"
WIN_STAGE_DIR = Path("C:\\JumpOS")
WIFI_HANDOFF_FILE = WIN_STAGE_DIR / "wifi.conf"
BCD_STATE_FILE = WIN_STAGE_DIR / ".bcd-entry-id"
MIN_ESP_FREE_BYTES = 50 * 1024 * 1024   # 50 MiB (payload ~38 MiB)
MIN_C_FREE_BYTES = 600 * 1024 * 1024    # 600 MiB (payload ~361 MiB)


class _HrefParser(html.parser.HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.links: List[str] = []

    def handle_starttag(self, tag: str, attrs: List[Tuple[str, Optional[str]]]) -> None:
        if tag.lower() != "a":
            return
        for k, v in attrs:
            if k.lower() == "href" and v:
                self.links.append(v)


def parse_apk_links(html_text: str) -> List[str]:
    """Parse Python http.server directory listing HTML for APKINDEX.tar.gz and *.apk."""
    parser = _HrefParser()
    parser.feed(html_text)
    out: List[str] = []
    seen = set()
    for href in parser.links:
        name = urllib.parse.unquote(href.split("?", 1)[0].split("#", 1)[0]).strip()
        if name in ("", "../", "./") or "/" in name:
            continue
        if name == "APKINDEX.tar.gz" or name.endswith(".apk"):
            if name not in seen:
                seen.add(name)
                out.append(name)
    return out


def parse_sha256sums(text: str) -> Dict[str, str]:
    sums: Dict[str, str] = {}
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        m = re.match(r"^([0-9a-fA-F]{64})\s+\*?(.+)$", line)
        if m:
            sums[m.group(2).strip()] = m.group(1).lower()
    return sums


def parse_bcd_guid(output: str) -> Optional[str]:
    m = re.search(r"(\{[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}\})", output)
    return m.group(1) if m else None


def parse_bitlocker_status(output: str) -> Tuple[bool, str]:
    """Return (is_protected_or_encrypted, detail)."""
    lower = output.lower()
    if "protection on" in lower:
        return True, "ON (Protection On)"
    if "fully encrypted" in lower or "encryption in progress" in lower or "used space only encrypted" in lower:
        if "protection off" in lower:
            return True, "Encrypted (Protection Off - decrypt C: before booting JumpOS)"
        return True, "Encrypted (BitLocker active)"
    if "fully decrypted" in lower and "protection off" in lower:
        return False, "OFF (Fully Decrypted / Protection Off)"
    if "access denied" in lower or "error" in lower:
        return False, "Unavailable (requires Administrator, or BitLocker not supported on this edition)"
    return False, "Not detected"


def parse_secure_boot_output(output: str) -> Optional[bool]:
    s = output.strip().lower()
    if s in ("true", "1"):
        return True
    if s in ("false", "0"):
        return False
    return None


def parse_connected_wifi_ssid(interfaces_output: str) -> Optional[str]:
    """Parse active connected Wi-Fi SSID from `netsh wlan show interfaces`."""
    in_connected = False
    for raw in interfaces_output.splitlines():
        line = raw.strip()
        if re.match(r"^State\s*:\s*connected\b", line, re.IGNORECASE):
            in_connected = True
            continue
        if in_connected:
            m = re.match(r"^SSID\s*:\s*(.+)$", line, re.IGNORECASE)
            if m:
                ssid = m.group(1).strip()
                if ssid and not any(ch in ssid for ch in ("\r", "\n", "\x00")):
                    return ssid
            if re.match(r"^State\s*:", line, re.IGNORECASE):
                in_connected = False
    return None


def parse_wifi_profile_key(profile_output: str) -> Tuple[Optional[str], bool]:
    """Parse (psk_or_none, supported) from `netsh wlan show profile name=... key=clear`."""
    auth = ""
    key: Optional[str] = None
    for raw in profile_output.splitlines():
        line = raw.strip()
        m_auth = re.match(r"^Authentication\s*:\s*(.+)$", line, re.IGNORECASE)
        if m_auth:
            auth = m_auth.group(1).strip().lower()
            continue
        m_key = re.match(r"^Key Content\s*:\s*(.*)$", line, re.IGNORECASE)
        if m_key:
            key = m_key.group(1)
    if "enterprise" in auth or "802.1x" in auth:
        return None, False
    if auth == "open" and not key:
        return None, True
    if key:
        return key, True
    return None, False


def build_wpa_supplicant_conf(ssid: str, psk: Optional[str]) -> str:
    """Build wpa_supplicant.conf using PBKDF2-derived hex PSK (never plaintext password)."""
    if not ssid or any(ch in ssid for ch in ("\r", "\n", "\x00")):
        raise ValueError("Invalid Wi-Fi SSID.")
    ssid_esc = ssid.replace("\\", "\\\\").replace('"', '\\"')
    lines = [
        "ctrl_interface=/run/wpa_supplicant",
        "update_config=0",
        "network={",
        f'    ssid="{ssid_esc}"',
    ]
    if psk is None:
        lines.append("    key_mgmt=NONE")
    else:
        if any(ch in psk for ch in ("\r", "\n", "\x00")) or not (8 <= len(psk) <= 63):
            raise ValueError("Invalid Wi-Fi passphrase length for WPA-PSK (must be 8-63 chars).")
        derived_hex = hashlib.pbkdf2_hmac(
            "sha1", psk.encode("utf-8"), ssid.encode("utf-8"), 4096, 32
        ).hex()
        lines.append(f"    psk={derived_hex}")
    lines.append("}")
    return "\n".join(lines) + "\n"


def stage_wifi_handoff(stage_dir: Path, disabled: bool = False) -> Tuple[bool, str]:
    """Export currently connected Wi-Fi credentials as PBKDF2-derived wpa_supplicant config.

    Never prints or logs the plaintext Wi-Fi passphrase.
    """
    if disabled:
        return False, "Skipped (--no-wifi-handoff)."
    if os.name != "nt":
        return False, "Skipped (non-Windows host)."
    r_if = run_cmd(["netsh", "wlan", "show", "interfaces"])
    if r_if.returncode != 0:
        return False, "No Wi-Fi adapter/service detected."
    ssid = parse_connected_wifi_ssid(r_if.stdout or "")
    if not ssid:
        return False, "No active Wi-Fi connection detected (Ethernet or offline)."
    r_prof = run_cmd(["netsh", "wlan", "show", "profile", f"name={ssid}", "key=clear"])
    if r_prof.returncode != 0:
        return False, f"Could not read Wi-Fi profile for '{ssid}'."
    psk, supported = parse_wifi_profile_key(r_prof.stdout or "")
    if not supported:
        return False, f"Wi-Fi '{ssid}' uses unsupported auth (e.g. WPA-Enterprise / 802.1X) or unavailable key."
    try:
        conf = build_wpa_supplicant_conf(ssid, psk)
    except ValueError as exc:
        return False, f"Skipped Wi-Fi handoff for '{ssid}': {exc}"
    stage_dir.mkdir(parents=True, exist_ok=True)
    out = stage_dir / "wifi.conf"
    out.write_text(conf, encoding="utf-8")
    return True, f"Staged PBKDF2 Wi-Fi handoff for '{ssid}' -> {out} (no plaintext password saved)."


def generate_grub_cfg(ntfs_uuid: str = "") -> str:
    uuid_arg = f"jumpos_win_uuid={ntfs_uuid} " if ntfs_uuid else ""
    cmdline = (
        f"modules=loop,squashfs,ntfs3,sd-mod,usb-storage,nvme,virtio_blk "
        f"modloop=JumpOS/modloop-lts modloop_verify=no "
        f"jumpos_nousb=1 {uuid_arg}quiet"
    )
    return (
        "set timeout=2\n"
        "set default=0\n\n"
        'menuentry "JumpOS v0.1 (Live RAM - No-USB)" {\n'
        f"    linux /EFI/JumpOS/vmlinuz-lts {cmdline}\n"
        "    initrd /EFI/JumpOS/initramfs-lts\n"
        "}\n"
    )


def human_bytes(num: int) -> str:
    val = float(num)
    for unit in ("B", "KiB", "MiB", "GiB", "TiB"):
        if val < 1024.0 or unit == "TiB":
            return f"{val:.1f} {unit}"
        val /= 1024.0
    return f"{num} B"


def run_cmd(cmd: List[str], check: bool = False) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, check=check)


def is_admin() -> bool:
    if os.name != "nt":
        return False
    try:
        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def detect_uefi() -> Tuple[bool, str]:
    """Return (is_uefi, detail) via Win32 GetFirmwareType (1=BIOS, 2=UEFI)."""
    if os.name != "nt":
        return False, "Non-Windows platform"
    try:
        fw_type = ctypes.c_uint(0)
        ok = ctypes.windll.kernel32.GetFirmwareType(ctypes.byref(fw_type))
        if ok:
            if fw_type.value == 2:
                return True, "UEFI (GetFirmwareType=2)"
            if fw_type.value == 1:
                return False, "Legacy BIOS (GetFirmwareType=1)"
    except Exception:
        pass
    r = run_cmd([
        "reg", "query",
        r"HKLM\SYSTEM\CurrentControlSet\Control",
        "/v", "PEFirmwareType",
    ])
    if "0x2" in r.stdout.lower():
        return True, "UEFI (PEFirmwareType=2)"
    if "0x1" in r.stdout.lower():
        return False, "Legacy BIOS (PEFirmwareType=1)"
    return False, "Unknown firmware mode"


def detect_secure_boot() -> Tuple[Optional[bool], str]:
    if os.name != "nt":
        return None, "N/A"
    r = run_cmd(["powershell", "-NoProfile", "-Command", "Confirm-SecureBootUEFI"])
    val = parse_secure_boot_output(r.stdout)
    if val is not None:
        return val, ("ENABLED" if val else "DISABLED")
    reg = run_cmd([
        "reg", "query",
        r"HKLM\SYSTEM\CurrentControlSet\Control\SecureBoot\State",
        "/v", "UEFISecureBootEnabled",
    ])
    if "0x1" in reg.stdout.lower():
        return True, "ENABLED (Registry=1)"
    if "0x0" in reg.stdout.lower():
        return False, "DISABLED (Registry=0)"
    return None, "Unknown (unsupported platform or insufficient privileges)"


def detect_bitlocker() -> Tuple[bool, str]:
    if os.name != "nt":
        return False, "N/A"
    r = run_cmd(["manage-bde", "-status", "C:"])
    if r.returncode == 0 or r.stdout:
        return parse_bitlocker_status((r.stdout or "") + "\n" + (r.stderr or ""))
    return False, "manage-bde not available"


def find_free_drive_letter(preferred: str = "S") -> str:
    used = set()
    for ch in string.ascii_uppercase:
        if Path(f"{ch}:\\").exists():
            used.add(ch)
    if preferred not in used:
        return preferred
    for ch in reversed(string.ascii_uppercase):
        if ch not in used and ch not in ("A", "B", "C"):
            return ch
    raise RuntimeError("No free drive letter available to mount the EFI System Partition.")


def mount_esp(letter: str) -> None:
    r = run_cmd(["mountvol", f"{letter}:", "/S"])
    if r.returncode != 0:
        raise RuntimeError(f"Failed to mount EFI System Partition at {letter}: - {r.stderr or r.stdout}")


def unmount_esp(letter: str) -> None:
    run_cmd(["mountvol", f"{letter}:", "/D"])


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
    return h.hexdigest().lower()


def download_file(url: str, dst: Path, expected_sha256: str = "") -> None:
    dst.parent.mkdir(parents=True, exist_ok=True)
    tmp = dst.with_suffix(dst.suffix + ".part")
    req = urllib.request.Request(url, headers={"User-Agent": f"JumpOS-Launcher/{VERSION}"})
    try:
        with urllib.request.urlopen(req, timeout=120) as resp, tmp.open("wb") as out:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            last_pct = -1
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                out.write(chunk)
                done += len(chunk)
                if total > 0:
                    pct = int(done * 100 / total)
                    if pct >= last_pct + 10 or pct == 100:
                        last_pct = pct
                        print(f"    {dst.name}: {pct}% ({human_bytes(done)} / {human_bytes(total)})", flush=True)
    except (urllib.error.URLError, TimeoutError) as exc:
        if tmp.exists():
            tmp.unlink()
        raise RuntimeError(f"Download failed for {url}: {exc}") from exc

    if expected_sha256:
        actual = sha256_file(tmp)
        if actual != expected_sha256.lower():
            tmp.unlink()
            raise RuntimeError(f"SHA-256 mismatch for {dst.name}: got {actual}, expected {expected_sha256}")
    tmp.replace(dst)


def fetch_text(url: str) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": f"JumpOS-Launcher/{VERSION}"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8", errors="replace")


def collect_checks() -> Dict[str, object]:
    admin = is_admin()
    uefi_ok, uefi_msg = detect_uefi()
    sb_on, sb_msg = detect_secure_boot()
    bl_on, bl_msg = detect_bitlocker()
    c_free = shutil.disk_usage("C:\\").free if Path("C:\\").exists() else 0
    return {
        "admin": admin,
        "uefi": uefi_ok,
        "uefi_msg": uefi_msg,
        "secure_boot_on": sb_on,
        "secure_boot_msg": sb_msg,
        "bitlocker_on": bl_on,
        "bitlocker_msg": bl_msg,
        "c_free_bytes": c_free,
        "c_free_human": human_bytes(c_free),
    }


def print_checks(info: Dict[str, object]) -> None:
    print("\n=== System Safety Checks ===")
    print(f"  Administrator   : {'YES' if info['admin'] else 'NO (Run as Administrator required)'}")
    print(f"  Firmware mode   : {info['uefi_msg']}")
    print(f"  Secure Boot     : {info['secure_boot_msg']}")
    print(f"  BitLocker (C:)  : {info['bitlocker_msg']}")
    print(f"  Free space (C:) : {info['c_free_human']} (minimum {human_bytes(MIN_C_FREE_BYTES)})")


def validate_checks(
    info: Dict[str, object],
    ignore_secure_boot: bool = False,
    ignore_bitlocker: bool = False,
) -> List[str]:
    errors: List[str] = []
    if not info["admin"]:
        errors.append("JumpOS.exe must be run as Administrator.")
    if not info["uefi"]:
        errors.append("No-USB mode requires UEFI firmware (Legacy BIOS is not supported).")
    if info["secure_boot_on"] is True and not ignore_secure_boot:
        errors.append(
            "Secure Boot is ENABLED. Please disable Secure Boot in BIOS/UEFI settings "
            "before rebooting (otherwise GRUB will fail with a Security Violation)."
        )
    if info["bitlocker_on"] is True and not ignore_bitlocker:
        errors.append(
            "BitLocker is enabled or drive C: is encrypted. Fully decrypt C: first "
            "(suspending Protection alone is not enough for Linux ntfs3 to read C:\\JumpOS\\modloop-lts)."
        )
    if int(info["c_free_bytes"]) < MIN_C_FREE_BYTES:
        errors.append(f"Insufficient free space on C: (need at least {human_bytes(MIN_C_FREE_BYTES)}).")
    return errors


def extract_apks_tar(archive_path: Path, dst_root: Path) -> None:
    """Safely extract apks.tar.gz containing apks/... into dst_root."""
    root_resolved = dst_root.resolve()
    with tarfile.open(archive_path, "r:gz") as tf:
        for member in tf.getmembers():
            rel = Path(member.name)
            if rel.is_absolute() or ".." in rel.parts:
                raise RuntimeError(f"Unsafe path inside {archive_path.name}: {member.name!r}")
            target = (root_resolved / rel).resolve()
            if target != root_resolved and root_resolved not in target.parents:
                raise RuntimeError(f"Path escapes extraction directory: {member.name!r}")
        tf.extractall(path=root_resolved)


def stage_from_source(
    esp_dir: Path,
    server: str,
    local_dir: Optional[Path],
) -> None:
    """Copy or download kernel/initrd/GRUB to ESP and modloop/apkovl/apks to C:\\JumpOS\\."""
    esp_dir.mkdir(parents=True, exist_ok=True)
    WIN_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    apks_dir = WIN_STAGE_DIR / "apks" / "x86_64"
    apks_dir.mkdir(parents=True, exist_ok=True)

    if local_dir:
        print(f"\n[2/4] Staging files from local directory: {local_dir}")
        sums_file = local_dir / "SHA256SUMS"
        sums = parse_sha256sums(sums_file.read_text(encoding="utf-8")) if sums_file.exists() else {}

        pairs = [
            (local_dir / "grubx64.efi", esp_dir / "BOOTX64.EFI", "grubx64.efi"),
            (local_dir / "vmlinuz-lts", esp_dir / "vmlinuz-lts", "vmlinuz-lts"),
            (local_dir / "initramfs-nousb-lts", esp_dir / "initramfs-lts", "initramfs-nousb-lts"),
            (local_dir / "modloop-lts", WIN_STAGE_DIR / "modloop-lts", "modloop-lts"),
            (local_dir / "jumpos-nousb.apkovl.tar.gz", WIN_STAGE_DIR / "jumpos.apkovl.tar.gz", "jumpos-nousb.apkovl.tar.gz"),
        ]
        for src, dst, sum_key in pairs:
            if not src.exists():
                raise FileNotFoundError(f"Missing required file: {src}")
            shutil.copy2(src, dst)
            if sum_key in sums and sha256_file(dst) != sums[sum_key]:
                raise RuntimeError(f"SHA-256 mismatch after copy: {dst.name}")
            print(f"    OK: {dst} ({human_bytes(dst.stat().st_size)})")

        src_apks = local_dir / "apks"
        if not src_apks.exists():
            raise FileNotFoundError(f"Missing apks directory: {src_apks}")
        if (WIN_STAGE_DIR / "apks").exists():
            shutil.rmtree(WIN_STAGE_DIR / "apks")
        shutil.copytree(src_apks, WIN_STAGE_DIR / "apks")
        print(f"    OK: {WIN_STAGE_DIR / 'apks'}")
        return

    base = server.rstrip("/")
    print(f"\n[2/4] Downloading JumpOS release files from: {base}")
    sums = {}
    try:
        sums = parse_sha256sums(fetch_text(f"{base}/SHA256SUMS"))
        print(f"    Loaded SHA256SUMS ({len(sums)} entries).")
    except Exception as exc:
        print(f"    Warning: could not fetch SHA256SUMS ({exc}); continuing without checksum verification.")

    download_file(f"{base}/grubx64.efi", esp_dir / "BOOTX64.EFI", sums.get("grubx64.efi", ""))
    download_file(f"{base}/vmlinuz-lts", esp_dir / "vmlinuz-lts", sums.get("vmlinuz-lts", ""))
    download_file(f"{base}/initramfs-nousb-lts", esp_dir / "initramfs-lts", sums.get("initramfs-nousb-lts", ""))
    download_file(f"{base}/modloop-lts", WIN_STAGE_DIR / "modloop-lts", sums.get("modloop-lts", ""))
    download_file(f"{base}/jumpos-nousb.apkovl.tar.gz", WIN_STAGE_DIR / "jumpos.apkovl.tar.gz", sums.get("jumpos-nousb.apkovl.tar.gz", ""))

    is_github_releases = "github.com/" in base.lower() and "/releases/" in base.lower()
    if is_github_releases or "apks.tar.gz" in sums:
        tar_dst = WIN_STAGE_DIR / "apks.tar.gz"
        download_file(f"{base}/apks.tar.gz", tar_dst, sums.get("apks.tar.gz", ""))
        if (WIN_STAGE_DIR / "apks").exists():
            shutil.rmtree(WIN_STAGE_DIR / "apks")
        extract_apks_tar(tar_dst, WIN_STAGE_DIR)
        tar_dst.unlink(missing_ok=True)
        if not (WIN_STAGE_DIR / "apks" / ".boot_repository").exists():
            raise RuntimeError("Extracted apks.tar.gz is missing apks/.boot_repository.")
        print(f"    OK: Extracted offline packages into {WIN_STAGE_DIR / 'apks'}")
        return

    download_file(f"{base}/apks/.boot_repository", WIN_STAGE_DIR / "apks" / ".boot_repository")
    listing_html = fetch_text(f"{base}/apks/x86_64/")
    apk_names = parse_apk_links(listing_html)
    if not apk_names:
        raise RuntimeError(f"No .apk packages found at {base}/apks/x86_64/")
    print(f"    Downloading {len(apk_names)} offline packages into {apks_dir}...")
    for idx, name in enumerate(apk_names, start=1):
        dst = apks_dir / name
        if dst.exists() and dst.stat().st_size > 0:
            continue
        url = f"{base}/apks/x86_64/{urllib.parse.quote(name)}"
        download_file(url, dst)
        if idx % 25 == 0 or idx == len(apk_names):
            print(f"    APK progress: {idx}/{len(apk_names)}", flush=True)


def schedule_one_time_boot() -> str:
    """Create a UEFI boot entry via `bcdedit /copy {bootmgr}` and schedule one-time bootsequence."""
    remove_bcd_entry()

    r_copy = run_cmd(["bcdedit", "/copy", "{bootmgr}", "/d", "JumpOS v0.1 (Live RAM)"])
    if r_copy.returncode != 0:
        raise RuntimeError(f"bcdedit /copy failed: {r_copy.stderr or r_copy.stdout}")
    guid = parse_bcd_guid((r_copy.stdout or "") + "\n" + (r_copy.stderr or ""))
    if not guid:
        raise RuntimeError(f"Could not parse GUID from bcdedit output: {r_copy.stdout}")

    r_path = run_cmd(["bcdedit", "/set", guid, "path", r"\EFI\JumpOS\BOOTX64.EFI"])
    if r_path.returncode != 0:
        run_cmd(["bcdedit", "/delete", guid, "/f"])
        raise RuntimeError(f"bcdedit /set path failed: {r_path.stderr or r_path.stdout}")

    r_seq = run_cmd(["bcdedit", "/set", "{fwbootmgr}", "bootsequence", guid])
    if r_seq.returncode != 0:
        run_cmd(["bcdedit", "/delete", guid, "/f"])
        raise RuntimeError(f"bcdedit /set bootsequence failed: {r_seq.stderr or r_seq.stdout}")

    WIN_STAGE_DIR.mkdir(parents=True, exist_ok=True)
    BCD_STATE_FILE.write_text(guid + "\n", encoding="utf-8")
    return guid


def remove_bcd_entry() -> None:
    if BCD_STATE_FILE.exists():
        guid = BCD_STATE_FILE.read_text(encoding="utf-8").strip()
        if guid:
            run_cmd(["bcdedit", "/delete", guid, "/f"])
        BCD_STATE_FILE.unlink(missing_ok=True)


def uninstall_jumpos() -> int:
    if not is_admin():
        print("ERROR: Administrator privileges are required to uninstall JumpOS Boot.", file=sys.stderr)
        return 1
    print("\n=== Uninstalling JumpOS Boot ===")
    remove_bcd_entry()
    print("  [OK] Removed saved BCD entry (if present).")

    letter = find_free_drive_letter("S")
    try:
        mount_esp(letter)
        esp_dir = Path(f"{letter}:\\") / EFI_REL_DIR
        if esp_dir.exists():
            shutil.rmtree(esp_dir)
            print(f"  [OK] Removed {esp_dir}.")
        else:
            print(f"  [--] Not found: {esp_dir}.")
    finally:
        unmount_esp(letter)

    if WIN_STAGE_DIR.exists():
        shutil.rmtree(WIN_STAGE_DIR)
        print(f"  [OK] Removed {WIN_STAGE_DIR}.")
    else:
        print(f"  [--] Not found: {WIN_STAGE_DIR}.")

    print("JumpOS Boot cleanup complete.")
    return 0


def install_jumpos(
    server: str,
    local_dir: Optional[Path],
    no_reboot: bool,
    auto_yes: bool,
    ignore_secure_boot: bool,
    ignore_bitlocker: bool,
    dry_run: bool,
    no_wifi_handoff: bool = False,
) -> int:
    info = collect_checks()
    print_checks(info)
    errors = validate_checks(info, ignore_secure_boot=ignore_secure_boot, ignore_bitlocker=ignore_bitlocker)
    if errors:
        print("\nCannot continue:")
        for e in errors:
            print(f"  [X] {e}")
        return 1

    if dry_run:
        print("\n[DRY-RUN] All safety checks passed. No system changes were made.")
        print("  - Would run: powercfg /h off")
        print("  - Would copy ~38 MiB into \\EFI\\JumpOS\\ (BOOTX64.EFI, vmlinuz-lts, initramfs-lts, grub.cfg)")
        print(f"  - Would copy ~361 MiB into {WIN_STAGE_DIR}\\ (modloop-lts, jumpos.apkovl.tar.gz, apks\\)")
        print("  - Would schedule one-time boot via: bcdedit /copy {bootmgr} -> bootsequence {id}")
        return 0

    print("\n[1/4] Disabling Fast Startup & Hibernation (powercfg /h off)...")
    r_pwr = run_cmd(["powercfg", "/h", "off"])
    if r_pwr.returncode != 0:
        print(f"  Warning: powercfg /h off failed: {r_pwr.stderr or r_pwr.stdout}")
    else:
        print("  OK: Hibernation and Fast Startup disabled.")

    letter = find_free_drive_letter("S")
    mount_esp(letter)
    try:
        esp_root = Path(f"{letter}:\\")
        esp_free = shutil.disk_usage(str(esp_root)).free
        print(f"  EFI partition ({letter}:) free space: {human_bytes(esp_free)} (minimum {human_bytes(MIN_ESP_FREE_BYTES)})")
        if esp_free < MIN_ESP_FREE_BYTES:
            raise RuntimeError(
                f"EFI partition only has {human_bytes(esp_free)} free; need at least {human_bytes(MIN_ESP_FREE_BYTES)}."
            )

        esp_dir = esp_root / EFI_REL_DIR
        stage_from_source(esp_dir=esp_dir, server=server, local_dir=local_dir)

        print("\n[3/4] Writing grub.cfg & scheduling one-time UEFI boot...")
        grub_cfg = generate_grub_cfg(ntfs_uuid="")
        (esp_dir / "grub.cfg").write_text(grub_cfg, encoding="utf-8")
        print(f"  OK: Wrote {esp_dir / 'grub.cfg'}")
    finally:
        unmount_esp(letter)

    wifi_ok, wifi_msg = stage_wifi_handoff(WIN_STAGE_DIR, disabled=no_wifi_handoff)
    print(f"  {'OK' if wifi_ok else '--'}: Wi-Fi handoff: {wifi_msg}")

    guid = schedule_one_time_boot()
    print(f"  OK: Scheduled one-time boot into JumpOS (GUID={guid}).")
    print("      If you power off and start again later, your machine boots back into Windows.")

    print("\n[4/4] Ready to boot into JumpOS v0.1 (Live RAM - No-USB)!")
    if no_reboot:
        print("  Skipping automatic reboot (--no-reboot). Restart Windows when ready.")
        return 0

    if not auto_yes:
        ans = input("\nReboot now into JumpOS v0.1? [y/N]: ").strip().lower()
        if ans not in ("y", "yes"):
            print("  Reboot cancelled. Your next restart will boot JumpOS once.")
            print("  To remove it instead, run: JumpOS.exe --uninstall")
            return 0

    print("Rebooting in 3 seconds...")
    run_cmd(["shutdown", "/r", "/t", "3", "/c", "Rebooting into JumpOS v0.1 (one-time)"])
    return 0


def interactive_menu(args: argparse.Namespace) -> int:
    while True:
        print("\n============================================================")
        print(f"  JumpOS.exe v{VERSION} - No-USB Windows Launcher (UEFI RAM)")
        print("============================================================")
        print(f"  Release source : {args.local_dir if args.local_dir else args.server}")
        print("")
        print("  [1] Install & reboot into JumpOS v0.1 (one-time boot)")
        print("  [2] Run safety checks only (UEFI / Secure Boot / BitLocker)")
        print("  [3] Uninstall JumpOS Boot (--uninstall)")
        print("  [4] Exit")
        choice = input("\nChoice [1-4]: ").strip()
        if choice == "1":
            return install_jumpos(
                server=args.server,
                local_dir=Path(args.local_dir) if args.local_dir else None,
                no_reboot=args.no_reboot,
                auto_yes=args.yes,
                ignore_secure_boot=args.ignore_secure_boot,
                ignore_bitlocker=args.ignore_bitlocker,
                dry_run=args.dry_run,
                no_wifi_handoff=args.no_wifi_handoff,
            )
        if choice == "2":
            info = collect_checks()
            print_checks(info)
            errs = validate_checks(info, args.ignore_secure_boot, args.ignore_bitlocker)
            if errs:
                print("\nItems to resolve:")
                for e in errs:
                    print(f"  [X] {e}")
            else:
                print("\n[OK] System passes all checks for JumpOS No-USB boot.")
        elif choice == "3":
            return uninstall_jumpos()
        elif choice == "4":
            return 0
        else:
            print("Invalid choice.")


def main(argv: Optional[List[str]] = None) -> int:
    p = argparse.ArgumentParser(
        prog="JumpOS.exe",
        description="JumpOS v0.1 No-USB Windows UEFI Launcher",
    )
    p.add_argument("--server", default=DEFAULT_SERVER, help="URL of the JumpOS v0.1 release directory")
    p.add_argument("--local-dir", help="Use a local release directory instead of HTTP download")
    p.add_argument("--check-only", action="store_true", help="Run read-only safety checks and exit")
    p.add_argument("--dry-run", action="store_true", help="Run checks and simulate actions without making changes")
    p.add_argument("--install", action="store_true", help="Install JumpOS No-USB boot immediately")
    p.add_argument("--uninstall", action="store_true", help="Remove \\EFI\\JumpOS\\, C:\\JumpOS\\, and saved BCD entry")
    p.add_argument("--no-reboot", action="store_true", help="Do not reboot automatically after staging")
    p.add_argument("--yes", "-y", action="store_true", help="Skip reboot confirmation prompt")
    p.add_argument("--ignore-secure-boot", action="store_true", help="Bypass Secure Boot check (advanced)")
    p.add_argument("--ignore-bitlocker", action="store_true", help="Bypass BitLocker check (advanced)")
    p.add_argument("--no-wifi-handoff", action="store_true", help="Do not export active Windows Wi-Fi credentials to JumpOS")
    p.add_argument("--version", action="version", version=f"JumpOS.exe {VERSION}")
    args = p.parse_args(argv)

    try:
        if args.check_only:
            info = collect_checks()
            print_checks(info)
            errs = validate_checks(info, args.ignore_secure_boot, args.ignore_bitlocker)
            if errs:
                print("\nItems to resolve:")
                for e in errs:
                    print(f"  [X] {e}")
                return 1
            print("\n[OK] All safety checks passed.")
            return 0
        if args.uninstall:
            return uninstall_jumpos()
        if args.install or args.dry_run:
            return install_jumpos(
                server=args.server,
                local_dir=Path(args.local_dir) if args.local_dir else None,
                no_reboot=args.no_reboot,
                auto_yes=args.yes,
                ignore_secure_boot=args.ignore_secure_boot,
                ignore_bitlocker=args.ignore_bitlocker,
                dry_run=args.dry_run,
                no_wifi_handoff=args.no_wifi_handoff,
            )
        return interactive_menu(args)
    except Exception as exc:
        print(f"\nERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
