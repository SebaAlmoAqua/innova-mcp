import json
from decimal import Decimal

from innova_reader.report_engine import aggregate_orders_by_lot


def test_aggregate_orders_by_lot_accumulates_decimal_amounts():
    rows = [
        {
            "sourcelot": 501,
            "order": 1,
            "order_code": "OC-1",
            "amount": Decimal("100.10"),
            "curamount": Decimal("20.20"),
            "pndamount": Decimal("79.90"),
        },
        {
            "sourcelot": 501,
            "order": 1,
            "order_code": "OC-1",
            "amount": Decimal("200.20"),
            "curamount": Decimal("30.05"),
            "pndamount": Decimal("170.15"),
        },
    ]

    aggregated = aggregate_orders_by_lot(rows)

    assert len(aggregated) == 1
    row = aggregated[0]
    assert row["total_amount"] == 300.3
    assert row["total_curamount"] == 50.25
    assert row["total_pndamount"] == 250.05
    assert type(row["total_amount"]) is float
    assert type(row["total_curamount"]) is float
    assert type(row["total_pndamount"]) is float


def test_aggregate_orders_by_lot_avoids_float_drift():
    rows = [
        {
            "sourcelot": 502,
            "order": 1,
            "order_code": "OC-2",
            "amount": 0.1,
            "curamount": 0.1,
            "pndamount": 0.1,
        },
        {
            "sourcelot": 502,
            "order": 2,
            "order_code": "OC-3",
            "amount": 0.2,
            "curamount": 0.2,
            "pndamount": 0.2,
        },
    ]

    aggregated = aggregate_orders_by_lot(rows)

    row = aggregated[0]
    assert row["total_amount"] == 0.3
    assert row["total_curamount"] == 0.3
    assert row["total_pndamount"] == 0.3


def test_aggregate_orders_by_lot_mixed_realistic_inputs_and_json_output():
    rows = [
        {
            "sourcelot": 601,
            "order": 11,
            "order_code": "A-1",
            "amount": Decimal("12.35"),
            "curamount": 1,
            "pndamount": Decimal("10.25"),
        },
        {
            "sourcelot": 601,
            "order": 11,
            "order_code": "A-1",
            "amount": 0.1,
            "curamount": None,
            "pndamount": 0.2,
        },
        {
            "sourcelot": 601,
            "order": 12,
            "order_code": "A-2",
            "amount": 7,
            "curamount": True,
            "pndamount": "ignored",
        },
        {
            "sourcelot": 602,
            "order": 13,
            "order_code": "B-1",
            "amount": None,
            "curamount": None,
        },
        {
            "sourcelot": None,
            "order": 14,
            "order_code": "SKIP",
            "amount": Decimal("999.99"),
            "curamount": 1,
            "pndamount": 1,
        },
    ]

    aggregated = aggregate_orders_by_lot(rows)

    assert [row["lot"] for row in aggregated] == [601, 602]
    first = aggregated[0]
    assert first["line_count"] == 3
    assert first["order_count"] == 2
    assert first["total_amount"] == 19.45
    assert first["total_curamount"] == 1
    assert first["total_pndamount"] == 10.45
    assert type(first["total_curamount"]) is int
    second = aggregated[1]
    assert second["line_count"] == 1
    assert second["total_amount"] == 0
    assert second["total_curamount"] == 0
    assert second["total_pndamount"] == 0
    assert all(type(second[key]) is int for key in ("total_amount", "total_curamount", "total_pndamount"))
    encoded = json.dumps(aggregated)
    decoded = json.loads(encoded)
    assert decoded[0]["total_amount"] == 19.45
    assert decoded[1]["total_amount"] == 0


def test_aggregate_orders_by_lot_preserves_integer_totals():
    rows = [
        {
            "sourcelot": 701,
            "order": 1,
            "order_code": "C-1",
            "amount": 10,
            "curamount": 2,
            "pndamount": 8,
        },
        {
            "sourcelot": 701,
            "order": 2,
            "order_code": "C-2",
            "amount": 12,
            "curamount": 1,
            "pndamount": 11,
        },
    ]

    row = aggregate_orders_by_lot(rows)[0]

    assert row["total_amount"] == 22
    assert row["total_curamount"] == 3
    assert row["total_pndamount"] == 19
    assert type(row["total_amount"]) is int
    assert type(row["total_curamount"]) is int
    assert type(row["total_pndamount"]) is int
