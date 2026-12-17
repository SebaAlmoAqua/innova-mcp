from datetime import date, datetime
from decimal import Decimal

import pytest

from innova_reader.bounded_sql import (
    BoundedQueryResult,
    BoundedSqlError,
    execute_bounded_cursor,
    serialize_safe_cell,
)


class FakeCursor:
    def __init__(
        self,
        rows=(),
        description=(),
        *,
        execute_error: Exception | None = None,
        fetch_error: Exception | None = None,
    ) -> None:
        self._rows = list(rows)
        self.description = description
        self._execute_error = execute_error
        self._fetch_error = fetch_error
        self.executed = None
        self.fetch_sizes: list[int] = []
        self.fetchall_called = False

    def execute(self, statement, params):
        if self._execute_error is not None:
            raise self._execute_error
        self.executed = (statement, params)

    def fetchmany(self, size):
        self.fetch_sizes.append(size)
        if self._fetch_error is not None:
            raise self._fetch_error
        return self._rows[:size]

    def fetchall(self):
        self.fetchall_called = True
        raise AssertionError("fetchall forbidden")


class NoFetchmanyCursor:
    def __init__(self) -> None:
        self.description = ()
        self.executed = False

    def execute(self, statement, params):
        self.executed = True


class SecretLeakingValue:
    def __str__(self) -> str:
        raise AssertionError("arbitrary __str__ must not be called")

    def __repr__(self) -> str:
        raise AssertionError("arbitrary __repr__ must not be called")


def test_execute_bounded_cursor_reads_max_rows_plus_one_via_fetchmany() -> None:
    rows = [(index,) for index in range(5000)]
    cursor = FakeCursor(rows=rows, description=(("id",),))

    result = execute_bounded_cursor(
        cursor,
        "SELECT id FROM dbo.example WHERE id > ?",
        [10],
        max_rows=50,
        max_bytes=1_000_000,
    )

    assert cursor.executed == (
        "SELECT id FROM dbo.example WHERE id > ?",
        [10],
    )
    assert cursor.fetch_sizes == [51]
    assert cursor.fetchall_called is False
    assert isinstance(result, BoundedQueryResult)
    assert result.columns == ("id",)
    assert result.returned_count == 50
    assert len(result.rows) == 50
    assert result.rows[0] == (0,)
    assert result.truncated is True
    assert result.truncation_reason == "row_limit"
    assert result.byte_size > 0


def test_execute_bounded_cursor_accepts_expected_columns_case_insensitively() -> None:
    cursor = FakeCursor(rows=[(1, "A")], description=(("Material",), ("CODE",)))

    result = execute_bounded_cursor(
        cursor,
        "SELECT material, code FROM dbo.example",
        max_rows=5,
        max_bytes=1000,
        expected_columns=("material", "code"),
    )

    assert result.columns == ("Material", "CODE")
    assert result.rows == ((1, "A"),)
    assert result.truncated is False
    assert result.truncation_reason is None


@pytest.mark.parametrize(
    ("description", "expected_columns"),
    [
        ((("a",), ("b",)), ("a",)),
        ((("a",),), ("a", "b")),
        ((("renamed",),), ("a",)),
        ((("a",), ("A",)), None),
        ((("a",), (None,)), None),
        ((("a",), ("",)), None),
        ((("a",), ("   ",)), None),
        ((), ("a",)),
        ((), None),
    ],
)
def test_raw_description_mismatch_fails_even_with_zero_rows(
    description, expected_columns
) -> None:
    cursor = FakeCursor(rows=(), description=description)

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(
            cursor,
            "SELECT 1",
            max_rows=5,
            max_bytes=1000,
            expected_columns=expected_columns,
        )

    assert exc_info.value.code == "schema_mismatch"
    assert cursor.fetch_sizes == []


def test_fetchmany_required_and_fetchall_never_used() -> None:
    cursor = NoFetchmanyCursor()

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(cursor, "SELECT 1", max_rows=5, max_bytes=1000)

    assert exc_info.value.code == "unsupported_cursor"
    assert cursor.executed is False


def test_serialize_safe_cell_preserves_safe_values_and_exact_decimal() -> None:
    assert serialize_safe_cell(None) is None
    assert serialize_safe_cell(True) is True
    assert serialize_safe_cell(7) == 7
    assert serialize_safe_cell("text") == "text"
    assert serialize_safe_cell(Decimal("12.3450")) == "12.3450"
    assert serialize_safe_cell(Decimal("12.3450")) == str(Decimal("12.3450"))
    assert serialize_safe_cell(date(2026, 1, 2)) == "2026-01-02"
    assert serialize_safe_cell(datetime(2026, 1, 2, 3, 4, 5)) == (
        "2026-01-02T03:04:05"
    )


def test_serialize_safe_cell_redacts_unknown_binary_and_non_finite_values() -> None:
    assert serialize_safe_cell(SecretLeakingValue()) is None
    assert serialize_safe_cell(b"<xml>secret</xml>") is None
    assert serialize_safe_cell(bytearray(b"binary")) is None
    assert serialize_safe_cell(float("nan")) is None
    assert serialize_safe_cell(float("inf")) is None
    assert serialize_safe_cell(float("-inf")) is None


