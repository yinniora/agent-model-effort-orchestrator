"""Replay synthetic data in memory. No real catalogs or network required."""

import sys
import tempfile
import unittest
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "bin"))
import agent_leaderboards as lb


class Evidence(unittest.TestCase):
    def test_expired_or_invalid_snapshot_is_ignored(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            now=datetime.now(timezone.utc)
            path=root/"leaderboard-AA.json"
            path.write_text("not JSON")
            self.assertFalse(lb.snapshots(root,now))
            source,version=lb.SOURCES["AA"]
            path.write_text(json.dumps(dict(source=source,version=version,fetched_at=now.isoformat(),models={})))
            self.assertIn("AA",lb.snapshots(root,now))
            self.assertFalse(lb.snapshots(root,now+timedelta(days=8)))
            self.assertFalse(lb.snapshots(root,now-timedelta(days=1)))

    def test_unreported_does_not_establish_effort(self):
        model=dict(name="Example",is_meta_router=False,is_legacy=False,
            reasoning={"options":["low"]},benchmark_key="example",benchmark_freshness="FRESH",
            leaderboards={"AA":{"Index":{"?":{"score":1,"rank":1,"total":1}}}})
        [row]=lb.coverage(dict(providers=[dict(instanceId="demo",models=[model])]))
        self.assertFalse(row["matched"])
        self.assertEqual(row["missing"],["low"])
        self.assertIn("unreported",row["flags"])
