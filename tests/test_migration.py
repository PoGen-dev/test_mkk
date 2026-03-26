import importlib.util
from pathlib import Path
from unittest.mock import Mock

module_path = (
    Path(__file__).resolve().parents[1]
    / "alembic"
    / "versions"
    / "0001_create_payments_and_outbox.py"
)
spec = importlib.util.spec_from_file_location("test_migration_module", module_path)
migration = importlib.util.module_from_spec(spec)
assert spec is not None and spec.loader is not None
spec.loader.exec_module(migration)


def test_upgrade_and_downgrade(monkeypatch) -> None:
    bind = object()
    created_tables: list[str] = []
    created_indexes: list[str] = []
    dropped_tables: list[str] = []
    dropped_indexes: list[str] = []
    payment_create = Mock()
    currency_create = Mock()
    outbox_create = Mock()
    payment_drop = Mock()
    currency_drop = Mock()
    outbox_drop = Mock()

    monkeypatch.setattr(migration.op, "get_bind", lambda: bind)
    monkeypatch.setattr(
        migration.op,
        "create_table",
        lambda name, *args, **kwargs: created_tables.append(name),
    )
    monkeypatch.setattr(
        migration.op,
        "create_index",
        lambda name, table_name, *args, **kwargs: created_indexes.append(
            f"{table_name}:{name}"
        ),
    )
    monkeypatch.setattr(
        migration.op, "drop_table", lambda name: dropped_tables.append(name)
    )
    monkeypatch.setattr(
        migration.op,
        "drop_index",
        lambda name, table_name=None: dropped_indexes.append(f"{table_name}:{name}"),
    )
    monkeypatch.setattr(migration.payment_status, "create", payment_create)
    monkeypatch.setattr(migration.currency, "create", currency_create)
    monkeypatch.setattr(migration.outbox_status, "create", outbox_create)
    monkeypatch.setattr(migration.payment_status, "drop", payment_drop)
    monkeypatch.setattr(migration.currency, "drop", currency_drop)
    monkeypatch.setattr(migration.outbox_status, "drop", outbox_drop)
    migration.upgrade()
    migration.downgrade()

    assert migration.revision == "0001_create_payments_and_outbox"
    assert migration.down_revision is None
    assert created_tables == ["payments", "outbox"]
    assert "payments:ix_payments_idempotency_key" in created_indexes
    assert "outbox:ix_outbox_status_created_at" in created_indexes
    assert dropped_tables == ["outbox", "payments"]
    assert "outbox:ix_outbox_status_created_at" in dropped_indexes
    assert "payments:ix_payments_idempotency_key" in dropped_indexes

    payment_create.assert_called_once_with(bind, checkfirst=True)
    currency_create.assert_called_once_with(bind, checkfirst=True)
    outbox_create.assert_called_once_with(bind, checkfirst=True)
    outbox_drop.assert_called_once_with(bind, checkfirst=True)
    currency_drop.assert_called_once_with(bind, checkfirst=True)
    payment_drop.assert_called_once_with(bind, checkfirst=True)
