<div align="center">

# JumpOS

**A lightweight, 100%-RAM multi-distro OS installer powered by a sandboxed AI technician.**

Boot straight from **Windows with no USB stick** (`JumpOS.exe`) or from a **hybrid BIOS/UEFI ISO** (`jumpos-v0.2.iso`), chat in plain English, and install **Alpine Linux**, **Ubuntu 24.04 LTS**, or **Arch Linux** (full-disk or **dual-boot keeping `D:`**) — or jump back from **Linux → Windows** with zero USB drives — without ever giving an LLM raw destructive shell access.

<p>
  <img src="https://img.shields.io/badge/version-v0.2.0-2563eb?style=flat-square" alt="Version v0.2.0" />
  <img src="https://img.shields.io/badge/base-Alpine%203.25%20x86__64-0d597f?style=flat-square" alt="Base Alpine 3.25" />
  <img src="https://img.shields.io/badge/distros-Alpine%20%7C%20Ubuntu%2024.04%20%7C%20Arch-16a34a?style=flat-square" alt="Supported Distros" />
  <img src="https://img.shields.io/badge/runtime-100%25%20RAM-059669?style=flat-square" alt="100% RAM Runtime" />
  <img src="https://img.shields.io/badge/safety-4--tool%20allowlist%20%2B%20CONFIRM%20gate-ea580c?style=flat-square" alt="Safety Gate" />
  <img src="https://img.shields.io/badge/deps-Python%203%20stdlib-3776ab?style=flat-square" alt="Python 3 stdlib" />
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-6b7280?style=flat-square" alt="MIT License" /></a>
</p>

<p>
  <a href="#live-demo">Demo</a> •
  <a href="#why-jumpos">Features</a> •
  <a href="#how-it-works">Architecture</a> •
  <a href="#quick-start">Quick Start</a> •
  <a href="#ai-modes">AI Modes</a> •
  <a href="#safety-architecture">Safety</a> •
  <a href="#faq">FAQ</a> •
  <a href="#roadmap">Roadmap</a>
</p>

</div>

---

## Live Demo

Real end-to-end recording from a clean **Windows 11** UEFI VM with **no USB stick and no ISO attached** → one-time reboot into **100% RAM** → AI inspects disks & enforces **`[SAFETY GATE]`** → wipes Windows and installs **Ubuntu 24.04 LTS** → boots straight into a fresh Ubuntu login prompt:

<div align="center">
  <a href="demo/jumpos-demo.mp4">
    <img src="demo/jumpos-demo.gif" alt="JumpOS v0.1 End-to-End Demo: Windows 11 No-USB to Ubuntu 24.04 LTS" width="800" />
  </a>
  <br />
  <sub>Click the preview to watch the full crisp <a href="demo/jumpos-demo.mp4">56s HD video (<code>demo/jumpos-demo.mp4</code>, 1280×856, 30 fps)</a>.</sub>
</div>

| Timestamp | Stage | What happens |
|---|---|---|
| `0:00 – 0:13` | **1/4 No USB, No ISO** | Windows 11 Desktop with empty `CD Drive (D:)` / `(E:)` → runs `JumpOS.exe --install` → schedules one-time UEFI boot |
| `0:13 – 0:23` | **2/4 100% RAM Boot** | Reboots into `JumpOS v0.1 \| UEFI \| 100% RAM (boot media detached) \| ONLINE` → launches `jumpos-agent` (API key hidden) |
| `0:23 – 0:47` | **3/4 AI + Safety Gate** | Natural-language prompt → calls `jumpos_sysinfo`, `jumpos_list_disks`, `jumpos_plan` → human types `CONFIRM sda` at `[SAFETY GATE]` → `[1/7]–[7/7]` timelapse (~9 min → 9s) |
| `0:47 – 0:56` | **4/4 Fresh OS** | Reboots directly into `Ubuntu 24.04 LTS jumpos-ubuntu tty1` with Windows completely gone |

---

## Why JumpOS?

Traditional OS installs need a spare USB drive, manual flashing tools, BIOS boot-order guesswork, and partitioning anxiety. Giving an AI agent unrestricted `bash` access as `root` on live hardware is equally risky — one hallucinated flag can wipe the wrong disk.

**JumpOS solves both problems:**

