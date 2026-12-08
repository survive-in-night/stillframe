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

def test_similar_reference_portraits_do_not_fill_opening():
    from sequence_mix import opening_sequence
    photos = [dict(id=str(i), position=i, visual="0123456789abcdef", scene="portrait",
                   importance=.95, subject_priority=.99) for i in range(8)]
    rng = random.Random(64)
    photos.extend(dict(id=str(i), position=i, visual=format(rng.getrandbits(64), "016x"),
                       scene=str(i), importance=.85, subject_priority=.89) for i in range(8, 18))
    opening = opening_sequence(photos, "0", {"0","1","2","3"}, lambda pid: pid=="8")
    assert opening[0]=="0" and len(opening)==6
    assert all(int(pid)>8 for pid in opening[1:])
