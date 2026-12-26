import io
import tarfile
import tempfile
import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import jumpos_launcher as jl


class JumpOSLauncherTests(unittest.TestCase):
    def test_parse_apk_links(self):
        html = """
        <html><body>
        <a href="../">../</a>
        <a href="APKINDEX.tar.gz">APKINDEX.tar.gz</a>
        <a href="python3-3.14.11-r0.apk">python3-3.14.11-r0.apk</a>
        <a href="busybox-1.38.0-r13.apk">busybox-1.38.0-r13.apk</a>
        <a href="notes.txt">notes.txt</a>
        <a href="sub/bad.apk">sub/bad.apk</a>
        </body></html>
        """
        self.assertEqual(
            jl.parse_apk_links(html),
            ["APKINDEX.tar.gz", "python3-3.14.11-r0.apk", "busybox-1.38.0-r13.apk"],
        )

    def test_parse_sha256sums(self):
        raw = (
            "8a2820a03c4822725e6eb4b774739c1420b3f541699077e54ea1b2489b334c10  jumpos-v0.1.iso\n"
            "ef973e0d4b145af6951ede1478c3ec5b43174b874cdf443713ebff0cd5e76f1b *vmlinuz-lts\n"
        )
        parsed = jl.parse_sha256sums(raw)
        self.assertEqual(parsed["jumpos-v0.1.iso"], "8a2820a03c4822725e6eb4b774739c1420b3f541699077e54ea1b2489b334c10")
        self.assertEqual(parsed["vmlinuz-lts"], "ef973e0d4b145af6951ede1478c3ec5b43174b874cdf443713ebff0cd5e76f1b")

    def test_parse_bcd_guid(self):
        out = "The entry was successfully copied to {3f2504e0-4f89-11d3-9a0c-0305e82c3301}."
        self.assertEqual(jl.parse_bcd_guid(out), "{3f2504e0-4f89-11d3-9a0c-0305e82c3301}")
        self.assertIsNone(jl.parse_bcd_guid("no guid here"))

    def test_parse_bitlocker_status(self):
        on, _ = jl.parse_bitlocker_status("Conversion Status: Fully Encrypted\nProtection Status: Protection On")
        self.assertTrue(on)
        off, _ = jl.parse_bitlocker_status("Conversion Status: Fully Decrypted\nProtection Status: Protection Off")
        self.assertFalse(off)

    def test_validate_checks(self):
        ok_info = {
            "admin": True,
            "uefi": True,
            "uefi_msg": "UEFI",
            "secure_boot_on": False,
            "secure_boot_msg": "OFF",
            "bitlocker_on": False,
            "bitlocker_msg": "OFF",
            "c_free_bytes": 10 * 1024 * 1024 * 1024,
            "c_free_human": "10.0 GiB",
        }
        self.assertEqual(jl.validate_checks(ok_info), [])

        bad = dict(ok_info, admin=False, uefi=False, secure_boot_on=True, bitlocker_on=True, c_free_bytes=1024)
        errs = jl.validate_checks(bad)
        self.assertEqual(len(errs), 5)

    def test_generate_grub_cfg(self):
        cfg = jl.generate_grub_cfg()
        self.assertIn("set timeout=2", cfg)
        self.assertIn("/EFI/JumpOS/vmlinuz-lts", cfg)
        self.assertIn("/EFI/JumpOS/initramfs-lts", cfg)
        self.assertIn("jumpos_nousb=1", cfg)
        self.assertIn("ntfs3", cfg)
        self.assertIn("modloop=JumpOS/modloop-lts", cfg)

    def test_default_server_points_to_github_releases(self):
        self.assertEqual(
            jl.DEFAULT_SERVER,
            "https://github.com/CodeToiLam/JumpOS/releases/latest/download",
        )

    def test_extract_apks_tar_safe_and_blocks_traversal(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            good_tar = root / "apks.tar.gz"
            with tarfile.open(good_tar, "w:gz") as tf:
                data = b"repo\n"
                info = tarfile.TarInfo("apks/.boot_repository")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            out = root / "dst"
            out.mkdir()
            jl.extract_apks_tar(good_tar, out)
            self.assertTrue((out / "apks" / ".boot_repository").exists())

            bad_tar = root / "bad.tar.gz"
            with tarfile.open(bad_tar, "w:gz") as tf:
                data = b"evil"
                info = tarfile.TarInfo("../evil.txt")
                info.size = len(data)
                tf.addfile(info, io.BytesIO(data))
            with self.assertRaises(RuntimeError):
                jl.extract_apks_tar(bad_tar, out)

    def test_wifi_handoff_parsing_and_pbkdf2_no_plaintext(self):
        if_out = """
Name                   : Wi-Fi
State                  : connected
SSID                   : MyHome"Net
BSSID                  : aa:bb:cc:dd:ee:ff
"""
        self.assertEqual(jl.parse_connected_wifi_ssid(if_out), 'MyHome"Net')

        wpa_prof = """
    Authentication         : WPA2-Personal
    Key Content            : SuperSecretWiFiPass!
"""
        psk, ok = jl.parse_wifi_profile_key(wpa_prof)
        self.assertTrue(ok)
        self.assertEqual(psk, "SuperSecretWiFiPass!")
        conf = jl.build_wpa_supplicant_conf('MyHome"Net', psk)
        self.assertIn('ssid="MyHome\\"Net"', conf)
        self.assertNotIn("SuperSecretWiFiPass!", conf)
        self.assertRegex(conf, r"psk=[0-9a-f]{64}")

        open_prof = "    Authentication         : Open\n"
        opsk, ook = jl.parse_wifi_profile_key(open_prof)
        self.assertTrue(ook)
        self.assertIsNone(opsk)
        self.assertIn("key_mgmt=NONE", jl.build_wpa_supplicant_conf("Guest", None))

        ent_prof = "    Authentication         : WPA2-Enterprise\n"
        epsk, eok = jl.parse_wifi_profile_key(ent_prof)
        self.assertFalse(eok)
        self.assertIsNone(epsk)


if __name__ == "__main__":
    unittest.main()
