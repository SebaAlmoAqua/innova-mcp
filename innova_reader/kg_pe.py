"""Bounded, pure-Python PE/CLI metadata and CIL bytecode reader.

The reader operates only on in-memory bytes. It never loads a CLR assembly,
executes native code, or touches the filesystem.
"""

from __future__ import annotations

from dataclasses import dataclass
import struct
from typing import Iterable

from .kg_forms import ControllerFactSet, DescriptorFact

MAX_ASSEMBLY_BYTES = 64 * 1024 * 1024
MAX_METHOD_BODY_BYTES = 2 * 1024 * 1024
MAX_INSTRUCTIONS_PER_METHOD = 50_000
MAX_TOTAL_INSTRUCTIONS_PER_ASSEMBLY = 2_000_000
MAX_SIGNATURE_PARAMS = 256
MAX_METADATA_ROWS = 500_000


class PeMetadataError(ValueError):
    """Typed failure for malformed, unsupported, or oversized PE metadata."""

    def __init__(self, code: str, message: str | None = None) -> None:
        self.code = code
        super().__init__(message or code)


# ---------------------------------------------------------------------------
# Metadata table schemas and coded indices
# ---------------------------------------------------------------------------

_CODED_INDICES: dict[str, tuple[int, dict[int, int]]] = {
    "rs": (2, {0: 0, 1: 26, 2: 35, 3: 1}),
    "tdor": (2, {0: 2, 1: 1, 2: 27}),
    "mrp": (3, {0: 2, 1: 1, 2: 26, 3: 6, 4: 27}),
    "hc": (2, {0: 4, 1: 8, 2: 23}),
    "hca": (
        5,
        {
            0: 6,
            1: 4,
            2: 1,
            3: 2,
            4: 8,
            5: 9,
            6: 10,
            7: 0,
            8: 14,
            9: 23,
            10: 20,
            11: 17,
            12: 26,
            13: 27,
            14: 32,
            15: 35,
            16: 38,
            17: 39,
            18: 40,
            19: 42,
            20: 44,
            21: 43,
        },
    ),
    "hfm": (1, {0: 4, 1: 8}),
    "hds": (2, {0: 2, 1: 6, 2: 32}),
    "hs": (1, {0: 20, 1: 23}),
    "mdor": (1, {0: 6, 1: 10}),
    "mf": (1, {0: 4, 1: 6}),
    "impl": (2, {0: 38, 1: 35, 2: 39}),
    "cat": (3, {2: 6, 3: 10}),
    "tomd": (1, {0: 2, 1: 6}),
}

# Column tokens: int = fixed byte width; "str"/"guid"/"blob" = heap index;
# "tN" = simple table index into table N; other string = coded index name.
_TABLE_SCHEMAS: dict[int, tuple[object, ...]] = {
    0: (2, "str", "guid", "guid", "guid"),
    1: ("rs", "str", "str"),
    2: (4, "str", "str", "tdor", "t4", "t6"),
    3: ("t4",),
    4: (2, "str", "blob"),
    5: ("t6",),
    6: (4, 2, 2, "str", "blob", "t8"),
    7: ("t8",),
    8: (2, 2, "str"),
    9: ("t2", "tdor"),
    10: ("mrp", "str", "blob"),
    11: (1, 1, "hc", "blob"),
    12: ("hca", "cat", "blob"),
    13: ("hfm", "blob"),
    14: (2, "hds", "blob"),
    15: (2, 4, "t2"),
    16: (4, "t4"),
    17: ("blob",),
    18: ("t2", "t20"),
    19: ("t20",),
    20: (2, "str", "tdor"),
    21: ("t2", "t23"),
    22: ("t23",),
    23: (2, "str", "blob"),
    24: (2, "t6", "hs"),
    25: ("t2", "mdor", "mdor"),
    26: ("str",),
    27: ("blob",),
    28: (2, "mf", "str", "t26"),
    29: (4, "t4"),
    30: (4, 4),
    31: (4,),
    32: (4, 2, 2, 2, 2, 4, "blob", "str", "str"),
    33: (4,),
    34: (4, 4, 4),
    35: (2, 2, 2, 2, 4, "blob", "str", "str", "blob"),
    36: (4, "t35"),
    37: (4, 4, 4, "t35"),
    38: (4, "str", "blob"),
    39: (4, 4, "str", "str", "impl"),
    40: (4, 4, "str", "impl"),
    41: ("t2", "t2"),
    42: (2, 2, "tomd", "str"),
    43: ("mdor", "blob"),
    44: ("t42", "tdor"),
}