def test_execute_bounded_cursor_serializes_decimal_and_redacts_unknown() -> None:
    cursor = FakeCursor(
        rows=[(Decimal("12.3450"), b"secret", SecretLeakingValue())],
        description=(("weight",), ("blob",), ("weird",)),
    )

    result = execute_bounded_cursor(
        cursor,
        "SELECT weight, blob, weird FROM dbo.example",
        max_rows=5,
        max_bytes=10_000,
    )

    assert result.rows == (("12.3450", None, None),)


def test_byte_ceiling_truncates_deterministically() -> None:
    cursor = FakeCursor(
        rows=[("1234567890",), ("abcdefghij",), ("zzzzzzzzzz",)],
        description=(("value",),),
    )

    result = execute_bounded_cursor(
        cursor,
        "SELECT value FROM dbo.example",
        max_rows=50,
        max_bytes=20,
    )

    assert result.truncated is True
    assert result.truncation_reason == "byte_limit"
    assert result.returned_count == 1
    assert result.rows == (("1234567890",),)
    assert result.byte_size <= 20


def test_driver_exception_is_redacted() -> None:
    cursor = FakeCursor(
        description=(("id",),),
        execute_error=RuntimeError(
            "Login failed for user sa password=hunter2 SELECT * FROM secret "
            "server=prod-sql.example"
        ),
    )

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(
            cursor,
            "SELECT * FROM dbo.secret WHERE password = ?",
            ["hunter2"],
            max_rows=5,
            max_bytes=1000,
        )

    error = exc_info.value
    assert error.code == "execution_failed"
    message = str(error).lower()
    for forbidden in (
        "hunter2",
        "password",
        "select",
        "secret",
        "prod-sql",
        "server=",
        " sa ",
    ):
        assert forbidden not in message
    assert error.__cause__ is None


def test_fetch_exception_is_redacted() -> None:
    cursor = FakeCursor(
        description=(("id",),),
        fetch_error=RuntimeError("server=prod-sql SELECT secret password=x"),
    )

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(cursor, "SELECT id", max_rows=5, max_bytes=1000)

    assert exc_info.value.code == "execution_failed"
    assert "prod-sql" not in str(exc_info.value).lower()


@pytest.mark.parametrize(
    "max_rows",
    [True, False, 0, -1, 501, 1.5, "10", None],
)
def test_invalid_max_rows_rejected(max_rows) -> None:
    cursor = FakeCursor(description=(("id",),))

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(
            cursor, "SELECT id", max_rows=max_rows, max_bytes=1000
        )

    assert exc_info.value.code == "invalid_bounds"
    assert cursor.executed is None


@pytest.mark.parametrize(
    "max_bytes",
    [True, False, 0, 1, -10, 1.5, "100", None],
)
def test_invalid_max_bytes_rejected(max_bytes) -> None:
    cursor = FakeCursor(description=(("id",),))

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(
            cursor, "SELECT id", max_rows=5, max_bytes=max_bytes
        )

    assert exc_info.value.code == "invalid_bounds"
    assert cursor.executed is None


def test_byte_ceiling_counts_json_array_framing() -> None:
    cursor = FakeCursor(
        rows=[(1,), (2,)],
        description=(("value",),),
    )

    result = execute_bounded_cursor(
        cursor,
        "SELECT value FROM dbo.example",
        max_rows=5,
        max_bytes=6,
    )

    assert result.rows == ((1,),)
    assert result.returned_count == 1
    assert result.truncated is True
    assert result.truncation_reason == "byte_limit"
    assert result.byte_size == len("[[1]]") == 5


class DescriptionFailingCursor:
    def __init__(self) -> None:
        self.executed = False

    @property
    def description(self):
        raise RuntimeError(
            "SELECT password=hunter2 FROM dbo.secret server=prod-sql"
        )

    def execute(self, statement, params):
        self.executed = True

    def fetchmany(self, size):
        return []


def test_description_failure_is_contained_and_redacted() -> None:
    cursor = DescriptionFailingCursor()

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(
            cursor, "SELECT id FROM dbo.secret", max_rows=5, max_bytes=1000
        )

    error = exc_info.value
    assert error.code == "execution_failed"
    assert error.__cause__ is None
    message = str(error).lower()
    for forbidden in (
        "hunter2",
        "password",
        "select",
        "secret",
        "prod-sql",
        "server=",
    ):
        assert forbidden not in message


def test_lone_surrogate_cell_is_contained_as_redacted_error() -> None:
    cursor = FakeCursor(
        rows=[("\ud800",)],
        description=(("value",),),
    )

    with pytest.raises(BoundedSqlError) as exc_info:
        execute_bounded_cursor(
            cursor, "SELECT value FROM dbo.example", max_rows=5, max_bytes=1000
        )

    error = exc_info.value
    assert error.code == "execution_failed"
    assert error.__cause__ is None
