from datetime import datetime
import unittest

from courtside.evals.semantic_retrieval import available_ids, hybrid_search


class ReportEligibilityTest(unittest.TestCase):
    def test_only_latest_visible_report_for_each_player_and_game_is_ranked(self):
        game = ('austinreaves', 'LAL@ATL', '2026-11-09')
        documents = {
            'early': {'published_at': '2026-11-09T16:00:00-05:00', 'player_game': game},
            'late': {'published_at': '2026-11-09T18:15:00-05:00', 'player_game': game},
            'news': {'published_at': '2026-11-09T20:30:00+00:00'},
            'next_game': {
                'published_at': '2026-11-09T16:00:00-05:00',
                'player_game': ('austinreaves', 'LAL@MIL', '2026-11-11'),
            },
        }
        cases = {
            '2026-11-09T17:00:00-05:00': {'early', 'news', 'next_game'},
            '2026-11-09T18:15:00-05:00': {'late', 'news', 'next_game'},
        }
        for cutoff, expected in cases.items():
            with self.subTest(cutoff=cutoff):
                self.assertEqual(set(available_ids(documents, datetime.fromisoformat(cutoff))), expected)
        cutoff = datetime.fromisoformat('2026-11-09T18:15:00-05:00')
        self.assertEqual(set(available_ids(documents, cutoff, '2026-11-09')), {'late', 'news'})

    def test_hybrid_ranks_shared_matches_first_and_handles_empty_keywords(self):
        self.assertEqual(
            hybrid_search(['keyword', 'shared'], ['semantic', 'shared', 'other'])[0],
            'shared',
        )
        self.assertEqual(hybrid_search([], ['one', 'two', 'three', 'four']), ['one', 'two', 'three'])
