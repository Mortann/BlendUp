from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from blendup.core.bake import bake_groups, bake_helpers, name_role, organize_selection, texture_stem


class Mesh(dict):
    type = "MESH"
    users_collection = ()

    def __init__(self, name, **props):
        super().__init__(props)
        self.name = name

    __hash__ = object.__hash__
    __eq__ = object.__eq__
    __ne__ = object.__ne__


class BakeTests(unittest.TestCase):
    def test_existing_and_explicit_names(self):
        low, high, detail = Mesh("Plastron"), Mesh("Plastron_High"), Mesh("Plastron_HIGH.001")
        group = bake_groups([low, high, detail])["plastron"]
        self.assertEqual(group["LOW"], [low])
        self.assertEqual(group["HIGH"], [high, detail])
        self.assertEqual(bake_helpers([low, high, detail]), {high, detail})
        self.assertEqual(name_role("Étagère_LOW"), ("Étagère", "LOW"))

    def test_explicit_properties_survive_renaming(self):
        low = Mesh("Edited", blendup_bake_role="LOW", blendup_bake_pair="Armor")
        high = Mesh("Sculpt", blendup_bake_role="HIGH", blendup_bake_pair="Armor")
        self.assertEqual(bake_groups([low, high])["armor"]["HIGH"], [high])
        self.assertEqual(bake_helpers([low, high]), {high})

    def test_lone_high_is_not_removed_from_ordinary_assets(self):
        high = Mesh("Temple_HIGH")
        self.assertEqual(bake_helpers([high]), set())

    def test_organizing_keeps_low_high_and_cage_even_when_high_is_active(self):
        low, high, cage = Mesh("Plastron"), Mesh("Plastron_HIGH"), Mesh("Plastron_CAGE")
        detail = Mesh("Détails")
        selection = [low, high, cage, detail]
        self.assertEqual(organize_selection(high, selection, bake_groups(selection)),
                         ("Plastron", low, [high, detail]))

    def test_mixing_established_pairs_is_rejected(self):
        selection = [Mesh("Shield_LOW"), Mesh("Armor_HIGH", blendup_bake_role="HIGH", blendup_bake_pair="Armor")]
        with self.assertRaisesRegex(ValueError, "plusieurs paires"):
            organize_selection(selection[0], selection, bake_groups(selection))

    def test_unpaired_high_cannot_become_low_by_selection_order(self):
        low, high = Mesh("Armure"), Mesh("Sculpt_HIGH")
        selection = [low, high]
        with self.assertRaisesRegex(ValueError, "LOW"):
            organize_selection(high, selection, bake_groups(selection))
        self.assertEqual(organize_selection(low, selection, bake_groups(selection)), ("Armure", low, [high]))

    def test_paths_remain_single_filename(self):
        self.assertEqual(texture_stem("../Étagère:HIGH"), "_Étagère_HIGH")
        with self.assertRaises(ValueError):
            texture_stem(" . ")
