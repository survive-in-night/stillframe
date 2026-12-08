import random
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "backend"))
from sequence_mix import mixed_order


@pytest.mark.parametrize("count", [200, 2000])
def test_shoot_wide_insertion_preserves_existing_story(count):
    rng = random.Random(42)
    hashes = [rng.getrandbits(64) for _ in range(12)]
    photos = [
        dict(id=str(i), scene=str(i // 12), color=[[i % 255, 128, 45]],
             hash=hashes[(i // 8) % len(hashes)])
        for i in range(count)
    ]
    existing = mixed_order(photos[:-20], [])
    order = mixed_order(photos, existing)
    assert sorted(order) == sorted(p["id"] for p in photos)
    assert [pid for pid in order if int(pid) < count - 20] == existing
    assert mixed_order(photos, order) == order
    repeats = sum(photos[int(a)]["hash"] == photos[int(b)]["hash"]
                  for a, b in zip(order, order[1:]))
    assert repeats < count // 10
