"""Recomp Achievements: the list, the trophy list and the runtime's event table agree."""
import json
import re
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'launcher'))
import bbport_trophies as trophies  # noqa: E402

GRADE_POINTS = {trophies.GOLD: 25, trophies.SILVER: 10, trophies.BRONZE: 5}


class AchievementsTest(unittest.TestCase):
    def setUp(self):
        self.list = json.loads((ROOT / 'docs' / 'bloodborne-achievements.json').read_text(encoding='utf-8'))
        self.achievements = {a['id']: a for a in self.list['achievements']}
        source = (ROOT / 'src' / 'runtime_achievements.c').read_text(encoding='utf-8')
        self.table = {int(i): name for i, name in re.findall(r'\[(\d+)\]="([a-z0-9_]+)"', source)}

    def test_header(self):
        self.assertEqual((self.list['format'], self.list['source']), (1, 'events'))

    def test_every_trophy_but_the_platinum_is_there_with_its_official_text(self):
        self.assertEqual(set(self.achievements), set(trophies.BY_ID) - {trophies.PLATINUM_ID})
        for trophy_id, achievement in self.achievements.items():
            _, name, description, grade, group = trophies.BY_ID[trophy_id]
            self.assertEqual((achievement['title'], achievement['description']), (name, description))
            self.assertEqual(achievement['points'], GRADE_POINTS[grade])
            self.assertEqual(bool(achievement.get('bonus')), group == trophies.DLC)

    def test_runtime_table_is_the_lists_events(self):
        self.assertEqual(self.table, {i: a['event'] for i, a in self.achievements.items()})
        self.assertEqual(len(set(self.table.values())), len(self.table))

    def test_endings_are_the_wins(self):
        self.assertEqual({i for i, a in self.achievements.items() if a.get('type') == 'win'}, {1, 2, 3})


if __name__ == '__main__':
    unittest.main()
