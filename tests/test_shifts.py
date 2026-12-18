"""Behavioral tests for bounded Innova shift and day-profile schedules."""

from __future__ import annotations

import json
from datetime import datetime, time

import pytest

from innova_reader.bounded_sql import BoundedSqlError
from innova_reader.shifts import (
    DAYPROFILE_COLUMNS,
    DAYPROFILE_LINE_COLUMNS,
    DAYPROFILES_SQL,
    DAYPROFILE_LINES_SQL,
    MAX_DAYPROFILE_LINES_ROWS,
    MAX_DAYPROFILES_ROWS,
    MAX_SECTIONS_ROWS,
    MAX_SHIFTS_ROWS,
    SECTION_COLUMNS,
    SECTIONS_SQL,
    SHIFTS_OPT_IN_ENV,
    SHIFTS_SQL,
    SHIFTS_WARNING,
    ShiftScheduleValidationError,
    build_shift_schedule_payload,
    demo_shift_schedule_raw,
    derive_shift_windows,
    fetch_shift_schedule_raw,
    format_time_of_day,
    parse_shift_schedule_request,
    shifts_read_allowed,
)

FORBIDDEN_SQL_TOKENS = ("xmldata", "createdby", "modifiedby")


def test_constants_and_sql_are_read_only_bounded_and_safe() -> None:
    assert SHIFTS_OPT_IN_ENV == "INNOVA_SHIFTS"
    assert MAX_SHIFTS_ROWS == 100
    assert MAX_DAYPROFILES_ROWS == 100
    assert MAX_DAYPROFILE_LINES_ROWS == 500
    assert MAX_SECTIONS_ROWS == 200
    assert "historical" in SHIFTS_WARNING.lower()
    assert "live innova" in SHIFTS_WARNING.lower()

    for sql in (
        SHIFTS_SQL,
        DAYPROFILES_SQL,
        DAYPROFILE_LINES_SQL,
        SECTIONS_SQL,
    ):
        upper = sql.upper()
        assert "WITH (NOLOCK)" in upper
        assert "ORDER BY" in upper
        assert ";" not in sql
        for token in FORBIDDEN_SQL_TOKENS:
            assert token not in sql.lower()


def test_expected_column_contracts_match_verified_schema() -> None:
    assert DAYPROFILE_COLUMNS == (
        "dayprofile",
        "code",
        "name",
        "shname",
        "active",
    )
    assert DAYPROFILE_LINE_COLUMNS == (
        "id",
        "dayprofile",
        "description",
        "starttime",
        "shift",
        "isstart",
        "isstop",
        "iswork",
        "ismanhour",
        "isbreak",
        "allowrec",
    )
    assert SECTION_COLUMNS == (
        "section",
        "code",
        "name",
        "active",
        "department",
        "dayprofile1",
        "dayprofile2",
        "dayprofile3",
        "dayprofile4",
        "dayprofile5",
        "dayprofile6",
        "dayprofile7",
    )


