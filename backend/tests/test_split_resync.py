"""Bank re-sync with a changed amount must rescale user splits, not wipe them."""
import pytest
from sqlalchemy import select

from app import models as m
from app.db import SessionLocal
from tests.test_simplefin import bridge, connect_and_link, sync  # noqa: F401


def _setup(client, bridge, amount, shares):
    bridge.tx("chk", "s1", 2, amount, "COSTCO")
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    cats = [c["id"] for c in client.get("/api/categories").json()][:len(shares)]
    with SessionLocal() as s:
        t = s.scalar(select(m.Transaction).where(m.Transaction.external_id == "s1"))
        t.splits = [m.Split(category_id=c, amount_cents=a, memo=f"memo{i}")
                    for i, (c, a) in enumerate(zip(cats, shares))]
        s.commit()
    return cid, cats


def _state():
    with SessionLocal() as s:
        t = s.scalar(select(m.Transaction).where(m.Transaction.external_id == "s1"))
        return (t.amount_cents, [(sp.category_id, sp.amount_cents, sp.memo) for sp in t.splits],
                [tg.name for tg in t.tags])


def test_scale_up_three_way(client, bridge):
    cid, cats = _setup(client, bridge, "-60.00", [-10_00, -20_00, -30_00])
    bridge.tx("chk", "s1", 2, "-120.00", "COSTCO")
    sync(client, cid)
    amt, splits, tags = _state()
    assert amt == -120_00
    assert splits == [(cats[0], -20_00, "memo0"), (cats[1], -40_00, "memo1"), (cats[2], -60_00, "memo2")]
    assert "split-adjusted" in tags


def test_scale_down_three_way(client, bridge):
    cid, cats = _setup(client, bridge, "-60.00", [-10_00, -20_00, -30_00])
    bridge.tx("chk", "s1", 2, "-30.00", "COSTCO")
    sync(client, cid)
    amt, splits, _ = _state()
    assert [x[1] for x in splits] == [-5_00, -10_00, -15_00]
    assert [x[0] for x in splits] == cats


def test_rounding_remainder_sums_exactly(client, bridge):
    cid, _ = _setup(client, bridge, "-1.00", [-33, -33, -34])
    bridge.tx("chk", "s1", 2, "-1.01", "COSTCO")
    sync(client, cid)
    amt, splits, _ = _state()
    assert amt == -101 and sum(x[1] for x in splits) == -101
    assert all(x[1] < 0 for x in splits)
    assert max(abs(x[1] - e) for x, e in zip(splits, (-33.33, -33.33, -34.34))) < 1


def test_positive_amount_rounding(client, bridge):
    cid, _ = _setup(client, bridge, "1.00", [33, 33, 34])
    bridge.tx("chk", "s1", 2, "1.01", "COSTCO")
    sync(client, cid)
    amt, splits, _ = _state()
    assert amt == 101 and sum(x[1] for x in splits) == 101 and all(x[1] > 0 for x in splits)


def test_negative_amount_odd_split(client, bridge):
    cid, _ = _setup(client, bridge, "-10.00", [-3_33, -3_33, -3_34])
    bridge.tx("chk", "s1", 2, "-10.07", "COSTCO")
    sync(client, cid)
    amt, splits, _ = _state()
    assert amt == -10_07 and sum(x[1] for x in splits) == -10_07
    assert all(x[1] < 0 for x in splits)


def test_single_split_unchanged_behavior(client, bridge):
    bridge.tx("chk", "s1", 2, "-40.00", "SHOP")
    cid, _ = connect_and_link(client, bridge)
    sync(client, cid)
    bridge.tx("chk", "s1", 2, "-48.00", "SHOP")
    sync(client, cid)
    amt, splits, tags = _state()
    assert amt == -48_00 and len(splits) == 1 and splits[0][1] == -48_00
    assert "split-adjusted" not in tags


def test_unchanged_amount_leaves_splits_alone(client, bridge):
    cid, _ = _setup(client, bridge, "-60.00", [-10_00, -20_00, -30_00])
    before = _state()
    sync(client, cid)
    assert _state() == before
