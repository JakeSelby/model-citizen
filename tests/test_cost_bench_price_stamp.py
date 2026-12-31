"""Every replay row names the price table its costs were priced at, pair or not, so a comparison
can refuse two runs priced at different rates or at rates nobody recorded (#1367)."""
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from test_cost_bench import BENCH
from test_cost_bench_tags import FakeArms, fake_replay, harness_repo, replay_args


class PriceStampTests(unittest.TestCase):
    def test_a_replay_that_is_not_a_pair_stamps_every_row_with_its_price_table(self):
        with tempfile.TemporaryDirectory() as tmp:
            repo = harness_repo(Path(tmp) / "repo")
            fake, seen, rows = FakeArms(), [], []

            def replay(tasks, opts, launch=None, out=None):
                # The real runner builds each row from `opts["stamp"]`, as this fake does.
                seen.append(opts)
                produced, stopped = fake_replay(tasks, opts, launch, out)
                rows.extend(produced)
                return produced, stopped

            with mock.patch.object(BENCH, "ROOT", repo), \
                    mock.patch.object(BENCH.arms, "build_arm", fake.build_arm), \
                    mock.patch.object(BENCH.arms, "egress", fake.egress), \
                    mock.patch.object(BENCH, "replay", replay), \
                    mock.patch.dict(os.environ, {"CLAUDE_CODE_OAUTH_TOKEN": "t"}), \
                    redirect_stdout(StringIO()), redirect_stderr(StringIO()):
                code = BENCH.cmd_replay(replay_args(tmp))
            self.assertEqual(code, 0)
            self.assertEqual(len(seen), 1)
            self.assertNotIn("pair", seen[0])
            expected = BENCH.replay_pair.sha256(repo / "policy" / "prices.json")
            self.assertEqual(seen[0]["stamp"]["prices_sha256"], expected)
            self.assertTrue(rows)
            self.assertEqual({row.get("prices_sha256") for row in rows}, {expected})


if __name__ == "__main__":
    unittest.main()
