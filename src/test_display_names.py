"""Run from src: python -m unittest test_display_names."""
import unittest
from display_names import native_display_name, selection_names


class DisplayNames(unittest.TestCase):
    def test_faction_mapping_ignores_order_and_account_id(self):
        self.assertEqual(selection_names({'Faction':'Zombies','PlayerName':'Tom','PlayerId':'123'}, {'Faction':'Plants','PlayerName':'Bob','PlayerId':'456'}), {'Plants':'Bob','Zombies':'Tom'})

    def test_invalid_and_missing(self):
        self.assertIsNone(native_display_name({'PlayerName':42}))
        self.assertEqual(selection_names({'Faction':'Plants','PlayerId':'123'}), {})
        self.assertIsNone(native_display_name({'PlayerName':'\n\u2028'}))

    def test_bounded_printable(self):
        self.assertEqual(native_display_name({'PlayerName':'  B\x00ob\n  '}), 'Bob')
        self.assertEqual(native_display_name({'PlayerName':'é'*40}), 'é'*32)
