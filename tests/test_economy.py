import time

import pytest

from database.db import Database


@pytest.fixture
async def db():
    database = Database(":memory:")
    await database.connect()
    try:
        yield database
    finally:
        await database.close()


async def test_ensure_wallet_defaults_and_idempotency(db: Database):
    row = await db.ensure_wallet(1001)
    assert row["user_id"] == 1001
    assert row["balance"] == 250
    assert row["bank"] == 0
    assert row["last_daily"] == 0
    assert row["last_work"] == 0
    assert row["streak"] == 0
    assert row["badge"] is None

    await db.add_balance(1001, 100)
    again = await db.ensure_wallet(1001)
    assert again["balance"] == 350


async def test_add_balance_and_floor_at_zero(db: Database):
    bal = await db.add_balance(2001, 500)
    assert bal == 750

    bal = await db.add_balance(2001, -200)
    assert bal == 550

    bal = await db.add_balance(2001, -9999)
    assert bal == 0


async def test_transfer_balance_paths(db: Database):
    await db.ensure_wallet(1)
    await db.ensure_wallet(2)

    assert await db.transfer_balance(1, 2, 0) is False
    assert await db.transfer_balance(1, 2, -50) is False
    assert await db.transfer_balance(1, 2, 251) is False

    assert await db.transfer_balance(1, 2, 100) is True
    assert (await db.ensure_wallet(1))["balance"] == 150
    assert (await db.ensure_wallet(2))["balance"] == 350

    # Transfer entire remaining balance
    assert await db.transfer_balance(1, 2, 150) is True
    assert (await db.ensure_wallet(1))["balance"] == 0
    assert (await db.ensure_wallet(2))["balance"] == 500


async def test_set_wallet_claim_and_invalid_field(db: Database):
    now = int(time.time())
    bal = await db.set_wallet_claim(3001, "last_daily", now, 275, streak=1)
    assert bal == 525
    row = await db.ensure_wallet(3001)
    assert row["last_daily"] == now
    assert row["streak"] == 1

    bal = await db.set_wallet_claim(3001, "last_work", now + 60, 120)
    assert bal == 645
    row = await db.ensure_wallet(3001)
    assert row["last_work"] == now + 60
    assert row["streak"] == 1

    with pytest.raises(ValueError):
        await db.set_wallet_claim(3001, "invalid_field", now, 10)


async def test_shop_inventory_and_badge(db: Database):
    uid = 4001
    await db.ensure_wallet(uid)
    assert await db.list_inventory(uid) == []

    # Insufficient balance
    assert await db.buy_item(uid, "high_roller", 5000, equip_badge="high_roller") is False
    assert await db.list_inventory(uid) == []
    assert (await db.ensure_wallet(uid))["badge"] is None

    # Valid purchase with auto-equip
    await db.add_balance(uid, 1000)
    assert await db.buy_item(uid, "minimalist", 300, equip_badge="minimalist") is True
    assert await db.list_inventory(uid) == ["minimalist"]
    row = await db.ensure_wallet(uid)
    assert row["balance"] == 950
    assert row["badge"] == "minimalist"

    # Duplicate purchase rejected
    assert await db.buy_item(uid, "minimalist", 300, equip_badge="minimalist") is False
    assert (await db.ensure_wallet(uid))["balance"] == 950

    # Purchase second item without equip_badge
    assert await db.buy_item(uid, "yapper", 500) is True
    assert await db.list_inventory(uid) == ["minimalist", "yapper"]
    assert (await db.ensure_wallet(uid))["balance"] == 450
    assert (await db.ensure_wallet(uid))["badge"] == "minimalist"

    # Switch equipped badge & clear
    await db.set_badge(uid, "yapper")
    assert (await db.ensure_wallet(uid))["badge"] == "yapper"
    await db.set_badge(uid, None)
    assert (await db.ensure_wallet(uid))["badge"] is None


async def test_top_wallets_ordering_and_limit(db: Database):
    await db.add_balance(10, 50)    # 300 total
    await db.add_balance(20, 1000)  # 1250 total
    await db.add_balance(30, 500)   # 750 total
    await db.ensure_wallet(40)
    await db.conn.execute("UPDATE eco_wallets SET bank = 2000 WHERE user_id = 40")  # 2250 total
    await db.conn.commit()
    await db.set_badge(40, "high_roller")

    top2 = await db.top_wallets(limit=2)
    assert len(top2) == 2
    assert [r["user_id"] for r in top2] == [40, 20]
    assert top2[0]["badge"] == "high_roller"
    assert top2[0]["balance"] + top2[0]["bank"] == 2250

    all_top = await db.top_wallets(limit=10)
    assert [r["user_id"] for r in all_top] == [40, 20, 30, 10]