- **No USB Required on Windows** — `JumpOS.exe` stages only **~38 MiB** on the hidden EFI System Partition (fits comfortably inside Windows' default 100 MiB ESP), keeps `modloop-lts` + offline packages in `C:\JumpOS\`, and sets a **one-time** UEFI `bootsequence` entry.
- **100% RAM Runtime** — On boot, JumpOS copies its runtime into tmpfs and **unmounts the boot media** (USB, ISO, or Windows NTFS `C:`) before you ever talk to the AI.
- **Multi-Distro Out of the Box** — Installs **Alpine Linux 3.25**, **Ubuntu 24.04 LTS (`noble`)**, or **Arch Linux** (rolling) via one deterministic installer CLI (`jumpos-ctl`).
- **Strictly Sandboxed AI** — `jumpos-agent.py` is **~24 KB of pure Python 3 stdlib** (zero `pip` dependencies) and exposes **only 4 allowlisted tools** — never `bash`, `fdisk`, `dd`, `mkfs`, or `rm`.
- **Hard Human-in-the-Loop Gate** — Destructive installs stop outside the LLM context and require the operator to type `CONFIRM <disk>` manually. Passwords are collected via `getpass` directly on the terminal.
- **Wi-Fi Friendly** — Automatically connects over Ethernet DHCP, or opens an interactive terminal Wi-Fi setup (`jumpos-wifi-setup` using `iw` + `wpa_supplicant` + `dhcpcd`) when offline.

---

## How It Works

```text
  [Windows PC] ── JumpOS.exe ──────┐
                                   ├──> UEFI / BIOS ──> Alpine 3.25 (tmpfs + modloop in RAM)
  [USB / ISO]  ── jumpos-v0.2.iso ─┘                                │
                                                                    ▼
                                                    Boot media UNMOUNTED (100% RAM)
                                                                    │
                                                                    ▼
                                              Auto-login root ──> LAN / Wi-Fi ──> jumpos-menu
                                                                    │
                               ┌────────────────────────────────────┼──────────────────────────────────┐
                               ▼                                    ▼                                  ▼
                  [1] jumpos-agent (~24 KB)              [2] OpenCode Free (optional)          [3] Drop to shell
                  Python 3 stdlib + API key               Native musl, no API key               Manual root CLI
                  ONLY 4 tools (no raw bash)              (~260 MiB RAM/tmpfs)                  (`jumpos-menu` returns)
                               │
                               ▼
                  [SAFETY GATE] Type: CONFIRM <disk>
                  Passwords via getpass (never sent to LLM)
                               │
                               ▼
                  jumpos-ctl apply (GPT + FAT32 EFI + ext4 + GRUB UEFI)
                      ├─ alpine  → Alpine Linux 3.25
                      ├─ ubuntu  → Ubuntu 24.04 LTS (noble, debootstrap)
                      └─ arch    → Arch Linux (rolling, bootstrap + pacstrap)
```

---

## Supported Operating Systems

| `--distro` value | Installed OS | Method | Bootloader |
|---|---|---|---|
| `alpine` *(default)* | Alpine Linux 3.25 | `apk` rootfs install | GRUB UEFI |
| `ubuntu` | Ubuntu 24.04 LTS (`noble`) | `debootstrap` + `apt` (`linux-image-generic`, `openssh-server`, `sudo`) | GRUB UEFI |
| `arch` | Arch Linux (rolling) | Official bootstrap tarball + `pacstrap` (`linux`, `linux-firmware`, `networkmanager`, `openssh`, `sudo`) | GRUB UEFI |

> **Note on Ubuntu `debootstrap`:** Alpine 3.25 does not ship `ubuntu-archive-keyring`, so initial `debootstrap` runs with `--no-check-gpg`; all subsequent `apt-get` package installs are verified using Ubuntu's keyring inside the chroot.

---

## Quick Start

### Option A — No-USB Boot Directly from Windows (`JumpOS.exe`)

> **Requirements:**
> - **UEFI** firmware (Legacy BIOS is not supported for No-USB mode)
> - **Secure Boot disabled** in BIOS/UEFI
> - **BitLocker fully decrypted** on `C:` *(suspending Protection alone is not enough — Linux `ntfs3` cannot read an encrypted NTFS volume)*
> - **Administrator** privileges, `≥ 50 MiB` free on the EFI System Partition, and `≥ 600 MiB` free on `C:`

1. Download `JumpOS.exe` from [GitHub Releases](https://github.com/CodeToiLam/JumpOS/releases/latest) — or build it locally from source with `win-launcher/build-exe.ps1`.
2. Open an **Administrator** terminal and run:
   ```powershell
   # Read-only pre-flight checks (UEFI, Secure Boot, BitLocker, disk space)
   .\JumpOS.exe --check-only

   # Default: download from GitHub Releases (expects flat apks.tar.gz) & schedule ONE-TIME reboot
   .\JumpOS.exe --install

   # Or download from a self-hosted HTTP server (supports apks.tar.gz or apks/x86_64/ listing)
   .\JumpOS.exe --install --server http://<SERVER>:8000/releases/v0.1

   # Or stage from a local directory
   .\JumpOS.exe --install --local-dir D:\jumpos-v0.1

   # Undo anytime: removes \EFI\JumpOS\, C:\JumpOS\, and the saved BCD entry
   .\JumpOS.exe --uninstall
   ```
3. `JumpOS.exe` disables Windows Fast Startup & Hibernation (`powercfg /h off`), places only **~38 MiB** (`vmlinuz-lts`, `initramfs-lts`, `grubx64.efi`, `grub.cfg`) in `\EFI\JumpOS\`, stages `modloop-lts` + `jumpos-nousb.apkovl.tar.gz` + offline `apks/` in `C:\JumpOS\`, and configures `bcdedit /set {fwbootmgr} bootsequence {id}`.
4. On the next reboot, GRUB boots JumpOS, mounts `C:` **read-only** via `ntfs3` just long enough to copy `modloop-lts` into RAM, **unmounts `C:` completely**, and launches `jumpos-menu`.

### Option B — Hybrid BIOS / UEFI USB or VM ISO (`jumpos-v0.2.iso`)

1. Write `jumpos-v0.2.iso` (`~430 MiB`, hybrid El Torito BIOS + UEFI) to a USB drive (Rufus, Ventoy, `dd`) or attach it to a VM.
2. Boot it — **zero manual commands needed**:
   - Copies `modloop-lts` into RAM and unmounts the boot medium (you can safely unplug the USB once the menu appears).
   - Auto-logs in as `root` on `tty1`.
   - Connects over Ethernet DHCP, or starts `jumpos-wifi-setup` if offline and a Wi-Fi adapter is detected.
   - Displays `jumpos-menu` automatically.

### Option C — Bootstrap on Any Stock Alpine Live ISO

```sh
setup-interfaces -a -r
wget -O /tmp/bootstrap.sh http://<SERVER>:8000/bootstrap.sh && sh /tmp/bootstrap.sh
```

---

## AI Modes

Once booted, `jumpos-menu` presents three choices on `tty1`:

| Option | Mode | API Key | Extra RAM | Tool Access | `[SAFETY GATE]` |
|---|---|---|---|---|---|
| **`[1]`** | **`jumpos-agent`** *(recommended)* | Required *(free tiers work)* | None (~24 KB script) | **4 allowlisted `jumpos-ctl` tools only** | **Yes** — hard Python prompt (`CONFIRM <disk>`) |
| **`[2]`** | **`OpenCode Free`** | Not required | ~260 MiB *(downloaded on demand)* | Full `bash` *(prompt-guided only)* | No out-of-band gate |
| **`[3]`** | **`Drop to shell`** | Not required | None | Manual `root` shell | Manual control |

- **Supported presets in `jumpos-agent`:** `[1]` OpenRouter *(supports free models)*, `[2]` DeepSeek API, `[3]` NVIDIA NIM API, `[4]` OpenAI API, `[5]` **Google AI Studio** *(Gemini OpenAI-compatible, free tier)*, `[6]` Custom / Local *(Ollama, vLLM, etc.)*.
- **If the API times out or runs out of quota mid-chat:** `jumpos-agent` catches HTTP/network/timeout errors (`60s` default via `--timeout`), prints the error, rolls back the failed turn, and returns cleanly to `You>`. Use **`/key`**, **`/model`**, or **`/provider`** to hot-swap credentials/models without restarting, or press `Ctrl+C` / type `exit` to return to `jumpos-menu`.
- **If the API drops during installation (`[1/7]–[7/7]`):** `jumpos-ctl apply` runs **100% locally** with zero LLM calls, so the OS install continues safely to completion.
- **Pressed `[3]` by mistake?** Run `jumpos-menu` (or `jumpos-agent`) anytime to jump straight back in.

> **Note on `[2] OpenCode Free`:** Exiting OpenCode returns cleanly to `jumpos-menu` just like `[1]`. It fetches OpenCode's native `musl` binary from `https://opencode.ai/install` on demand to keep the ISO compact.

---

## Safety Architecture

JumpOS applies defense in depth so an LLM mistake or prompt injection cannot silently destroy your data:

1. **100% RAM Runtime** — `jumpos-ramcopy` loads `modloop-lts` into tmpfs and detaches the ISO, USB stick, or Windows NTFS `C:` partition before the agent launches.
2. **Strict Tool Allowlist** — `jumpos-agent.py` only registers `jumpos_sysinfo`, `jumpos_list_disks`, `jumpos_plan`, and `jumpos_apply`. There is no shell, script, or arbitrary file-write tool.
3. **Dry-Run Plan First** — `jumpos-ctl plan` writes a reviewable JSON plan (`/tmp/jumpos-plan.json`) with zero disk writes.
4. **Protected Disk Filtering** — `jumpos-ctl` automatically marks live/boot/mounted/root/optical/read-only and `< 4 GiB` disks `"protected": true` and refuses to plan or wipe them.
5. **Out-of-Band `[SAFETY GATE]`** — Before any real write (`dry_run: false`), Python pauses execution outside the model and demands exact human input: `CONFIRM <diskname>`.
6. **Password Isolation** — `jumpos-ctl apply` inherits terminal stdio so `getpass` collects root/user passwords directly from the human — never passing through LLM prompts, logs, or plan JSON.
7. **Battery & Boot Safety** — Refuses to install when on battery below `20%` without AC power. On Windows, uses one-time `bcdedit /set {fwbootmgr} bootsequence {id}` instead of overwriting the default Windows Boot Manager.

---

## FAQ

<details>
<summary><b>1. Will JumpOS erase my D: drive or other partitions?</b></summary>
<br />
It depends on the mode you choose:
<ul>
  <li><b><code>--mode full-disk</code> (default):</b> Wipes and repartitions the entire physical disk. If <code>D:</code> shares the same physical drive as <code>C:</code>, it <b>will be erased</b>.</li>
  <li><b><code>--mode keep-partitions</code> (new in v0.2.0):</b> Preserves your existing EFI partition, Windows, and <code>D:</code> data partitions untouched — formatting <b>only</b> the root partition you explicitly confirm (<code>CONFIRM &lt;root_part&gt;</code>) and adding a Windows Boot Manager GRUB chainloader when present.</li>
</ul>
Automated NTFS shrinking is planned for a future release.
</details>

<details>
<summary><b>2. What if I only have Wi-Fi, or Secure Boot / BitLocker is enabled?</b></summary>
<br />
<ul>
  <li><b>Wi-Fi:</b> If Ethernet has no internet on boot and a wireless adapter is detected, JumpOS automatically launches <code>jumpos-wifi-setup</code> (<code>iw</code> + <code>wpa_supplicant</code> + <code>dhcpcd</code>). (Rare bleeding-edge Wi-Fi chips missing firmware in Alpine's kernel may still require Ethernet or USB tethering.)</li>
  <li><b>Secure Boot:</b> Must be disabled in BIOS/UEFI; <code>JumpOS.exe</code> checks and warns you before modifying boot entries.</li>
  <li><b>BitLocker:</b> <code>C:</code> must be <b>fully decrypted</b> (not just suspended / Protection Off) so Linux <code>ntfs3</code> can read <code>C:\JumpOS\modloop-lts</code>. <code>JumpOS.exe</code> detects both encrypted and suspended states and blocks/warns accordingly.</li>
</ul>
</details>

<details>
<summary><b>3. I don't have a paid OpenAI / DeepSeek API key. Can I still use JumpOS?</b></summary>
<br />
Yes. You have three free options:
<ul>
  <li>Use a free API key from <b>OpenRouter</b> (preset <code>[1]</code>), <b>NVIDIA NIM</b> (preset <code>[3]</code>), or <b>Google AI Studio</b> (preset <code>[5]</code>).</li>
  <li>Use a local model (<b>Ollama / vLLM</b>) via preset <code>[6] Custom / Local</code> with its OpenAI-compatible <code>/v1</code> endpoint.</li>
  <li>Select <b><code>[2] OpenCode Free</code></b> on the menu — no account or API key required (requires internet and ~260 MiB extra RAM).</li>
</ul>
</details>

<details>
<summary><b>4. If power or Wi-Fi drops mid-install, will my PC be bricked?</b></summary>
<br />
Your motherboard/BIOS will <b>never be hardware-bricked</b>, because JumpOS runs strictly in RAM. However, recovery depends on <i>when</i> the interruption happens:
<ul>
  <li><b>Before <code>[SAFETY GATE]</code> / <code>[1/7]</code>:</b> Your existing Windows install is completely untouched. Rebooting brings Windows right back (one-time boot).</li>
  <li><b>After <code>[1/7]</code> (GPT wipe started):</b> The old OS has already been erased and the new install is incomplete, so you will need a bootable USB/ISO (JumpOS, Linux, or Windows) to boot back in and finish reinstalling.</li>
</ul>
Always keep laptops plugged in — <code>jumpos-ctl</code> blocks installs below 20% battery on DC power.
</details>

<details>
<summary><b>5. After switching to Linux, can JumpOS jump back to Windows without a USB?</b></summary>
<br />
<b>Yes, starting in v0.2.0!</b> Run <code>jumpos-winjump</code> on Linux (or inside JumpOS Live RAM) with a local Windows 10/11 ISO and a dedicated <code>&gt;= 8 GiB</code> FAT32 partition. It automatically splits <code>sources/install.wim</code> when larger than 4 GiB using <code>wimlib-imagex</code>, optionally embeds a self-deleting Wi-Fi profile XML, and sets a one-time UEFI <code>BootNext</code> entry via <code>efibootmgr</code>.
</details>

---

## Project Layout

```text
JumpOS/
├── PROMPT.md                     # Technician system prompt & non-negotiable safety rules
├── LICENSE                       # MIT License
├── bootstrap.sh                  # Alpine live bootstrapper (enables main+community repos, fetches tools)
├── bin/
│   ├── jumpos-ctl                # Deterministic multi-distro installer CLI (full-disk + keep-partitions)
│   ├── jumpos-agent.py           # Zero-dependency Python 3 stdlib AI CLI (4-tool allowlist + Safety Gate)
│   └── jumpos-winjump            # Linux → Windows No-USB staging CLI (FAT32 + WIM split + BootNext)
├── .github/workflows/
│   └── release.yml               # Automated test, build, optional Authenticode signing & Release upload
├── iso-build/
│   ├── mkimg.jumpos.sh           # Alpine 3.25 mkimage hybrid BIOS+UEFI profile
│   ├── genapkovl-jumpos.sh       # Generates apkovl (auto-login, dhcpcd, jumpos-ramcopy, payload)
│   ├── jumpos-menu               # Auto-started tty1 launcher menu ([1]/[2]/[3])
│   ├── jumpos-wifi-setup         # Interactive terminal Wi-Fi setup (iw + wpa_supplicant + dhcpcd)
│   ├── build-iso.sh              # Builds jumpos-v0.1.iso inside alpine:3.25 Docker
│   └── build-nousb.sh            # Builds initramfs-nousb-lts (ntfs3), grubx64.efi, updated apkovl
├── win-launcher/
│   ├── jumpos_launcher.py        # Windows No-USB UEFI launcher (checks, ESP staging, BCD, --uninstall)
│   ├── build-exe.ps1             # Packages standalone single-file JumpOS.exe via PyInstaller
│   └── test_jumpos_launcher.py   # Launcher unit tests
├── tests/
│   ├── test_jumpos_ctl.py        # Disk classification, plan generation, and confirm-token tests
│   └── test_jumpos_agent.py      # Tool allowlist, Safety Gate, and tool-calling loop tests
└── demo/
    ├── jumpos-demo.gif           # README inline preview
    └── jumpos-demo.mp4           # Full 56s HD end-to-end demo recording
```

---

## Development & Building

Run the unit test suites locally:

```powershell
# Core CLI & AI agent tests
python -m unittest discover -s tests -v

# Windows launcher tests
python -m unittest discover -s win-launcher -p "test_*.py" -v

# Build standalone single-file JumpOS.exe (PyInstaller)
powershell -ExecutionPolicy Bypass -File .\win-launcher\build-exe.ps1
```

Build the custom hybrid ISO and No-USB release artifacts on a Linux host with Docker:

```sh
bash iso-build/build-iso.sh
bash iso-build/build-nousb.sh
```

> Release binaries (`JumpOS.exe`, `jumpos-v0.2.iso`, `modloop-lts`, `initramfs-nousb-lts`) are intentionally excluded from Git via `.gitignore`.

---

## Roadmap

- [x] **v0.1** — 100% RAM Alpine 3.25 live base, hybrid BIOS/UEFI ISO (`jumpos-v0.1.iso`)
- [x] **v0.1** — Windows No-USB launcher (`JumpOS.exe`) with UEFI/Secure Boot/BitLocker checks, one-time BCD boot, and `--uninstall`
- [x] **v0.1** — Sandboxed `jumpos-agent.py` (4-tool allowlist, `[SAFETY GATE]`, `getpass` isolation) + optional OpenCode Free
- [x] **v0.1** — Multi-distro installs: **Alpine Linux 3.25**, **Ubuntu 24.04 LTS (`noble`)**, **Arch Linux**
- [x] **v0.1.1** — Hot `/key`, `/model`, `/provider` commands & `60s` default timeout in `jumpos-agent`; return cleanly to `jumpos-menu` after exiting `[2] OpenCode Free`; GitHub Releases default source + `apks.tar.gz` support in `JumpOS.exe`
- [x] **v0.2.0** — **Zero-touch Wi-Fi Handoff (Windows → JumpOS & Linux → Windows)**: `JumpOS.exe` exports the active connected Wi-Fi profile (via `netsh wlan show profiles name="<SSID>" key=clear`) into temporary `C:\JumpOS\wifi.conf` as a **PBKDF2-derived hex PSK** (key derivation, not plaintext; `--no-wifi-handoff` opts out), copies it into RAM on boot, connects automatically, and **immediately deletes/shreds the RAM copy** (`C:\JumpOS\wifi.conf` is cleaned up by `JumpOS.exe --uninstall` or full-disk wipe since `/init` mounts `C:` read-only). `jumpos-winjump` embeds an active `nmcli` Wi-Fi XML with a self-deleting `SetupComplete.cmd` (`del /f /q` after `netsh wlan add profile`).
- [x] **v0.2.0** — **Keep-partition / dual-boot mode** (`jumpos-ctl plan --mode keep-partitions --efi-part ... --root-part ...`): preserves existing EFI + Windows/`D:` partitions, formats only the confirmed root partition (`CONFIRM <root_part>`), omits `--removable` on `grub-install`, and adds a Windows Boot Manager GRUB chainloader when present *(VM E2E verified: preserved `D:` NTFS sentinel + `bootmgfw.efi` + booted Alpine `jumpos-dual` without ISO; automated NTFS shrinking deferred)*.
- [x] **v0.2.0** — **`Linux → Windows` No-USB CLI** (`bin/jumpos-winjump`): FAT32 staging (`>= 8 GiB`), automatic `wimlib-imagex split` when `install.wim > 4 GiB`, self-deleting Wi-Fi XML handoff, and one-time `efibootmgr --bootnext` *(VM E2E verified with real 4.8 GiB `win11.iso`: split `install.swm` on FAT32, `BootNext=0005`, OVMF loaded & started `JumpOS Windows Setup` with no ISO attached; full Setup UI completion & Wi-Fi XML pending live hardware check)*.
- [x] **v0.2.0** — **Google AI Studio (`gemini`) preset** in `jumpos-agent.py` (`GEMINI_API_KEY`, `gemini-2.5-flash` via OpenAI-compatible endpoint).
- [x] **v0.2.0** — **GitHub Releases CI workflow** (`.github/workflows/release.yml`): automated unit tests, `JumpOS.exe` build, `SHA-256` checksum, and optional Authenticode signing when `WIN_CERT_PFX` / `WIN_CERT_PASS` secrets are configured.
- [ ] **v0.3** — Physical Wi-Fi handoff validation, automated safe NTFS shrinking, and Windows Authenticode signing certificate.

---

## Disclaimer

> **Installing an operating system permanently erases all data on the targeted disk.**
>
> - Always **back up important files** before confirming `[SAFETY GATE]` or running `jumpos-ctl apply`.
> - Test `JumpOS.exe` and `jumpos-v0.1.iso` inside a **virtual machine with snapshots** before running on bare-metal hardware.
> - Keep laptops plugged into AC power throughout installation.
> - JumpOS `v0.1` is an open-source MVP targeting `x86_64` UEFI systems (plus Legacy BIOS for ISO boot) — use at your own risk.

---

## License

Released under the [MIT License](LICENSE) © 2026 [CodeToiLam](https://github.com/CodeToiLam).