def _read_u16(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 2 > len(data):
        raise PeMetadataError("truncated_metadata")
    return struct.unpack_from("<H", data, offset)[0]


def _read_u32(data: bytes, offset: int) -> int:
    if offset < 0 or offset + 4 > len(data):
        raise PeMetadataError("truncated_metadata")
    return struct.unpack_from("<I", data, offset)[0]


def _read_compressed_uint(data: bytes, offset: int) -> tuple[int, int]:
    if offset >= len(data):
        raise PeMetadataError("truncated_metadata")
    first = data[offset]
    if first & 0x80 == 0:
        return first, offset + 1
    if first & 0xC0 == 0x80:
        if offset + 2 > len(data):
            raise PeMetadataError("truncated_metadata")
        value = ((first & 0x3F) << 8) | data[offset + 1]
        return value, offset + 2
    if first & 0xE0 == 0xC0:
        if offset + 4 > len(data):
            raise PeMetadataError("truncated_metadata")
        value = (
            ((first & 0x1F) << 24)
            | (data[offset + 1] << 16)
            | (data[offset + 2] << 8)
            | data[offset + 3]
        )
        return value, offset + 4
    raise PeMetadataError("invalid_pe")


def _compressed_uint_from(blob: bytes, offset: int) -> tuple[int, int]:
    return _read_compressed_uint(blob, offset)


@dataclass(frozen=True)
class _Section:
    name: str
    virtual_address: int
    virtual_size: int
    raw_size: int
    raw_pointer: int


class _Tables:
    def __init__(
        self,
        stream: bytes,
        strings: bytes,
        blobs: bytes,
        user_strings: bytes,
        guids: bytes,
    ) -> None:
        self.stream = stream
        self.strings = strings
        self.blobs = blobs
        self.user_strings = user_strings
        self.guids = guids
        if len(stream) < 24:
            raise PeMetadataError("truncated_metadata")
        (
            _reserved,
            _major,
            _minor,
            heap_sizes,
            _reserved2,
            valid_mask,
            _sorted_mask,
        ) = struct.unpack_from("<IBBBBQQ", stream, 0)
        self.heap_sizes = heap_sizes
        self.row_counts: dict[int, int] = {}
        position = 24
        for table in range(64):
            if valid_mask & (1 << table):
                if position + 4 > len(stream):
                    raise PeMetadataError("truncated_metadata")
                count = struct.unpack_from("<I", stream, position)[0]
                position += 4
                if count == 0:
                    continue
                if table not in _TABLE_SCHEMAS:
                    raise PeMetadataError("invalid_pe")
                self.row_counts[table] = count
        total_rows = sum(self.row_counts.values())
        if total_rows > MAX_METADATA_ROWS:
            raise PeMetadataError("bounds_exceeded")
        if heap_sizes & 0x40:
            position += 4
            if position > len(stream):
                raise PeMetadataError("truncated_metadata")

        self._string_size = 4 if heap_sizes & 0x01 else 2
        self._guid_size = 4 if heap_sizes & 0x02 else 2
        self._blob_size = 4 if heap_sizes & 0x04 else 2

        self._column_sizes: dict[int, tuple[int, ...]] = {}
        self._row_sizes: dict[int, int] = {}
        for table, count in self.row_counts.items():
            schema = _TABLE_SCHEMAS[table]
            sizes = tuple(self._column_size(column) for column in schema)
            self._column_sizes[table] = sizes
            self._row_sizes[table] = sum(sizes)

        self._table_offsets: dict[int, int] = {}
        cursor = position
        for table in sorted(self.row_counts):
            self._table_offsets[table] = cursor
            cursor += self.row_counts[table] * self._row_sizes[table]
        if cursor > len(stream):
            raise PeMetadataError("truncated_metadata")

    def _column_size(self, column: object) -> int:
        if isinstance(column, int):
            return column
        if column == "str":
            return self._string_size
        if column == "guid":
            return self._guid_size
        if column == "blob":
            return self._blob_size
        if isinstance(column, str) and column.startswith("t") and column[1:].isdigit():
            target = int(column[1:])
            return 2 if self.row_counts.get(target, 0) < 0x10000 else 4
        if isinstance(column, str) and column in _CODED_INDICES:
            bits, tag_map = _CODED_INDICES[column]
            max_rows = max(
                (self.row_counts.get(table, 0) for table in tag_map.values()),
                default=0,
            )
            return 2 if max_rows < (1 << (16 - bits)) else 4
        raise PeMetadataError("invalid_pe")

    def row_count(self, table: int) -> int:
        return self.row_counts.get(table, 0)

    def read_row(self, table: int, rid: int) -> tuple[int, ...]:
        if rid <= 0 or rid > self.row_count(table):
            raise PeMetadataError("invalid_offset")
        base = self._table_offsets[table] + (rid - 1) * self._row_sizes[table]
        values: list[int] = []
        position = base
        for size in self._column_sizes[table]:
            if size == 1:
                values.append(self.stream[position])
            elif size == 2:
                values.append(struct.unpack_from("<H", self.stream, position)[0])
            else:
                values.append(struct.unpack_from("<I", self.stream, position)[0])
            position += size
        return tuple(values)

    def decode_coded(self, kind: str, value: int) -> tuple[int, int] | None:
        bits, tag_map = _CODED_INDICES[kind]
        tag = value & ((1 << bits) - 1)
        rid = value >> bits
        if rid == 0:
            return None
        table = tag_map.get(tag)
        if table is None:
            return None
        return table, rid

    def string_at(self, offset: int) -> str:
        if offset == 0:
            return ""
        if offset < 0 or offset >= len(self.strings):
            raise PeMetadataError("invalid_offset")
        end = self.strings.find(b"\x00", offset)
        if end < 0:
            end = len(self.strings)
        return self.strings[offset:end].decode("utf-8", errors="replace")

    def blob_at(self, offset: int) -> bytes:
        if offset == 0:
            return b""
        if offset < 0 or offset >= len(self.blobs):
            raise PeMetadataError("invalid_offset")
        length, position = _read_compressed_uint(self.blobs, offset)
        if position + length > len(self.blobs):
            raise PeMetadataError("truncated_metadata")
        return self.blobs[position : position + length]

    def user_string_at(self, offset: int) -> str:
        if offset == 0:
            return ""
        if offset < 0 or offset >= len(self.user_strings):
            raise PeMetadataError("invalid_offset")
        length, position = _read_compressed_uint(self.user_strings, offset)
        if position + length > len(self.user_strings):
            raise PeMetadataError("truncated_metadata")
        raw = self.user_strings[position : position + length]
        if raw:
            raw = raw[:-1]  # trailing terminal byte in #US
        if len(raw) % 2:
            raw = raw[:-1]
        return raw.decode("utf-16-le", errors="replace")


class _PeReader:
    def __init__(self, data: bytes) -> None:
        if len(data) > MAX_ASSEMBLY_BYTES:
            raise PeMetadataError("too_large")
        self.data = data
        if len(data) < 0x40 or data[:2] != b"MZ":
            raise PeMetadataError("invalid_pe")
        pe_offset = _read_u32(data, 0x3C)
        if pe_offset < 0x40 or pe_offset + 24 > len(data):
            raise PeMetadataError("invalid_pe")
        if data[pe_offset : pe_offset + 4] != b"PE\x00\x00":
            raise PeMetadataError("invalid_pe")
        coff = pe_offset + 4
        number_of_sections = _read_u16(data, coff + 2)
        size_of_optional = _read_u16(data, coff + 16)
        if number_of_sections <= 0 or number_of_sections > 96:
            raise PeMetadataError("invalid_pe")
        optional = coff + 20
        if optional + size_of_optional > len(data) or size_of_optional < 96:
            raise PeMetadataError("invalid_pe")
        magic = _read_u16(data, optional)
        if magic == 0x10B:
            data_dir_offset = optional + 96
            number_of_rva_offset = optional + 92
        elif magic == 0x20B:
            data_dir_offset = optional + 112
            number_of_rva_offset = optional + 108
        else:
            raise PeMetadataError("invalid_pe")
        if number_of_rva_offset + 4 > len(data):
            raise PeMetadataError("invalid_pe")
        number_of_rva = _read_u32(data, number_of_rva_offset)
        if number_of_rva <= 14:
            raise PeMetadataError("not_managed_assembly")
        cli_entry = data_dir_offset + 14 * 8
        if cli_entry + 8 > optional + size_of_optional or cli_entry + 8 > len(data):
            raise PeMetadataError("invalid_pe")
        cli_rva, cli_size = struct.unpack_from("<II", data, cli_entry)
        if cli_rva == 0 or cli_size == 0:
            raise PeMetadataError("not_managed_assembly")

        section_table = optional + size_of_optional
        if section_table + number_of_sections * 40 > len(data):
            raise PeMetadataError("invalid_pe")
        self.sections: list[_Section] = []
        for index in range(number_of_sections):
            offset = section_table + index * 40
            raw_name = data[offset : offset + 8].split(b"\x00", 1)[0]
            name = raw_name.decode("ascii", errors="replace")
            (
                virtual_size,
                virtual_address,
                raw_size,
                raw_pointer,
            ) = struct.unpack_from("<IIII", data, offset + 8)
            self.sections.append(
                _Section(
                    name=name,
                    virtual_address=virtual_address,
                    virtual_size=virtual_size,
                    raw_size=raw_size,
                    raw_pointer=raw_pointer,
                )
            )

        if cli_size < 72:
            raise PeMetadataError("invalid_pe")
        if cli_size > MAX_ASSEMBLY_BYTES:
            raise PeMetadataError("bounds_exceeded")
        cli_offset = self.rva_to_offset(cli_rva, cli_size)
        metadata_rva = _read_u32(data, cli_offset + 8)
        metadata_size = _read_u32(data, cli_offset + 12)
        if metadata_rva == 0 or metadata_size == 0:
            raise PeMetadataError("truncated_metadata")
        if metadata_size > MAX_ASSEMBLY_BYTES:
            raise PeMetadataError("bounds_exceeded")
        metadata_offset = self.rva_to_offset(metadata_rva, metadata_size)
        if metadata_offset + metadata_size > len(data):
            raise PeMetadataError("truncated_metadata")
        self.metadata_offset = metadata_offset
        self.metadata_size = metadata_size
        streams = self._parse_metadata_root()
        tables_stream = streams.get("#~")
        if tables_stream is None:
            tables_stream = streams.get("#-")
        if tables_stream is None:
            raise PeMetadataError("truncated_metadata")
        strings = self._stream_bytes(streams, "#Strings")
        blobs = self._stream_bytes(streams, "#Blob")
        user_strings = self._stream_bytes(streams, "#US")
        guids = self._stream_bytes(streams, "#GUID")
        self.tables = _Tables(
            tables_stream, strings, blobs, user_strings, guids
        )
        self._type_rows: list[tuple[int, ...]] | None = None
        self._type_names: dict[int, tuple[str, str]] = {}
        self._field_owner: dict[int, int] | None = None
        self._method_owner: dict[int, int] | None = None
        self._load_type_maps()

    def _stream_bytes(
        self, streams: dict[str, bytes], name: str
    ) -> bytes:
        return streams.get(name, b"")

    def _parse_metadata_root(self) -> dict[str, bytes]:
        data = self.data
        root = self.metadata_offset
        if self.metadata_size < 16 or root + 16 > len(data):
            raise PeMetadataError("truncated_metadata")
        if data[root : root + 4] != b"BSJB":
            raise PeMetadataError("invalid_pe")
        version_length = _read_u32(data, root + 12)
        if version_length > 512:
            raise PeMetadataError("bounds_exceeded")
        position = root + 16 + version_length
        if position + 4 > root + self.metadata_size:
            raise PeMetadataError("truncated_metadata")
        # Align to 4 relative to metadata root.
        aligned = (position - root + 3) & ~3
        position = root + aligned
        if position + 4 > root + self.metadata_size:
            raise PeMetadataError("truncated_metadata")
        _flags = _read_u16(data, position)
        stream_count = _read_u16(data, position + 2)
        position += 4
        if stream_count > 32:
            raise PeMetadataError("invalid_pe")
        streams: dict[str, bytes] = {}
        for _ in range(stream_count):
            if position + 8 > root + self.metadata_size:
                raise PeMetadataError("truncated_metadata")
            stream_offset = _read_u32(data, position)
            stream_size = _read_u32(data, position + 4)
            position += 8
            name_start = position
            name_end = data.find(b"\x00", name_start, root + self.metadata_size)
            if name_end < 0 or name_end - name_start > 32:
                raise PeMetadataError("truncated_metadata")
            name = data[name_start:name_end].decode("ascii", errors="replace")
            name_length = name_end - name_start + 1
            position += name_length
            position += (-name_length) % 4
            if stream_offset + stream_size > self.metadata_size:
                raise PeMetadataError("truncated_metadata")
            absolute = self.metadata_offset + stream_offset
            if absolute + stream_size > len(data):
                raise PeMetadataError("truncated_metadata")
            streams[name] = data[absolute : absolute + stream_size]
        return streams

    def rva_to_offset(self, rva: int, length: int = 1) -> int:
        if rva < 0 or length < 0:
            raise PeMetadataError("invalid_offset")
        end_rva = rva + length
        for section in self.sections:
            section_start = section.virtual_address
            section_end = section_start + section.raw_size
            if (
                section_start <= rva < section_end
                and end_rva <= section_end
            ):
                relative = rva - section_start
                if relative + length > section.raw_size:
                    raise PeMetadataError("invalid_offset")
                offset = section.raw_pointer + relative
                if offset < 0 or offset + length > len(self.data):
                    raise PeMetadataError("truncated_metadata")
                return offset
        raise PeMetadataError("invalid_offset")

    def _type_name(self, table: int, rid: int) -> tuple[str, str]:
        key = table * 1_000_000 + rid
        cached = self._type_names.get(key)
        if cached is not None:
            return cached
        if table == 2:
            row = self.tables.read_row(2, rid)
            name = self.tables.string_at(row[1])
            namespace = self.tables.string_at(row[2])
        elif table == 1:
            row = self.tables.read_row(1, rid)
            name = self.tables.string_at(row[1])
            namespace = self.tables.string_at(row[2])
        else:
            return ("", "")
        full = f"{namespace}.{name}" if namespace else name
        result = (name, full)
        self._type_names[key] = result
        return result

    def _load_type_maps(self) -> None:
        type_count = self.tables.row_count(2)
        self._type_rows = [self.tables.read_row(2, rid) for rid in range(1, type_count + 1)]
        field_count = self.tables.row_count(4)
        method_count = self.tables.row_count(6)
        field_owner: dict[int, int] = {}
        method_owner: dict[int, int] = {}
        for index, row in enumerate(self._type_rows, start=1):
            next_row = self._type_rows[index] if index < type_count else None
            field_start = row[4]
            field_end = next_row[4] if next_row is not None else field_count + 1
            for field_rid in range(max(1, field_start), min(field_end, field_count + 1)):
                field_owner[field_rid] = index
            method_start = row[5]
            method_end = next_row[5] if next_row is not None else method_count + 1
            for method_rid in range(max(1, method_start), min(method_end, method_count + 1)):
                method_owner[method_rid] = index
            full_name = self.tables.string_at(row[1])
            namespace = self.tables.string_at(row[2])
            full = f"{namespace}.{full_name}" if namespace else full_name
            self._type_names[index] = (full_name, full)
        self._field_owner = field_owner
        self._method_owner = method_owner

    def type_simple_name(self, table: int, rid: int) -> str:
        return self._type_name(table, rid)[0]

    def type_full_name(self, table: int, rid: int) -> str:
        return self._type_name(table, rid)[1]

    def type_rids(self) -> list[int]:
        return list(range(1, self.tables.row_count(2) + 1))

    def resolve_token_type_name(self, token: int) -> str:
        table = (token >> 24) & 0xFF
        rid = token & 0x00FFFFFF
        if table in (1, 2):
            return self.type_simple_name(table, rid)
        if table == 0x1B:  # TypeSpec
            blob = self.tables.blob_at(self.tables.read_row(27, rid)[0])
            if blob and blob[0] in (0x11, 0x12):
                value, _ = _compressed_uint_from(blob, 1)
                coded = value
                tag = coded & 0x3
                inner_rid = coded >> 2
                inner_table = {0: 2, 1: 1}.get(tag)
                if inner_table is not None and inner_rid:
                    return self.type_simple_name(inner_table, inner_rid)
        return ""

    def field_name_from_token(self, token: int) -> str | None:
        table = (token >> 24) & 0xFF
        rid = token & 0x00FFFFFF
        if table == 0x04:
            row = self.tables.read_row(4, rid)
            return self.tables.string_at(row[1])
        if table == 0x0A:
            row = self.tables.read_row(10, rid)
            return self.tables.string_at(row[1])
        return None

    def field_type_name_from_token(self, token: int) -> str | None:
        table = (token >> 24) & 0xFF
        rid = token & 0x00FFFFFF
        if table != 0x04:
            return None
        row = self.tables.read_row(4, rid)
        blob = self.tables.blob_at(row[2])
        if not blob or blob[0] != 0x06 or len(blob) < 2:
            return None
        element = blob[1]
        if element not in (0x11, 0x12):
            return None
        try:
            coded, _position = _compressed_uint_from(blob, 2)
        except PeMetadataError:
            return None
        tag = coded & 0x3
        inner_rid = coded >> 2
        inner_table = {0: 2, 1: 1}.get(tag)
        if inner_table is None or not inner_rid:
            return None
        return self.type_simple_name(inner_table, inner_rid)

    def method_info_from_token(
        self, token: int
    ) -> tuple[str, str, int, bool, int] | None:
        """Return (method_name, declaring_type_simple, param_count, has_this, owner_type_rid)."""
        table = (token >> 24) & 0xFF
        rid = token & 0x00FFFFFF
        if table == 0x06:
            row = self.tables.read_row(6, rid)
            name = self.tables.string_at(row[3])
            flags = row[2]
            signature = self.tables.blob_at(row[4])
            param_count, sig_has_this = _signature_shape(signature)
            static = bool(flags & 0x0010)
            has_this = (not static) and (sig_has_this or not static)
            owner_rid = (self._method_owner or {}).get(rid)
            owner_name = (
                self.type_simple_name(2, owner_rid) if owner_rid is not None else ""
            )
            return name, owner_name, param_count, has_this, owner_rid or 0
        if table == 0x0A:
            row = self.tables.read_row(10, rid)
            name = self.tables.string_at(row[1])
            signature = self.tables.blob_at(row[2])
            param_count, has_this = _signature_shape(signature)
            class_coded = row[0]
            decoded = self.tables.decode_coded("mrp", class_coded)
            declaring = ""
            if decoded is not None:
                class_table, class_rid = decoded
                if class_table in (1, 2):
                    declaring = self.type_simple_name(class_table, class_rid)
                elif class_table == 27:
                    blob = self.tables.blob_at(self.tables.read_row(27, class_rid)[0])
                    if blob and blob[0] in (0x11, 0x12):
                        value, _ = _compressed_uint_from(blob, 1)
                        tag = value & 0x3
                        inner_table = {0: 2, 1: 1}.get(tag)
                        if inner_table is not None and value >> 2:
                            declaring = self.type_simple_name(inner_table, value >> 2)
            return name, declaring, param_count, has_this, 0
        return None

    def type_base_info(self, type_rid: int) -> tuple[int | None, str]:
        row = self.tables.read_row(2, type_rid)
        decoded = self.tables.decode_coded("tdor", row[3])
        if decoded is None:
            return None, ""
        table, rid = decoded
        if table == 2:
            return rid, self.type_simple_name(2, rid)
        if table == 1:
            return None, self.type_simple_name(1, rid)
        return None, ""


def _signature_shape(signature: bytes) -> tuple[int, bool]:
    if not signature:
        return 0, False
    calling_convention = signature[0]
    has_this = bool(calling_convention & 0x20)
    position = 1
    try:
        if calling_convention & 0x10:
            _generic_count, position = _compressed_uint_from(signature, position)
        param_count, position = _compressed_uint_from(signature, position)
    except PeMetadataError as exc:
        raise PeMetadataError("bounds_exceeded") from exc
    if param_count > MAX_SIGNATURE_PARAMS or param_count > len(signature) - position:
        raise PeMetadataError("bounds_exceeded")
    return param_count, has_this


# ---------------------------------------------------------------------------
# CIL decoding
# ---------------------------------------------------------------------------

_SHORT_INLINE_OPS = {
    0x0E, 0x0F, 0x10, 0x11, 0x12, 0x13, 0x1F,
    0x2B, 0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37,
    0xDE,
}
_I32_OPS = {0x20, 0x38, 0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44, 0xDD}
_TOKEN_OPS = {
    0x27, 0x28, 0x29, 0x6F, 0x70, 0x71, 0x72, 0x73, 0x74, 0x75, 0x79,
    0x7B, 0x7C, 0x7D, 0x7E, 0x7F, 0x80, 0x81, 0x8C, 0x8D, 0x8F, 0xA3,
    0xA4, 0xA5, 0xC2, 0xC6, 0xD0,
}
_SHORT_BRANCH_OPS = {
    0x2B, 0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37, 0xDE
}
_LONG_BRANCH_OPS = {0x38, 0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44, 0xDD}
_UNCONDITIONAL_TRANSFER_OPS = {0x2A, 0x2B, 0x38, 0x7A, 0xDC, 0xDD, 0xDE}
_FE_OPERANDS: dict[int, tuple[str, int]] = {
    0x06: ("token", 4),
    0x07: ("token", 4),
    0x09: ("u16", 2),
    0x0A: ("u16", 2),
    0x0B: ("u16", 2),
    0x0C: ("u16", 2),
    0x0D: ("u16", 2),
    0x0E: ("u16", 2),
    0x12: ("u8", 1),
    0x15: ("token", 4),
    0x16: ("token", 4),
    0x19: ("u8", 1),
    0x1C: ("token", 4),
}


@dataclass(frozen=True)
class _Instruction:
    offset: int
    opcode: int
    operand: object = None


@dataclass(frozen=True)
class _DecodedMethod:
    instructions: tuple[_Instruction, ...]
    branch_targets: frozenset[int]


def _decode_method(reader: _PeReader, rva: int) -> _DecodedMethod:
    data = reader.data
    if rva == 0:
        return _DecodedMethod((), frozenset())
    header_offset = reader.rva_to_offset(rva, 1)
    first = data[header_offset]
    header_format = first & 0x03
    if header_format == 0x02:
        code_size = first >> 2
        if code_size > MAX_METHOD_BODY_BYTES:
            raise PeMetadataError("bounds_exceeded")
        if code_size == 0:
            return _DecodedMethod((), frozenset())
        code_offset = reader.rva_to_offset(rva + 1, code_size)
    elif header_format == 0x03:
        header_offset = reader.rva_to_offset(rva, 12)
        flags_size = _read_u16(data, header_offset)
        header_words = flags_size >> 12
        if header_words < 3:
            raise PeMetadataError("invalid_pe")
        header_bytes = header_words * 4
        header_offset = reader.rva_to_offset(rva, header_bytes)
        code_size = _read_u32(data, header_offset + 4)
        if code_size > MAX_METHOD_BODY_BYTES:
            raise PeMetadataError("bounds_exceeded")
        if code_size == 0:
            return _DecodedMethod((), frozenset())
        code_offset = reader.rva_to_offset(rva + header_bytes, code_size)
    else:
        raise PeMetadataError("invalid_pe")
    code = data[code_offset : code_offset + code_size]
    if not code:
        return _DecodedMethod((), frozenset())

    instructions: list[_Instruction] = []
    branch_targets: set[int] = set()
    position = 0
    while position < len(code):
        if len(instructions) >= MAX_INSTRUCTIONS_PER_METHOD:
            raise PeMetadataError("bounds_exceeded")
        start = position
        opcode_byte = code[position]
        position += 1
        if opcode_byte == 0xFE:
            if position >= len(code):
                raise PeMetadataError("bounds_exceeded")
            second = code[position]
            position += 1
            opcode = 0xFE00 | second
            operand_kind, width = _FE_OPERANDS.get(second, ("none", 0))
            if operand_kind == "none" and second not in (
                0x00, 0x01, 0x02, 0x03, 0x04, 0x05, 0x0F, 0x11, 0x13, 0x14,
                0x17, 0x18, 0x1A, 0x1D, 0x1E,
            ):
                raise PeMetadataError("invalid_pe")
        else:
            opcode = opcode_byte
            operand_kind = "none"
            width = 0
            if opcode in _SHORT_INLINE_OPS:
                operand_kind, width = "i8", 1
            elif opcode in _I32_OPS:
                operand_kind, width = "i32", 4
            elif opcode == 0x21:
                operand_kind, width = "i64", 8
            elif opcode == 0x22:
                operand_kind, width = "r4", 4
            elif opcode == 0x23:
                operand_kind, width = "r8", 8
            elif opcode in _TOKEN_OPS:
                operand_kind, width = "token", 4
            elif opcode == 0x45:
                operand_kind, width = "switch", 0

        operand: object = None
        if operand_kind == "i8":
            if position + 1 > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = struct.unpack_from("<b", code, position)[0]
            position += 1
        elif operand_kind == "u8":
            if position + 1 > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = code[position]
            position += 1
        elif operand_kind == "u16":
            if position + 2 > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = struct.unpack_from("<H", code, position)[0]
            position += 2
        elif operand_kind == "i32":
            if position + 4 > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = struct.unpack_from("<i", code, position)[0]
            position += 4
        elif operand_kind == "i64":
            if position + 8 > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = struct.unpack_from("<q", code, position)[0]
            position += 8
        elif operand_kind in ("r4", "r8"):
            if position + width > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = code[position : position + width]
            position += width
        elif operand_kind == "token":
            if position + 4 > len(code):
                raise PeMetadataError("bounds_exceeded")
            operand = struct.unpack_from("<I", code, position)[0]
            position += 4
        elif operand_kind == "switch":
            if position + 4 > len(code):
                raise PeMetadataError("bounds_exceeded")
            count = struct.unpack_from("<I", code, position)[0]
            position += 4
            if count > MAX_INSTRUCTIONS_PER_METHOD or count > (len(code) - position) // 4:
                raise PeMetadataError("bounds_exceeded")
            next_ip = start + 5 + 4 * count
            targets = []
            for _ in range(count):
                delta = struct.unpack_from("<i", code, position)[0]
                position += 4
                target = next_ip + delta
                if target < 0 or target > len(code):
                    raise PeMetadataError("bounds_exceeded")
                targets.append(target)
            operand = tuple(targets)

        instruction = _Instruction(start, opcode, operand)
        instructions.append(instruction)
        next_offset = position
        if opcode in _SHORT_BRANCH_OPS and isinstance(operand, int):
            branch_targets.add(next_offset + operand)
        elif opcode in _LONG_BRANCH_OPS and isinstance(operand, int):
            branch_targets.add(next_offset + operand)
        elif opcode == 0x45 and isinstance(operand, tuple):
            branch_targets.update(operand)
    return _DecodedMethod(tuple(instructions), frozenset(branch_targets))


# ---------------------------------------------------------------------------
# Symbolic extraction
# ---------------------------------------------------------------------------

@dataclass(frozen=True)
class _Value:
    kind: str
    value: object = None
    identity: str | None = None


def _simple_type(name: str) -> str:
    if not name:
        return ""
    return name.replace("/", ".").rsplit(".", 1)[-1]


def _value_identity(value: _Value) -> str:
    if value.identity:
        return value.identity
    if value.kind == "field" and isinstance(value.value, str):
        return value.value
    if value.kind == "string" and isinstance(value.value, str):
        return value.value
    return ""


def _as_ref(value: _Value) -> str | None:
    if value.kind in ("string", "field", "type"):
        return str(value.value) if value.value is not None else None
    if value.kind == "object" and value.value:
        return str(value.value)
    return None


class _Extractor:
    def __init__(
        self,
        reader: _PeReader,
        *,
        assembly_name: str,
        target_controllers: frozenset[str] | None,
    ) -> None:
        self.reader = reader
        self.assembly_name = assembly_name
        self.target_controllers = target_controllers
        self._decoded_instructions = 0
        self.record_type_tables = self._extract_record_type_tables()
        self._factsets: dict[str, ControllerFactSet] = {}
        self._extracted_types: set[int] = set()
        self._type_full_to_rid: dict[str, int] = {}
        self._simple_name_to_rids: dict[str, list[int]] = {}
        self._type_rid_to_name: dict[int, str] = {}
        for rid in reader.type_rids():
            simple = reader.type_simple_name(2, rid)
            full = reader.type_full_name(2, rid)
            if full:
                self._type_full_to_rid.setdefault(full, rid)
            self._simple_name_to_rids.setdefault(simple, []).append(rid)
            self._type_rid_to_name[rid] = full or simple

    def _decode(self, rva: int):
        decoded = _decode_method(self.reader, rva)
        self._decoded_instructions += len(decoded.instructions)
        if self._decoded_instructions > MAX_TOTAL_INSTRUCTIONS_PER_ASSEMBLY:
            raise PeMetadataError("bounds_exceeded")
        return decoded

    def _is_record_type(self, type_rid: int) -> bool:
        seen: set[int] = set()
        current = type_rid
        for _ in range(16):
            if current is None or current in seen:
                break
            seen.add(current)
            simple = self.reader.type_simple_name(2, current)
            if simple == "RecordTypeBase":
                return True
            base_rid, _base_name = self.reader.type_base_info(current)
            if base_rid is None:
                break
            current = base_rid
        return False

    def _methods_of_type(self, type_rid: int) -> list[tuple[int, str, int]]:
        owner_map = self.reader._method_owner or {}
        method_count = self.reader.tables.row_count(6)
        result = []
        for rid in range(1, method_count + 1):
            if owner_map.get(rid) != type_rid:
                continue
            row = self.reader.tables.read_row(6, rid)
            result.append((rid, self.reader.tables.string_at(row[3]), row[0]))
        return result

    def _extract_record_type_tables(self) -> dict[str, str]:
        result: dict[str, str] = {}
        for type_rid in self.reader.type_rids():
            if not self._is_record_type(type_rid):
                continue
            for method_rid, method_name, _rva in self._methods_of_type(type_rid):
                if method_name not in ("get_TableName", "GetTableName"):
                    continue
                # Skip abstract/native methods without a body.
                row = self.reader.tables.read_row(6, method_rid)
                if row[0] == 0:
                    continue
                decoded = self._decode(row[0])
                literals: list[str] = []
                for instruction in decoded.instructions:
                    if instruction.opcode == 0x72 and isinstance(instruction.operand, int):
                        token = instruction.operand
                        if (token >> 24) == 0x70:
                            literals.append(
                                self.reader.tables.user_string_at(token & 0x00FFFFFF)
                            )
                if len(literals) == 1 and literals[0]:
                    result[self.reader.type_simple_name(2, type_rid)] = literals[0]
        return result

    def extract(self) -> tuple[dict[str, ControllerFactSet], dict[str, str]]:
        if self.target_controllers is None:
            target_rids = [
                rid
                for rid in self.reader.type_rids()
                if not self.reader.type_simple_name(2, rid).startswith("<")
            ]
        else:
            target_rids = []
            for name in sorted(self.target_controllers):
                rid = self._type_full_to_rid.get(name)
                matches = [rid] if rid is not None else list(
                    self._simple_name_to_rids.get(name, ())
                )
                for match in matches:
                    if match is not None and match not in target_rids:
                        target_rids.append(match)
        for rid in target_rids:
            self._extract_type_and_bases(rid)
        return self._factsets, self.record_type_tables

    def _extract_type_and_bases(self, type_rid: int) -> None:
        pending = [type_rid]
        visited: set[int] = set()
        while pending:
            current = pending.pop(0)
            if current in visited:
                continue
            visited.add(current)
            if current not in self._extracted_types:
                self._extract_single_type(current)
            base_rid, _base_name = self.reader.type_base_info(current)
            if base_rid is not None and base_rid not in visited:
                pending.append(base_rid)

    def _extract_single_type(self, type_rid: int) -> None:
        self._extracted_types.add(type_rid)
        type_simple = self.reader.type_simple_name(2, type_rid)
        type_name = self.reader.type_full_name(2, type_rid) or type_simple
        base_rid, base_name = self.reader.type_base_info(type_rid)
        base_type = None
        if base_rid is not None:
            base_type = (
                self.reader.type_full_name(2, base_rid)
                or self.reader.type_simple_name(2, base_rid)
            )
        elif base_name:
            base_type = _simple_type(base_name)
        facts: list[DescriptorFact] = []
        seen_facts: set[DescriptorFact] = set()
        known_descriptors: set[str] = set()
        pending_relations: dict[str, dict[str, str]] = {}
        emitted_relations: set[tuple[str, str, str]] = set()
        visited_methods: set[int] = set()

        def add_fact(item: DescriptorFact) -> None:
            if item in seen_facts:
                return
            seen_facts.add(item)
            facts.append(item)
            if item.fact_kind in ("table_name", "base_table_name", "record_type"):
                known_descriptors.add(item.field_identity)

        methods = self._methods_of_type(type_rid)
        relevant_names = {"InitializeComponent", "PrepareDataDescriptor", ".ctor"}
        for method_rid, method_name, _rva in sorted(methods, key=lambda item: item[0]):
            if method_name not in relevant_names:
                continue
            self._run_method(
                method_rid,
                type_name=type_name,
                provenance=method_name,
                depth=0,
                visited_methods=visited_methods,
                known_descriptors=known_descriptors,
                pending_relations=pending_relations,
                emitted_relations=emitted_relations,
                add_fact=add_fact,
            )

        ordered = tuple(
            sorted(
                facts,
                key=lambda item: (
                    item.declaring_type,
                    item.field_identity,
                    item.fact_kind,
                    item.target_identifier or "",
                    item.related_field_identity or "",
                    item.provenance,
                ),
            )
        )
        self._factsets[type_name] = ControllerFactSet(
            controller_type=type_name,
            assembly_name=self.assembly_name,
            base_type=base_type,
            facts=ordered,
        )

    def _run_method(
        self,
        method_rid: int,
        *,
        type_name: str,
        provenance: str,
        depth: int,
        visited_methods: set[int],
        known_descriptors: set[str],
        pending_relations: dict[str, dict[str, str]],
        emitted_relations: set[tuple[str, str, str]],
        add_fact,
    ) -> None:
        if method_rid in visited_methods or depth > 8:
            return
        visited_methods.add(method_rid)
        row = self.reader.tables.read_row(6, method_rid)
        rva = row[0]
        if rva == 0:
            return
        decoded = self._decode(rva)
        method_name = self.reader.tables.string_at(row[3])
        flags = row[2]
        static_method = bool(flags & 0x0010)
        stack: list[_Value] = []
        locals_map: dict[int, _Value] = {}
        field_object_types: dict[str, str] = {}
        branch_targets = decoded.branch_targets

        def pop_value() -> _Value:
            if stack:
                return stack.pop()
            return _Value("unknown")

        def push(value: _Value) -> None:
            stack.append(value)

        for instruction in decoded.instructions:
            if instruction.offset in branch_targets:
                stack.clear()
            opcode = instruction.opcode
            operand = instruction.operand
            if opcode == 0x02:  # ldarg.0
                push(_Value("this") if not static_method else _Value("arg", 0))
            elif opcode in (0x03, 0x04, 0x05):
                push(_Value("arg", opcode - 0x02))
            elif opcode in (0x0E, 0xFE09, 0xFE0A) and isinstance(operand, int):
                if operand == 0 and not static_method:
                    push(_Value("this"))
                else:
                    push(_Value("arg", operand))
            elif opcode in (0x10, 0xFE0B):
                pop_value()
            elif opcode in (0x06, 0x07, 0x08, 0x09):
                push(locals_map.get(opcode - 0x06, _Value("unknown")))
            elif opcode in (0x11, 0xFE0C) and isinstance(operand, int):
                push(locals_map.get(operand, _Value("unknown")))
            elif opcode in (0x0A, 0x0B, 0x0C, 0x0D):
                locals_map[opcode - 0x0A] = pop_value()
            elif opcode in (0x13, 0xFE0E) and isinstance(operand, int):
                locals_map[operand] = pop_value()
            elif opcode in (0x12, 0xFE0D, 0x0F, 0xFE0A):
                push(_Value("unknown"))
            elif opcode == 0x14:
                push(_Value("null"))
            elif opcode == 0x72 and isinstance(operand, int):
                text = self.reader.tables.user_string_at(operand & 0x00FFFFFF)
                push(_Value("string", text))
            elif opcode == 0xD0 and isinstance(operand, int):
                type_text = self.reader.resolve_token_type_name(operand)
                if type_text:
                    push(_Value("type", _simple_type(type_text), identity=type_text))
                else:
                    push(_Value("unknown"))
            elif opcode == 0x25:  # dup
                push(stack[-1] if stack else _Value("unknown"))
            elif opcode == 0x26:  # pop
                pop_value()
            elif opcode in (0x15, 0x16, 0x17, 0x18, 0x19, 0x1A, 0x1B, 0x1C, 0x1D, 0x1E):
                push(_Value("int", opcode - 0x16 if opcode >= 0x16 else -1))
            elif opcode in (0x1F, 0x20) and isinstance(operand, int):
                push(_Value("int", operand))
            elif opcode == 0x21 and isinstance(operand, int):
                push(_Value("int", operand))
            elif opcode == 0x7B and isinstance(operand, int):  # ldfld
                pop_value()
                field_name = self.reader.field_name_from_token(operand) or ""
                if field_name:
                    field_type = field_object_types.get(field_name)
                    if field_type is None:
                        field_type = (
                            self.reader.field_type_name_from_token(operand) or ""
                        )
                    if (
                        "InfoJoinDescriptor" in field_type
                        or "OneToOneJoinDescriptor" in field_type
                    ):
                        push(
                            _Value("object", field_type, identity=field_name)
                        )
                    else:
                        push(_Value("field", field_name, identity=field_name))
                else:
                    push(_Value("unknown"))
            elif opcode in (0x7E,) and isinstance(operand, int):  # ldsfld
                field_name = self.reader.field_name_from_token(operand) or ""
                if field_name:
                    push(_Value("field", field_name, identity=field_name))
                else:
                    push(_Value("unknown"))
            elif opcode in (0x7C, 0x7F) and isinstance(operand, int):
                pop_value()
                field_name = self.reader.field_name_from_token(operand) or ""
                push(_Value("field", field_name, identity=field_name))
            elif opcode == 0x7D and isinstance(operand, int):  # stfld
                stored_value = pop_value()
                pop_value()
                field_name = self.reader.field_name_from_token(operand) or ""
                if field_name and stored_value.kind == "object":
                    field_object_types[field_name] = str(stored_value.value)
            elif opcode == 0x7D:
                pop_value()
                pop_value()
            elif opcode == 0x80:  # stsfld
                pop_value()
            elif opcode == 0x8D:  # newarr
                pop_value()
                push(_Value("array", []))
            elif opcode in (0xA2, 0xA3, 0xA4):  # stelem*
                value = pop_value()
                pop_value()  # index
                array_value = pop_value()
                if array_value.kind == "array" and isinstance(array_value.value, list):
                    array_value.value.append(value)
                push(_Value("unknown"))
            elif opcode in (0x8C, 0x75, 0xA5, 0x79) and isinstance(operand, int):
                # castclass / isinst / unbox.any / unbox preserve a single value.
                if opcode in (0x8C, 0x75):
                    pass
                else:
                    pop_value()
                    push(_Value("unknown"))
            elif opcode in (0x70, 0x71, 0x81) and isinstance(operand, int):
                # cpobj / ldobj / stobj consume values; keep stack balanced loosely.
                if opcode == 0x71:
                    pop_value()
                    push(_Value("unknown"))
                elif opcode == 0x81:
                    pop_value()
                    pop_value()
                else:
                    pop_value()
                    pop_value()
            elif opcode == 0x73 and isinstance(operand, int):  # newobj
                callee = self.reader.method_info_from_token(operand)
                if callee is not None:
                    _name, declaring, param_count, has_this, _owner = callee
                    for _ in range(param_count):
                        pop_value()
                    obj_type = _simple_type(declaring)
                    push(
                        _Value(
                            "object",
                            obj_type,
                            identity=f"object@{instruction.offset}",
                        )
                    )
                else:
                    push(_Value("unknown"))
            elif opcode in (0x28, 0x6F) and isinstance(operand, int):  # call / callvirt
                callee = self.reader.method_info_from_token(operand)
                if callee is None:
                    push(_Value("unknown"))
                    continue
                callee_name, declaring, param_count, has_this, owner_rid = callee
                args = [pop_value() for _ in range(param_count)]
                args.reverse()
                receiver = pop_value() if has_this else _Value("unknown")
                declaring_simple = _simple_type(declaring)

                if callee_name == "GetTypeFromHandle":
                    arg = args[0] if args else _Value("unknown")
                    if arg.kind == "type":
                        push(arg)
                    else:
                        push(_Value("unknown"))
                    continue

                self._handle_call(
                    callee_name=callee_name,
                    declaring_type=declaring_simple,
                    receiver=receiver,
                    args=args,
                    type_name=type_name,
                    provenance=provenance,
                    instruction_offset=instruction.offset,
                    known_descriptors=known_descriptors,
                    pending_relations=pending_relations,
                    emitted_relations=emitted_relations,
                    add_fact=add_fact,
                )

                # Follow helper methods invoked on this within the same type.
                if receiver.kind == "this" and (operand >> 24) == 0x06:
                    helper_method_rid = operand & 0x00FFFFFF
                    helper_owner_rid = (self.reader._method_owner or {}).get(
                        helper_method_rid
                    )
                    if (
                        helper_owner_rid is not None
                        and callee_name != "get_TableName"
                        and self.reader.type_full_name(2, helper_owner_rid)
                        == type_name
                    ):
                        self._run_method(
                            helper_method_rid,
                            type_name=type_name,
                            provenance="helper",
                            depth=depth + 1,
                            visited_methods=visited_methods,
                            known_descriptors=known_descriptors,
                            pending_relations=pending_relations,
                            emitted_relations=emitted_relations,
                            add_fact=add_fact,
                        )
            elif opcode in (0x2A, 0x7A, 0xDC, 0xFE11, 0xFE1A):
                stack.clear()
            elif opcode in (0x2B, 0x38, 0xDD, 0xDE):
                stack.clear()
            elif opcode == 0x45:
                pop_value()
                stack.clear()
            elif opcode in (0x2C, 0x2D, 0x2E, 0x2F, 0x30, 0x31, 0x32, 0x33, 0x34, 0x35, 0x36, 0x37,
                            0x39, 0x3A, 0x3B, 0x3C, 0x3D, 0x3E, 0x3F, 0x40, 0x41, 0x42, 0x43, 0x44):
                pop_value()
            elif opcode in (0x59, 0x5A, 0x5B, 0x5C, 0x5D, 0x5E, 0x5F, 0x60, 0x61, 0x62, 0x63, 0x64, 0x65):
                pop_value()
                pop_value()
                push(_Value("unknown"))
            elif opcode in (0x66, 0x67, 0x68, 0x69, 0x6A, 0x6B, 0x6C, 0x6D, 0x6E, 0xD1, 0xD2, 0xD3, 0xE0):
                pass
            # Other instructions are intentionally side-effect free for stack shape.

    def _handle_call(
        self,
        *,
        callee_name: str,
        declaring_type: str,
        receiver: _Value,
        args: list[_Value],
        type_name: str,
        provenance: str,
        instruction_offset: int,
        known_descriptors: set[str],
        pending_relations: dict[str, dict[str, str]],
        emitted_relations: set[tuple[str, str, str]],
        add_fact,
    ) -> None:
        declaring_simple = declaring_type
        arg = args[0] if args else _Value("unknown")
        receiver_id = _value_identity(receiver) or f"{declaring_simple}.{callee_name}@{instruction_offset}"

        def emit(
            fact_kind: str,
            target: str | None = None,
            related: str | None = None,
            field_identity: str | None = None,
        ) -> None:
            add_fact(
                DescriptorFact(
                    declaring_type=type_name,
                    field_identity=field_identity or receiver_id,
                    fact_kind=fact_kind,
                    target_identifier=target,
                    related_field_identity=related,
                    provenance=provenance,
                )
            )

        # Grid root / null nested grid.
        if callee_name == "set_DataTableName":
            if arg.kind == "null":
                emit("null_nested_grid", None)
            else:
                ref = _as_ref(arg)
                if ref:
                    emit("grid_root_name", ref)
            return

        # Relations: ParentTable / ChildTable set on a relation object.
        if callee_name in ("set_ParentTable", "set_ChildTable"):
            ref = _as_ref(arg)
            if not ref:
                return
            parts = pending_relations.setdefault(receiver_id, {})
            if callee_name == "set_ParentTable":
                parts["parent"] = ref
            else:
                parts["child"] = ref
            if "parent" in parts and "child" in parts:
                parent = parts["parent"]
                child = parts["child"]
                key = (receiver_id, child, parent)
                if key not in emitted_relations:
                    emitted_relations.add(key)
                    emit("relation", child, parent)
            return

        # Explicit lookup assignments.
        if callee_name in (
            "set_LookupTableName",
            "set_SimpleLookup",
            "set_LookupTable",
            "set_LookupName",
            "AddLookupTable",
        ):
            for item in self._flatten_arg_values(arg):
                ref = _as_ref(item)
                if ref:
                    emit("lookup_table", ref)
            return

        # Descriptor property setters; GridFilter's TableName is ignored.
        if callee_name == "set_TableName":
            if "GridFilter" in declaring_simple:
                return
            ref = _as_ref(arg)
            receiver_type = (
                str(receiver.value) if receiver.kind == "object" else ""
            )
            if (
                "InfoJoinDescriptor" in declaring_simple
                or "InfoJoinDescriptor" in receiver_type
            ):
                if ref:
                    emit("info_join", ref)
                return
            if (
                "OneToOneJoinDescriptor" in declaring_simple
                or "OneToOneJoinDescriptor" in receiver_type
            ):
                if ref:
                    emit("one_to_one_join", ref)
                return
            if "DataTableDescriptor" in declaring_simple:
                if ref:
                    emit("table_name", ref)
                return
            lowered_type = declaring_simple.lower()
            lowered_receiver = receiver_id.lower()
            if (
                "lookup" in lowered_type
                or "lookup" in lowered_receiver
                or "column" in lowered_type
            ):
                if ref:
                    emit("lookup_table", ref)
            return

        if callee_name == "set_BaseTableName":
            if "DataTableDescriptor" in declaring_simple or "Descriptor" in declaring_simple:
                ref = _as_ref(arg)
                if ref:
                    emit("base_table_name", ref)
            return

        if callee_name == "set_RecordType":
            if "DataTableDescriptor" in declaring_simple or "Descriptor" in declaring_simple:
                target = None
                if arg.kind == "type":
                    target = _simple_type(str(arg.value))
                elif arg.kind == "string":
                    target = str(arg.value)
                if target:
                    emit("record_type", target)
            return

        if callee_name in ("Add", "AddRange"):
            items: list[_Value] = []
            for item in self._flatten_arg_values(arg):
                items.append(item)
            receiver_lower = receiver_id.lower()
            declaring_lower = declaring_simple.lower()
            relation_context = "relation" in receiver_lower or "relation" in declaring_lower
            for item in items:
                item_id = _value_identity(item)
                if relation_context or (item_id in pending_relations and len(pending_relations[item_id]) == 2):
                    parts = pending_relations.get(item_id)
                    if parts and "parent" in parts and "child" in parts:
                        key = (item_id, parts["child"], parts["parent"])
                        if key not in emitted_relations:
                            emitted_relations.add(key)
                            emit(
                                "relation",
                                parts["child"],
                                parts["parent"],
                                field_identity=item_id or receiver_id,
                            )
                    continue
                if self._looks_like_descriptor_item(item, item_id, known_descriptors):
                    emit(
                        "register_descriptor",
                        item_id or None,
                        field_identity=item_id or receiver_id,
                    )
            return

    @staticmethod
    def _flatten_arg_values(arg: _Value) -> list[_Value]:
        if arg.kind == "array" and isinstance(arg.value, list):
            return list(arg.value)
        return [arg]

    @staticmethod
    def _looks_like_descriptor_item(
        item: _Value, item_id: str, known_descriptors: set[str]
    ) -> bool:
        lowered_id = item_id.lower()
        if "infojoin" in lowered_id or "onetoone" in lowered_id or "onetone" in lowered_id:
            return False
        if item.kind == "field":
            if item_id in known_descriptors:
                return True
            return "descriptor" in lowered_id
        if item.kind == "object":
            lowered_type = str(item.value).lower()
            if "infojoin" in lowered_type or "onetoone" in lowered_type:
                return False
            return "descriptor" in lowered_type
        return False


def extract_assembly_facts(
    data: bytes,
    *,
    assembly_name: str,
    target_controllers: frozenset[str] | None = None,
) -> tuple[dict[str, ControllerFactSet], dict[str, str]]:
    """Extract normalized descriptor facts from an in-memory PE/CLI assembly."""
    if len(data) > MAX_ASSEMBLY_BYTES:
        raise PeMetadataError("too_large")
    try:
        reader = _PeReader(data)
        extractor = _Extractor(
            reader,
            assembly_name=assembly_name,
            target_controllers=target_controllers,
        )
        return extractor.extract()
    except PeMetadataError:
        raise
    except MemoryError as exc:
        raise PeMetadataError("bounds_exceeded") from exc
    except (struct.error, IndexError, ValueError, UnicodeError, OverflowError) as exc:
        raise PeMetadataError("invalid_pe") from exc


__all__ = [
    "MAX_ASSEMBLY_BYTES",
    "MAX_INSTRUCTIONS_PER_METHOD",
    "MAX_METADATA_ROWS",
    "MAX_METHOD_BODY_BYTES",
    "MAX_SIGNATURE_PARAMS",
    "MAX_TOTAL_INSTRUCTIONS_PER_ASSEMBLY",
    "PeMetadataError",
    "extract_assembly_facts",
]
