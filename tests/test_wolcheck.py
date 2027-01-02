"""Card 22 (wolcheck): fixed tests by the lead reviewer (Claude, 2027-01-01). Do not change them."""
import unittest

from aistation import wolcheck as w

ETH = """Settings for enp5s0:
\tSupported ports: [ TP ]
\tSpeed: 1000Mb/s
\tSupports Wake-on: pumbg
\tWake-on: d
\tLink detected: yes
"""
ETH_ON = ETH.replace("Wake-on: d", "Wake-on: g")
NM_FULL = "connection.id:                          Wired connection 1\n802-3-ethernet.wake-on-lan:             magic\n802-3-ethernet.mtu:                     auto\n"

P1 = ("the network card doesn't support magic-packet wake (ethtool shows no 'g' in Supports Wake-on): "
      "check the BIOS (Wake on PCI-E, ErP off)")


class Ethtool(unittest.TestCase):
    def test_both_values(self):
        self.assertEqual(w.ethtool(ETH), {"supports": "pumbg", "wake_on": "d"})

    def test_supports_is_not_read_as_wake_on(self):
        self.assertEqual(w.ethtool("\tSupports Wake-on: pg\n"), {"supports": "pg", "wake_on": ""})

    def test_missing_and_odd(self):
        self.assertEqual(w.ethtool(""), {"supports": "", "wake_on": ""})
        self.assertEqual(w.ethtool(None), {"supports": "", "wake_on": ""})


class Nmcli(unittest.TestCase):
    def test_terse_and_full(self):
        self.assertEqual(w.nmcli("magic\n"), "magic")
        self.assertEqual(w.nmcli("magic, unicast"), "magic,unicast")
        self.assertEqual(w.nmcli(NM_FULL), "magic")
        self.assertEqual(w.nmcli("default"), "default")

    def test_nothing(self):
        self.assertEqual(w.nmcli(""), "")
        self.assertEqual(w.nmcli(3), "")


class Check(unittest.TestCase):
    def test_ready(self):
        self.assertEqual(w.check(ETH_ON, "magic", "enabled\n"), {"ready": True, "problems": []})

    def test_every_problem_in_order(self):
        r = w.check(ETH.replace("pumbg", "pumb"), "default", "disabled\n")
        self.assertFalse(r["ready"])
        self.assertEqual(r["problems"], [
            P1,
            "NetworkManager doesn't keep it on (wake-on-lan: default): nmcli connection modify <conn> "
            "802-3-ethernet.wake-on-lan magic",
            "the card's PCI device may not wake the machine (power/wakeup: disabled): enable it (a udev rule keeps it)"])

    def test_wake_on_off(self):
        self.assertEqual(w.check(ETH, "magic", "enabled")["problems"],
                         ["wake on magic packet is off (Wake-on: d): turn it on with ethtool -s <iface> wol g"])

    def test_unknowns(self):
        r = w.check("", "", "")
        self.assertEqual(r["problems"][0], P1)
        self.assertIn("(wake-on-lan: unknown)", r["problems"][1])
        self.assertIn("(power/wakeup: unknown)", r["problems"][2])
        self.assertEqual(len(r["problems"]), 3)
        self.assertEqual(len(w.check(None, None, None)["problems"]), 3)

    def test_magic_among_others(self):
        self.assertEqual(w.check(ETH_ON, "magic, unicast", "enabled"), {"ready": True, "problems": []})


if __name__ == "__main__":
    unittest.main()
