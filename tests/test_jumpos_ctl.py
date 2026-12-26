import importlib.machinery
import importlib.util
import json
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
CTL_PATH = ROOT / "bin" / "jumpos-ctl"

loader = importlib.machinery.SourceFileLoader("jumpos_ctl", str(CTL_PATH))
spec = importlib.util.spec_from_loader("jumpos_ctl", loader)
jumpos_ctl = importlib.util.module_from_spec(spec)
loader.exec_module(jumpos_ctl)


SAMPLE_LSBLK = {
    "blockdevices": [
        {
            "name": "vda",
            "path": "/dev/vda",
            "size": 26843545600,
            "type": "disk",
            "tran": "virtio",
            "model": "VirtIO Block",
            "rm": False,
            "ro": False,
            "mountpoints": [None],
            "fstype": None,
            "children": [],
        },
        {
            "name": "sr0",
            "path": "/dev/sr0",
            "size": 396361728,
            "type": "rom",
            "tran": "sata",
            "model": "QEMU DVD-ROM",
            "rm": True,
            "ro": True,
            "mountpoints": ["/media/cdrom"],
            "fstype": "iso9660",
            "children": [],
        },
        {
            "name": "sda",
            "path": "/dev/sda",
            "size": 128000000000,
            "type": "disk",
            "tran": "sata",
            "model": "Host OS",
            "rm": False,
            "ro": False,
            "mountpoints": [None],
            "fstype": None,
            "children": [
                {
                    "name": "sda1",
                    "path": "/dev/sda1",
                    "size": 128000000000,
                    "fstype": "ext4",
                    "mountpoints": ["/"],
                }
            ],
        },
        {
            "name": "sdb",
            "path": "/dev/sdb",
            "size": 1000000000,
            "type": "disk",
            "tran": "usb",
            "model": "Tiny USB",
            "rm": True,
            "ro": False,
            "mountpoints": [None],
            "fstype": None,
            "children": [],
        },
    ]
}