@pytest.mark.parametrize(
    "value, expected",
    [
        ("1", True),
        ("true", True),
        (" YES ", True),
        ("on", True),
        ("0", False),
        ("", False),
        (None, False),
    ],
)
def test_shifts_read_allowed_requires_truthy_opt_in(
    value: str | None, expected: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    if value is None:
        monkeypatch.delenv(SHIFTS_OPT_IN_ENV, raising=False)
    else:
        monkeypatch.setenv(SHIFTS_OPT_IN_ENV, value)
    assert shifts_read_allowed() is expected
    assert shifts_read_allowed({}) is False
    assert shifts_read_allowed({SHIFTS_OPT_IN_ENV: "true"}) is True


def test_parse_request_trims_filters_and_validates_defaults() -> None:
    request = parse_shift_schedule_request(
        section="  Empaque  ", dayprofile="  LV  "
    )
    assert request.section == "Empaque"
    assert request.dayprofile == "LV"
    assert request.include_inactive is False

    blank = parse_shift_schedule_request(section="   ", dayprofile="   ")
    assert blank.section is None
    assert blank.dayprofile is None
    assert parse_shift_schedule_request(include_inactive=True).include_inactive is True


@pytest.mark.parametrize(
    "kwargs",
    [
        {"section": 5},
        {"section": "bad\x00code"},
        {"section": "bad\x7fcode"},
        {"section": "x" * 81},
        {"dayprofile": 5},
        {"dayprofile": "bad\ncode"},
        {"dayprofile": "x" * 81},
        {"include_inactive": "yes"},
        {"include_inactive": 1},
    ],
)
def test_parse_request_rejects_invalid_input(kwargs: dict) -> None:
    with pytest.raises(ShiftScheduleValidationError):
        parse_shift_schedule_request(**kwargs)


@pytest.mark.parametrize(
    "value, expected",
    [
        (datetime(1900, 1, 1, 7, 0, 0), "07:00:00"),
        (datetime(2024, 5, 6, 19, 30, 15), "19:30:15"),
        (time(6, 5, 4), "06:05:04"),
        ("1900-01-01T07:00:00", "07:00:00"),
        ("1900-01-01 19:15:00", "19:15:00"),
        ("07:25:00", "07:25:00"),
        ("7:05:00", "07:05:00"),
        (None, None),
        ("not-a-time", None),
        (123, None),
        ({}, None),
    ],
)
def test_format_time_of_day_handles_sql_and_iso_forms(
    value: object, expected: str | None
) -> None:
    assert format_time_of_day(value) == expected


def test_derive_shift_windows_wraps_midnight_and_ignores_breaks() -> None:
    lines = [
        {
            "line_id": 3,
            "start_time": "19:00:00",
            "shift_id": 2,
            "shift_code": "NOCHE",
            "shift_name": "Turno Noche",
            "is_work": True,
            "is_start": True,
            "is_break": False,
            "is_stop": False,
        },
        {
            "line_id": 1,
            "start_time": "07:00:00",
            "shift_id": 1,
            "shift_code": "DIA",
            "shift_name": "Turno Dia",
            "is_work": True,
            "is_start": True,
            "is_break": False,
            "is_stop": False,
        },
        {
            "line_id": 2,
            "start_time": "12:00:00",
            "description": "Lunch",
            "shift_id": 1,
            "is_work": False,
            "is_start": False,
            "is_break": True,
            "is_stop": False,
        },
    ]

    windows = derive_shift_windows(lines)

    assert windows == [
        {
            "shift_id": 1,
            "shift_code": "DIA",
            "shift_name": "Turno Dia",
            "start_time": "07:00:00",
            "end_time": "19:00:00",
            "crosses_midnight": False,
        },
        {
            "shift_id": 2,
            "shift_code": "NOCHE",
            "shift_name": "Turno Noche",
            "start_time": "19:00:00",
            "end_time": "07:00:00",
            "crosses_midnight": True,
        },
    ]


def test_derive_shift_windows_deduplicates_identical_shift_start_rows() -> None:
    lines = [
        {
            "id": 1,
            "starttime": "07:00:00",
            "shift": 1,
            "isstart": True,
            "iswork": True,
        },
        {
            "id": 2,
            "starttime": "07:00:00",
            "shift": 1,
            "isstart": True,
            "iswork": False,
        },
        {
            "id": 3,
            "starttime": "19:00:00",
            "shift": 2,
            "isstart": True,
            "iswork": True,
        },
    ]

    windows = derive_shift_windows(lines)

    assert windows == [
        {
            "shift_id": 1,
            "shift_code": None,
            "shift_name": None,
            "start_time": "07:00:00",
            "end_time": "19:00:00",
            "crosses_midnight": False,
        },
        {
            "shift_id": 2,
            "shift_code": None,
            "shift_name": None,
            "start_time": "19:00:00",
            "end_time": "07:00:00",
            "crosses_midnight": True,
        },
    ]


def test_derive_shift_windows_distinct_shifts_sharing_start_use_next_transition() -> None:
    lines = [
        {
            "id": 1,
            "starttime": "07:00:00",
            "shift": 1,
            "isstart": True,
            "iswork": True,
        },
        {
            "id": 2,
            "starttime": "07:00:00",
            "shift": 2,
            "isstart": True,
            "iswork": True,
        },
        {
            "id": 3,
            "starttime": "19:00:00",
            "shift": 3,
            "isstart": True,
            "iswork": True,
        },
    ]

    windows = derive_shift_windows(lines)

    assert [window["shift_id"] for window in windows] == [1, 2, 3]
    assert windows[0]["start_time"] == "07:00:00"
    assert windows[0]["end_time"] == "19:00:00"
    assert windows[0]["crosses_midnight"] is False
    assert windows[1]["start_time"] == "07:00:00"
    assert windows[1]["end_time"] == "19:00:00"
    assert windows[1]["crosses_midnight"] is False
    assert windows[2]["start_time"] == "19:00:00"
    assert windows[2]["end_time"] == "07:00:00"
    assert windows[2]["crosses_midnight"] is True
    assert all(
        window["end_time"] != window["start_time"] for window in windows
    )


def test_derive_shift_windows_single_line_is_24_hour_window() -> None:
    lines = [
        {
            "id": 1,
            "starttime": "07:00:00",
            "shift": 1,
            "isstart": True,
            "iswork": True,
        }
    ]

    windows = derive_shift_windows(lines)

    assert windows == [
        {
            "shift_id": 1,
            "shift_code": None,
            "shift_name": None,
            "start_time": "07:00:00",
            "end_time": "07:00:00",
            "crosses_midnight": True,
        }
    ]


def test_derive_shift_windows_requires_shift_and_start_or_work() -> None:
    lines = [
        {
            "id": 1,
            "starttime": "06:00:00",
            "shift": 1,
            "isstart": True,
            "iswork": False,
        },
        {
            "id": 2,
            "starttime": "07:00:00",
            "shift": None,
            "isstart": True,
            "iswork": True,
        },
        {
            "id": 3,
            "starttime": "08:00:00",
            "shift": 2,
            "isstart": False,
            "iswork": True,
        },
        {
            "id": 4,
            "starttime": "09:00:00",
            "shift": 2,
            "isstart": False,
            "iswork": False,
            "isstop": True,
        },
    ]

    windows = derive_shift_windows(lines)

    assert [window["shift_id"] for window in windows] == [1, 2]
    assert windows[0]["start_time"] == "06:00:00"
    assert windows[0]["end_time"] == "08:00:00"
    assert windows[0]["crosses_midnight"] is False
    assert windows[1]["start_time"] == "08:00:00"
    assert windows[1]["end_time"] == "06:00:00"
    assert windows[1]["crosses_midnight"] is True
    assert derive_shift_windows([]) == []


def _raw_fixture() -> dict:
    return {
        "shifts": [
            {
                "shift": 1,
                "code": "DIA",
                "name": "Turno Dia",
                "shname": "Dia",
                "active": True,
            },
            {
                "shift": 9,
                "code": "OFF",
                "name": "Inactive Shift",
                "shname": "Off",
                "active": False,
            },
        ],
        "dayprofiles": [
            {
                "dayprofile": 1,
                "code": "LV",
                "name": "Lunes a Viernes",
                "shname": "LV",
                "active": True,
            },
            {
                "dayprofile": 2,
                "code": "FS",
                "name": "Fin de Semana",
                "shname": "FS",
                "active": True,
            },
            {
                "dayprofile": 9,
                "code": "OLD",
                "name": "Old Profile",
                "shname": "Old",
                "active": False,
            },
        ],
        "dayprofilel": [
            {
                "id": 1,
                "dayprofile": 1,
                "description": "Day start",
                "starttime": "1900-01-01T07:00:00",
                "shift": 1,
                "isstart": True,
                "isstop": False,
                "iswork": True,
                "ismanhour": False,
                "isbreak": False,
                "allowrec": True,
            },
            {
                "id": 2,
                "dayprofile": 1,
                "description": "Lunch",
                "starttime": "1900-01-01T12:00:00",
                "shift": 1,
                "isstart": False,
                "isstop": False,
                "iswork": False,
                "ismanhour": False,
                "isbreak": True,
                "allowrec": False,
            },
            {
                "id": 3,
                "dayprofile": 1,
                "description": "Night start",
                "starttime": "1900-01-01T19:00:00",
                "shift": 2,
                "isstart": True,
                "isstop": False,
                "iswork": True,
                "ismanhour": False,
                "isbreak": False,
                "allowrec": True,
            },
            {
                "id": 4,
                "dayprofile": 2,
                "description": "Day start",
                "starttime": "1900-01-01T07:00:00",
                "shift": 1,
                "isstart": True,
                "isstop": False,
                "iswork": True,
                "ismanhour": False,
                "isbreak": False,
                "allowrec": True,
            },
        ],
        "sections": [
            {
                "section": 10,
                "code": "EMP",
                "name": "Empaque",
                "active": True,
                "department": 5,
                "dayprofile1": 1,
                "dayprofile2": 1,
                "dayprofile3": 1,
                "dayprofile4": 1,
                "dayprofile5": 1,
                "dayprofile6": 2,
                "dayprofile7": 2,
            },
            {
                "section": 20,
                "code": "FIL",
                "name": "Filete",
                "active": True,
                "department": 6,
                "dayprofile1": 1,
                "dayprofile2": 1,
                "dayprofile3": 1,
                "dayprofile4": 1,
                "dayprofile5": 1,
                "dayprofile6": None,
                "dayprofile7": None,
            },
            {
                "section": 30,
                "code": "OLD",
                "name": "Inactive Section",
                "active": False,
                "department": 7,
                "dayprofile1": 9,
                "dayprofile2": 9,
                "dayprofile3": 9,
                "dayprofile4": 9,
                "dayprofile5": 9,
                "dayprofile6": None,
                "dayprofile7": None,
            },
        ],
        "truncated": {
            "shifts": False,
            "dayprofiles": False,
            "dayprofilel": False,
            "sections": False,
        },
    }


def test_build_payload_filters_inactive_filters_and_structures_output() -> None:
    request = parse_shift_schedule_request()
    payload = build_shift_schedule_payload(
        _raw_fixture(), request=request, demo=False
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is False
    assert payload["truncated"] is False
    assert payload["warning"] == SHIFTS_WARNING
    assert [shift["shift_id"] for shift in payload["shifts"]] == [1]
    assert payload["shifts"][0] == {
        "shift_id": 1,
        "code": "DIA",
        "name": "Turno Dia",
        "short_name": "Dia",
        "active": True,
    }
    assert [profile["dayprofile_id"] for profile in payload["day_profiles"]] == [
        1,
        2,
    ]
    assert payload["sections"][0]["weekday_profiles"]["monday"] == {
        "dayprofile_id": 1,
        "code": "LV",
        "name": "Lunes a Viernes",
    }
    assert payload["sections"][1]["weekday_profiles"]["saturday"] is None
    assert [section["section_id"] for section in payload["sections"]] == [10, 20]

    included = build_shift_schedule_payload(
        _raw_fixture(),
        request=parse_shift_schedule_request(include_inactive=True),
    )
    assert [shift["shift_id"] for shift in included["shifts"]] == [1, 9]
    assert [profile["dayprofile_id"] for profile in included["day_profiles"]] == [
        1,
        2,
        9,
    ]
    assert [section["section_id"] for section in included["sections"]] == [
        10,
        20,
        30,
    ]


def test_build_payload_applies_case_insensitive_section_and_profile_filters() -> None:
    by_name = build_shift_schedule_payload(
        _raw_fixture(),
        request=parse_shift_schedule_request(section="  emp "),
    )
    assert [section["section_id"] for section in by_name["sections"]] == [10]

    by_id = build_shift_schedule_payload(
        _raw_fixture(), request=parse_shift_schedule_request(section="20")
    )
    assert [section["section_id"] for section in by_id["sections"]] == [20]

    by_profile_code = build_shift_schedule_payload(
        _raw_fixture(), request=parse_shift_schedule_request(dayprofile="fs")
    )
    assert [
        profile["dayprofile_id"] for profile in by_profile_code["day_profiles"]
    ] == [2]

    by_profile_id = build_shift_schedule_payload(
        _raw_fixture(), request=parse_shift_schedule_request(dayprofile="1")
    )
    assert [
        profile["dayprofile_id"] for profile in by_profile_id["day_profiles"]
    ] == [1]


def test_build_payload_redacts_unsafe_text_and_reports_truncation() -> None:
    raw = _raw_fixture()
    raw["shifts"][0]["name"] = "SELECT secret FROM dbo.users"
    raw["shifts"][0]["code"] = "bad@example.com"
    raw["dayprofiles"][0]["name"] = "bad\x00name"
    raw["dayprofilel"][0]["description"] = "10.0.0.42"
    raw["truncated"]["sections"] = True

    payload = build_shift_schedule_payload(
        raw, request=parse_shift_schedule_request()
    )

    encoded = json.dumps(payload, ensure_ascii=False)
    assert "SELECT secret" not in encoded
    assert "bad@example.com" not in encoded
    assert "bad\x00name" not in encoded
    assert "10.0.0.42" not in encoded
    assert payload["shifts"][0]["code"] == "[redacted]"
    assert payload["shifts"][0]["name"] == "[redacted]"
    assert payload["day_profiles"][0]["name"] == "[redacted]"
    assert payload["day_profiles"][0]["lines"][0]["description"] == "[redacted]"
    assert payload["truncated"] is True


def test_demo_schedule_has_day_and_night_windows_breaks_and_sections() -> None:
    raw = demo_shift_schedule_raw()
    payload = build_shift_schedule_payload(
        raw, request=parse_shift_schedule_request(), demo=True
    )

    assert payload["status"] == "ok"
    assert payload["demo"] is True
    assert payload["truncated"] is False
    assert {shift["name"] for shift in payload["shifts"]} == {
        "Turno Dia",
        "Turno Noche",
    }
    assert len(payload["day_profiles"]) == 2

    first_profile = payload["day_profiles"][0]
    assert [window["shift_name"] for window in first_profile["shift_windows"]] == [
        "Turno Dia",
        "Turno Noche",
    ]
    day_window, night_window = first_profile["shift_windows"]
    assert day_window["start_time"] == "07:00:00"
    assert day_window["end_time"] == "19:00:00"
    assert day_window["crosses_midnight"] is False
    assert night_window["start_time"] == "19:00:00"
    assert night_window["end_time"] == "07:00:00"
    assert night_window["crosses_midnight"] is True
    assert any(line["is_break"] for line in first_profile["lines"])

    assert {section["name"] for section in payload["sections"]} == {
        "Empaque",
        "Filete",
    }
    for section in payload["sections"]:
        weekdays = section["weekday_profiles"]
        assert set(weekdays) == {
            "monday",
            "tuesday",
            "wednesday",
            "thursday",
            "friday",
            "saturday",
            "sunday",
        }
        assert weekdays["monday"] is not None


class _FakeCursor:
    def __init__(self, table_rows: dict[str, list[tuple]], columns: dict[str, list[str]] | None = None) -> None:
        self._table_rows = table_rows
        self._columns = columns or {}
        self._current_rows: list[tuple] = []
        self.executed: list[tuple[str, list]] = []
        self.fetchmany_sizes: list[int] = []

    def execute(self, statement: str, params: list) -> None:
        self.executed.append((statement, list(params)))
        for key in ("proc_dayprofilel", "proc_dayprofiles", "proc_shifts", "proc_sections"):
            if f"dbo.{key}" in statement:
                table = key.removeprefix("proc_")
                self._current_rows = list(self._table_rows.get(table, []))
                return
        raise AssertionError(f"unexpected statement: {statement}")

    @property
    def description(self):
        statement = self.executed[-1][0]
        for key, cols in (
            ("proc_dayprofilel", DAYPROFILE_LINE_COLUMNS),
            ("proc_dayprofiles", DAYPROFILE_COLUMNS),
            ("proc_shifts", ("shift", "code", "name", "shname", "active")),
            ("proc_sections", SECTION_COLUMNS),
        ):
            if f"dbo.{key}" in statement:
                names = self._columns.get(key, list(cols))
                return [(name, 0, None, None, None, None, None) for name in names]
        return None

    def fetchmany(self, size: int):
        self.fetchmany_sizes.append(size)
        rows = self._current_rows[:size]
        self._current_rows = self._current_rows[size:]
        return rows

    def fetchall(self):
        raise AssertionError("fetchall must never be called")


def test_fetch_shift_schedule_raw_uses_bounded_fetchmany_and_reports_truncation() -> None:
    shifts_rows = [
        (1, "DIA", "Turno Dia", "Dia", True),
        (2, "NOCHE", "Turno Noche", "Noche", True),
    ]
    dayprofile_rows = [(1, "LV", "Lunes a Viernes", "LV", True)]
    line_rows = [
        (1, 1, "Day start", "1900-01-01T07:00:00", 1, True, False, True, False, False, True)
    ]
    section_rows = [
        (10, "EMP", "Empaque", True, 5, 1, 1, 1, 1, 1, 1, 1)
    ]
    cursor = _FakeCursor(
        {
            "shifts": shifts_rows,
            "dayprofiles": dayprofile_rows,
            "dayprofilel": line_rows,
            "sections": section_rows,
        }
    )

    raw = fetch_shift_schedule_raw(cursor)

    assert len(cursor.executed) == 4
    assert all(params == [] for _, params in cursor.executed)
    assert cursor.fetchmany_sizes == [
        MAX_SHIFTS_ROWS + 1,
        MAX_DAYPROFILES_ROWS + 1,
        MAX_DAYPROFILE_LINES_ROWS + 1,
        MAX_SECTIONS_ROWS + 1,
    ]
    assert raw["shifts"][0]["shift"] == 1
    assert raw["dayprofiles"][0]["dayprofile"] == 1
    assert raw["dayprofilel"][0]["starttime"] == "1900-01-01T07:00:00"
    assert raw["sections"][0]["department"] == 5
    assert raw["truncated"] == {
        "shifts": False,
        "dayprofiles": False,
        "dayprofilel": False,
        "sections": False,
    }


def test_fetch_shift_schedule_raw_marks_truncated_tables( ) -> None:
    sections = [
        (index, f"S{index}", f"Section {index}", True, 1, 1, 1, 1, 1, 1, 1, 1)
        for index in range(1, MAX_SECTIONS_ROWS + 2)
    ]
    cursor = _FakeCursor({"sections": sections})

    raw = fetch_shift_schedule_raw(cursor)

    assert raw["truncated"]["sections"] is True
    assert raw["truncated"]["shifts"] is False
    assert len(raw["sections"]) == MAX_SECTIONS_ROWS


def test_fetch_shift_schedule_raw_rejects_schema_mismatch() -> None:
    cursor = _FakeCursor(
        {"shifts": []},
        columns={"proc_shifts": ["shift", "createdby", "name", "shname", "active"]},
    )

    with pytest.raises(BoundedSqlError) as exc:
        fetch_shift_schedule_raw(cursor)

    assert exc.value.code == "schema_mismatch"
    assert "createdby" not in str(exc.value)
