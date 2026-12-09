"""Offline unit tests for set_group_ringtones.py classification logic.
No network access; run with: python -m unittest test_set_group_ringtones -v

Group/tone names used here (Family, VIP, Chimes, Marimba, Night Owl, ...) are
generic examples, not tied to any real groups_config.py.
"""
import unittest

import carddav as cd
import set_group_ringtones as sg

VCARD_ITEM_GROUPED = (
    "BEGIN:VCARD\r\n"
    "VERSION:3.0\r\n"
    "FN:Someone\r\n"
    "item1.TEL;TYPE=pref:+31 6 12345678\r\n"
    "item1.X-ABLabel:_$!<Mobile>!$_\r\n"
    "EMAIL;TYPE=HOME:Someone@Example.com\r\n"
    "END:VCARD\r\n"
)


class TestIdentityKeys(unittest.TestCase):
    def test_item_grouped_tel_is_found(self):
        keys = sg.extract_identity_keys(VCARD_ITEM_GROUPED)
        self.assertIn("tel:31612345678", keys)
        self.assertIn("tel:612345678", keys)  # last-9 variant

    def test_email_is_lowercased(self):
        keys = sg.extract_identity_keys(VCARD_ITEM_GROUPED)
        self.assertIn("mail:someone@example.com", keys)

    def test_short_phone_fragment_ignored(self):
        text = "BEGIN:VCARD\r\nFN:X\r\nTEL:123\r\nEND:VCARD\r\n"
        keys = sg.extract_identity_keys(text)
        self.assertEqual(keys, set())


class TestNormalize(unittest.TestCase):
    def test_phone_strips_formatting(self):
        self.assertEqual(sg.normalize_phone("+31 (6) 12-34-5678"), "31612345678")

    def test_email_strips_and_lowers(self):
        self.assertEqual(sg.normalize_email("  Foo@Bar.COM "), "foo@bar.com")


class TestToneNormalization(unittest.TestCase):
    def test_google_vs_icloud_quoting_match(self):
        google_line = "X-ACTIVITY-ALERT:type=call\\,snd=system\\:Chimes"
        icloud_line = "X-ACTIVITY-ALERT:type=call\\,snd=system:Chimes"
        self.assertEqual(cd.alert_tone_value(google_line), cd.alert_tone_value(icloud_line))

    def test_quoted_multiword_tone(self):
        line = 'X-ACTIVITY-ALERT:type=call\\,snd="system\\:Night Owl"'
        self.assertEqual(cd.alert_tone_value(line), "system:night owl")

    def test_vib_suffix_ignored(self):
        with_vib = "X-ACTIVITY-ALERT:type=call\\,snd=system\\:Marimba\\,vib=Alert"
        without_vib = "X-ACTIVITY-ALERT:type=call\\,snd=system\\:Marimba"
        self.assertEqual(cd.alert_tone_value(with_vib), cd.alert_tone_value(without_vib))


class TestClassify(unittest.TestCase):
    def test_not_in_any_group(self):
        action, group = sg.classify(None, None, None, set())
        self.assertEqual((action, group), ("untouched", None))

    def test_no_ringtone_line_is_set(self):
        action, group = sg.classify(None, "Family", "system:chimes", {"system:chimes"})
        self.assertEqual((action, group), ("set", "Family"))

    def test_already_correct_is_unchanged(self):
        action, group = sg.classify("system:chimes", "Family", "system:chimes", {"system:chimes"})
        self.assertEqual((action, group), ("unchanged", "Family"))

    def test_old_group_tone_is_update(self):
        # contact has another group's tone but now matches Family (moved groups)
        action, group = sg.classify(
            "system:night owl", "Family", "system:chimes",
            {"system:chimes", "system:night owl"})
        self.assertEqual((action, group), ("update", "Family"))

    def test_hand_set_tone_is_skip(self):
        action, group = sg.classify(
            "system:bulletin", "Family", "system:chimes",
            {"system:chimes", "system:marimba"})
        self.assertEqual((action, group), ("skip", "Family"))


class TestEffectiveHistory(unittest.TestCase):
    def test_appends_current_if_missing(self):
        history = {"Family": ["system:old-tone"]}
        eff = sg.effective_history(history, "Family", "system:chimes")
        self.assertEqual(eff, ["system:old-tone", "system:chimes"])

    def test_no_duplicate_when_current_already_present(self):
        history = {"Family": ["system:chimes"]}
        eff = sg.effective_history(history, "Family", "system:chimes")
        self.assertEqual(eff, ["system:chimes"])

    def test_missing_group_starts_empty(self):
        eff = sg.effective_history({}, "VIP", "system:bulletin")
        self.assertEqual(eff, ["system:bulletin"])


class TestResolveGroup(unittest.TestCase):
    ALL_GROUPS = [
        {"resourceName": "contactGroups/family", "formattedName": "Family"},
        {"resourceName": "contactGroups/friends", "formattedName": "Friends"},
        {"resourceName": "contactGroups/abc123", "formattedName": "VIP"},
    ]

    def test_resolve_by_resource_name(self):
        rn = sg.resolve_group_resource_name({"resourceName": "contactGroups/family"}, self.ALL_GROUPS)
        self.assertEqual(rn, "contactGroups/family")

    def test_resolve_by_name_case_insensitive(self):
        rn = sg.resolve_group_resource_name({"name": "vip"}, self.ALL_GROUPS)
        self.assertEqual(rn, "contactGroups/abc123")

    def test_missing_resource_name_fails_loudly(self):
        with self.assertRaises(SystemExit):
            sg.resolve_group_resource_name({"resourceName": "contactGroups/nope"}, self.ALL_GROUPS)

    def test_missing_name_fails_loudly(self):
        with self.assertRaises(SystemExit):
            sg.resolve_group_resource_name({"name": "nonexistent"}, self.ALL_GROUPS)

    def test_ambiguous_name_fails_loudly(self):
        groups = self.ALL_GROUPS + [{"resourceName": "contactGroups/dup", "formattedName": "VIP"}]
        with self.assertRaises(SystemExit):
            sg.resolve_group_resource_name({"name": "vip"}, groups)


if __name__ == "__main__":
    unittest.main()