class JumpOSCtlTests(unittest.TestCase):
    def test_classify_disks_protects_root_and_small(self):
        disks = jumpos_ctl.classify_disks(SAMPLE_LSBLK)
        by_name = {d["name"]: d for d in disks}
        self.assertIn("vda", by_name)
        self.assertFalse(by_name["vda"]["protected"])
        self.assertNotIn("sr0", by_name)  # rom ignored
        self.assertTrue(by_name["sda"]["protected"])
        self.assertIn("holds_root_fs", by_name["sda"]["protection_reasons"])
        self.assertTrue(by_name["sdb"]["protected"])

    def test_partition_naming(self):
        self.assertEqual(jumpos_ctl.partition_paths("/dev/vda"), ("/dev/vda1", "/dev/vda2"))
        self.assertEqual(jumpos_ctl.partition_paths("/dev/nvme0n1"), ("/dev/nvme0n1p1", "/dev/nvme0n1p2"))

    def test_build_plan_refuses_protected_and_bios(self):
        disks = {d["name"]: d for d in jumpos_ctl.classify_disks(SAMPLE_LSBLK)}
        with self.assertRaises(ValueError):
            jumpos_ctl.build_plan(disks["sda"], "box", "tung", "Asia/Ho_Chi_Minh", 512, "UEFI", jumpos_ctl.ALPINE_DEFAULT_REPO)
        with self.assertRaises(ValueError):
            jumpos_ctl.build_plan(disks["vda"], "box", "tung", "Asia/Ho_Chi_Minh", 512, "BIOS", jumpos_ctl.ALPINE_DEFAULT_REPO)

    def test_build_plan_and_confirm_validation(self):
        disks = {d["name"]: d for d in jumpos_ctl.classify_disks(SAMPLE_LSBLK)}
        plan = jumpos_ctl.build_plan(disks["vda"], "alpine-box", "tung", "Asia/Ho_Chi_Minh", 512, "UEFI", jumpos_ctl.ALPINE_DEFAULT_REPO)
        self.assertEqual(plan["confirm_token"], "vda")
        self.assertEqual(plan["partitions"][0]["path"], "/dev/vda1")
        self.assertEqual(plan["partitions"][1]["path"], "/dev/vda2")
        jumpos_ctl.validate_confirm(plan, "vda")
        with self.assertRaises(ValueError):
            jumpos_ctl.validate_confirm(plan, "sda")

    def test_build_plan_ubuntu_and_arch(self):
        disks = {d["name"]: d for d in jumpos_ctl.classify_disks(SAMPLE_LSBLK)}
        u_plan = jumpos_ctl.build_plan(
            disks["vda"], "ubox", "tung", "UTC", 512, "UEFI",
            jumpos_ctl.UBUNTU_DEFAULT_MIRROR, distro="ubuntu",
        )
        self.assertEqual(u_plan["distro"], "ubuntu")
        self.assertEqual(u_plan["os"], "ubuntu-linux")
        self.assertEqual(u_plan["release"], "noble")
        self.assertIn("linux-image-generic", u_plan["packages"])

        a_plan = jumpos_ctl.build_plan(
            disks["vda"], "abox", "tung", "UTC", 512, "UEFI",
            jumpos_ctl.ARCH_BOOTSTRAP_URL, distro="arch",
        )
        self.assertEqual(a_plan["distro"], "arch")
        self.assertEqual(a_plan["os"], "arch-linux")
        self.assertIn("networkmanager", a_plan["packages"])

        with self.assertRaises(ValueError):
            jumpos_ctl.build_plan(
                disks["vda"], "x", "tung", "UTC", 512, "UEFI",
                jumpos_ctl.ALPINE_DEFAULT_REPO, distro="windows-xp",
            )

        # Tiny 5 GiB disk should be rejected for Ubuntu/Arch (min 10 GiB)
        tiny_ok = dict(disks["vda"], size_bytes=5 * 1024 * 1024 * 1024, size_human="5.0 GiB")
        with self.assertRaises(ValueError):
            jumpos_ctl.build_plan(tiny_ok, "u", "tung", "UTC", 512, "UEFI", jumpos_ctl.UBUNTU_DEFAULT_MIRROR, distro="ubuntu")

    def test_cli_plan_and_dry_run_apply(self):
        with tempfile.TemporaryDirectory() as tmp:
            mock_path = Path(tmp) / "lsblk.json"
            plan_path = Path(tmp) / "plan.json"
            mock_path.write_text(json.dumps(SAMPLE_LSBLK), encoding="utf-8")
            rc = jumpos_ctl.main([
                "plan",
                "--disk", "/dev/vda",
                "--hostname", "alpine-box",
                "--username", "tung",
                "--mock-lsblk", str(mock_path),
                "--force-uefi",
                "--out", str(plan_path),
            ])
            self.assertEqual(rc, 0)
            self.assertTrue(plan_path.exists())
            rc_bad = jumpos_ctl.main(["apply", "--plan", str(plan_path), "--confirm", "wrong", "--dry-run"])
            self.assertEqual(rc_bad, 1)
            rc_ok = jumpos_ctl.main(["apply", "--plan", str(plan_path), "--confirm", "vda", "--dry-run"])
            self.assertEqual(rc_ok, 0)

    def test_keep_partitions_plan_and_chainload(self):
        dual_lsblk = {
            "blockdevices": [
                {
                    "name": "nvme0n1",
                    "path": "/dev/nvme0n1",
                    "size": 512 * 1024**3,
                    "type": "disk",
                    "tran": "nvme",
                    "model": "NVMe SSD",
                    "rm": False,
                    "ro": False,
                    "mountpoints": [None],
                    "fstype": None,
                    "children": [
                        {"name": "nvme0n1p1", "path": "/dev/nvme0n1p1", "size": 100 * 1024**2, "fstype": "vfat", "mountpoints": []},
                        {"name": "nvme0n1p2", "path": "/dev/nvme0n1p2", "size": 200 * 1024**3, "fstype": "ntfs", "mountpoints": []},
                        {"name": "nvme0n1p3", "path": "/dev/nvme0n1p3", "size": 60 * 1024**3, "fstype": "ext4", "mountpoints": []},
                    ],
                }
            ]
        }
        disks = {d["name"]: d for d in jumpos_ctl.classify_disks(dual_lsblk)}
        plan = jumpos_ctl.build_plan(
            disks["nvme0n1"], "dualbox", "tung", "UTC", 512, "UEFI",
            jumpos_ctl.UBUNTU_DEFAULT_MIRROR, distro="ubuntu",
            mode="keep-partitions", efi_part="/dev/nvme0n1p1", root_part="/dev/nvme0n1p3",
        )
        self.assertEqual(plan["mode"], "keep-partitions")
        self.assertEqual(plan["confirm_token"], "nvme0n1p3")
        self.assertTrue(plan["partitions"][0]["preserve"])
        self.assertFalse(plan["partitions"][1]["preserve"])

        # Same partition rejected
        with self.assertRaises(ValueError):
            jumpos_ctl.build_plan(
                disks["nvme0n1"], "dualbox", "tung", "UTC", 512, "UEFI",
                jumpos_ctl.UBUNTU_DEFAULT_MIRROR, distro="ubuntu",
                mode="keep-partitions", efi_part="/dev/nvme0n1p1", root_part="/dev/nvme0n1p1",
            )

        # Dual-boot grub-install must NOT pass --removable (would overwrite Windows BOOTX64.EFI)
        self.assertNotIn("--removable", jumpos_ctl.grub_install_args("JumpOS-Ubuntu", True))
        self.assertIn("--removable", jumpos_ctl.grub_install_args("JumpOS-Ubuntu", False))

        # Windows chainloader added only when bootmgfw.efi exists
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            win_efi = root / "boot" / "efi" / "EFI" / "Microsoft" / "Boot" / "bootmgfw.efi"
            win_efi.parent.mkdir(parents=True, exist_ok=True)
            win_efi.write_bytes(b"EFI")
            jumpos_ctl.maybe_add_windows_chainload(root, "ABCD-1234")
            custom = (root / "etc" / "grub.d" / "40_custom").read_text(encoding="utf-8")
            self.assertIn("ABCD-1234", custom)
            self.assertIn("/EFI/Microsoft/Boot/bootmgfw.efi", custom)


if __name__ == "__main__":
    unittest.main()
