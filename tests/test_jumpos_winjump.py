import importlib.util
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WINJUMP_PATH = ROOT / "bin" / "jumpos-winjump"

loader = importlib.machinery.SourceFileLoader("jumpos_winjump", str(WINJUMP_PATH))
spec = importlib.util.spec_from_loader(loader.name, loader)
winjump = importlib.util.module_from_spec(spec)
loader.exec_module(winjump)


class JumpOSWinJumpTests(unittest.TestCase):
    def test_needs_wim_split(self):
        self.assertFalse(winjump.needs_wim_split(3 * 1024**3))
        self.assertFalse(winjump.needs_wim_split(4 * 1024**3 - 1))
        self.assertTrue(winjump.needs_wim_split(4 * 1024**3))

    def test_parse_disk_and_part(self):
        self.assertEqual(winjump.parse_disk_and_part("/dev/sda3"), ("/dev/sda", 3))
        self.assertEqual(winjump.parse_disk_and_part("/dev/nvme0n1p4"), ("/dev/nvme0n1", 4))
        with self.assertRaises(ValueError):
            winjump.parse_disk_and_part("/dev/sda")

    def test_parse_efibootmgr_created_num(self):
        out = (
            "BootCurrent: 0001\n"
            "Boot0001* Ubuntu\n"
            "Boot000A* JumpOS Windows Setup\n"
        )
        self.assertEqual(winjump.parse_efibootmgr_created_num(out), "000A")

    def test_build_windows_wlan_xml_wpa2_and_open(self):
        xml = winjump.build_windows_wlan_xml("Cafe & <Home>", "Pass<123>&!")
        self.assertIn("<name>Cafe &amp; &lt;Home&gt;</name>", xml)
        self.assertIn("<authentication>WPA2PSK</authentication>", xml)
        self.assertIn("<keyMaterial>Pass&lt;123&gt;&amp;!</keyMaterial>", xml)

        open_xml = winjump.build_windows_wlan_xml("GuestWifi", None)
        self.assertIn("<authentication>open</authentication>", open_xml)
        self.assertNotIn("<keyMaterial>", open_xml)

    def test_build_setup_complete_cmd_self_deletes(self):
        cmd = winjump.build_setup_complete_cmd()
        self.assertIn("netsh wlan add profile", cmd)
        self.assertIn('del /f /q "%WXML%"', cmd)


if __name__ == "__main__":
    unittest.main()
