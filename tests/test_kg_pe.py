"""Synthetic PE/CLI tests for the pure-Python metadata and IL decoder."""

from __future__ import annotations

import struct

import pytest

from innova_reader import kg_pe
from innova_reader.kg_forms import DescriptorFact
from innova_reader.kg_pe import (
    MAX_ASSEMBLY_BYTES,
    PeMetadataError,
    extract_assembly_facts,
)

SIG_CTOR = bytes([0x20, 0x00, 0x01])
SIG_SETTER_1 = bytes([0x20, 0x01, 0x01, 0x0E])
SIG_GETTER_0 = bytes([0x20, 0x00, 0x0E])
SIG_STATIC_1 = bytes([0x00, 0x01, 0x01, 0x0E])


def _compressed_uint(value: int) -> bytes:
    if value < 0x80:
        return bytes([value])
    if value < 0x4000:
        return struct.pack(">H", 0x8000 | value)
    return struct.pack(">I", 0xC0000000 | value)


class PeBuilder:
    """Builds tiny synthetic PE32/CLI assemblies without external tools."""

    def __init__(self, assembly_name: str = "Synthetic.Test") -> None:
        self.strings = bytearray(b"\x00")
        self._string_cache: dict[str, int] = {}
        self.user_strings = bytearray(b"\x00")
        self.blobs = bytearray(b"\x00")
        self._blob_cache: dict[bytes, int] = {}
        self.guid = bytearray(16)

        self.type_refs: list[tuple[str, str]] = []
        self.type_defs: list[dict] = []
        self.fields: list[dict] = []
        self.methods: list[dict] = []
        self.member_refs: list[tuple[int, int, int]] = []
        self.assembly_name = assembly_name

    # Heaps
    def s(self, text: str) -> int:
        if text in self._string_cache:
            return self._string_cache[text]
        encoded = text.encode("utf-8") + b"\x00"
        offset = len(self.strings)
        self.strings.extend(encoded)
        self._string_cache[text] = offset
        return offset

    def blob(self, data: bytes) -> int:
        if data in self._blob_cache:
            return self._blob_cache[data]
        offset = len(self.blobs)
        self.blobs.extend(_compressed_uint(len(data)))
        self.blobs.extend(data)
        self._blob_cache[data] = offset
        return offset

    def us(self, text: str) -> int:
        encoded = text.encode("utf-16-le") + b"\x00"
        offset = len(self.user_strings)
        self.user_strings.extend(_compressed_uint(len(encoded)))
        self.user_strings.extend(encoded)
        return offset

    # Tables
    def add_type_ref(self, name: str, namespace: str = "") -> int:
        self.type_refs.append((name, namespace))
        return len(self.type_refs)

    def add_type_def(
        self, name: str, namespace: str = "", extends: tuple[str, int] | None = None
    ) -> int:
        row = {
            "flags": 0x00100001,
            "name": self.s(name),
            "namespace": self.s(namespace),
            "extends": extends,
        }
        self.type_defs.append(row)
        return len(self.type_defs)

    def add_field(self, type_rid: int, name: str) -> int:
        self.fields.append(
            {"owner": type_rid, "flags": 0x0001, "name": self.s(name), "sig": self.blob(b"\x06\x0E")}
        )
        return len(self.fields)

    def add_method(
        self,
        type_rid: int,
        name: str,
        signature: bytes,
        code: bytes | None = None,
        *,
        static: bool = False,
        fat: bool = False,
    ) -> int:
        flags = 0x0080 if static else 0x0086
        self.methods.append(
            {
                "owner": type_rid,
                "name": self.s(name),
                "sig": self.blob(signature),
                "code": code,
                "flags": flags,
                "impl_flags": 0,
                "fat": fat,
            }
        )
        return len(self.methods)

    def add_member_ref(
        self, class_kind: str, class_rid: int, name: str, signature: bytes
    ) -> int:
        tag = {"type_def": 0, "type_ref": 1, "type_spec": 4}[class_kind]
        class_code = (class_rid << 3) | tag
        self.member_refs.append(
            (class_code, self.s(name), self.blob(signature))
        )
        return len(self.member_refs)

    # IL helpers
    def ldstr(self, text: str) -> bytes:
        return b"\x72" + struct.pack("<I", 0x70000000 | self.us(text))

    @staticmethod
    def token(table: str, rid: int) -> int:
        table_id = {"field": 0x04, "method": 0x06, "memberref": 0x0A, "type_def": 0x02, "type_ref": 0x01}[table]
        return (table_id << 24) | rid

    @staticmethod
    def encoded_type_def_or_ref(kind: str, rid: int) -> int:
        tag = {"type_def": 0, "type_ref": 1, "type_spec": 2}[kind]
        return (rid << 2) | tag

    def _assemble_metadata(self, method_rvas: list[int]) -> bytes:
        # Compute TypeDef FieldList / MethodList ranges in table order.
        fields_by_type: dict[int, list[int]] = {}
        for index, field in enumerate(self.fields, start=1):
            fields_by_type.setdefault(field["owner"], []).append(index)
        methods_by_type: dict[int, list[int]] = {}
        for index, method in enumerate(self.methods, start=1):
            methods_by_type.setdefault(method["owner"], []).append(index)

        field_cursor = 1
        method_cursor = 1
        encoded_typedefs = []
        for type_index, row in enumerate(self.type_defs, start=1):
            field_ids = fields_by_type.get(type_index, [])
            method_ids = methods_by_type.get(type_index, [])
            field_start = field_ids[0] if field_ids else field_cursor
            method_start = method_ids[0] if method_ids else method_cursor
            field_cursor += len(field_ids)
            method_cursor += len(method_ids)
            extends = row["extends"]
            extends_code = 0
            if extends is not None:
                extends_code = self.encoded_type_def_or_ref(extends[0], extends[1])
            encoded_typedefs.append(
                struct.pack(
                    "<IHHHHH",
                    row["flags"],
                    row["name"],
                    row["namespace"],
                    extends_code,
                    field_start,
                    method_start,
                )
            )

        # Flatten fields/methods in type order, matching the range assumptions.
        ordered_fields = []
        ordered_methods = []
        for type_index in range(1, len(self.type_defs) + 1):
            ordered_fields.extend(fields_by_type.get(type_index, []))
            ordered_methods.extend(methods_by_type.get(type_index, []))

        field_rows = []
        for index in range(1, len(self.fields) + 1):
            field = self.fields[index - 1]
            field_rows.append(struct.pack("<HHH", field["flags"], field["name"], field["sig"]))
        assert ordered_fields == list(range(1, len(self.fields) + 1))

        method_rows = []
        for index in range(1, len(self.methods) + 1):
            method = self.methods[index - 1]
            method_rows.append(
                struct.pack(
                    "<IHHHHH",
                    method_rvas[index - 1],
                    method["impl_flags"],
                    method["flags"],
                    method["name"],
                    method["sig"],
                    1,
                )
            )
        assert ordered_methods == list(range(1, len(self.methods) + 1))

        module_row = struct.pack("<HHHHH", 0, self.s("<Module>"), 1, 0, 0)
        type_ref_rows = [
            struct.pack("<HHH", 0, self.s(name), self.s(namespace))
            for name, namespace in self.type_refs
        ]
        member_ref_rows = [
            struct.pack("<HHH", class_code, name_idx, sig_idx)
            for class_code, name_idx, sig_idx in self.member_refs
        ]
        assembly_row = struct.pack(
            "<IHHHHIHHH",
            0x8004,
            1,
            0,
            0,
            0,
            0,
            0,
            self.s(self.assembly_name),
            0,
        )

        table_rows: dict[int, list[bytes]] = {
            0: [module_row],
            1: type_ref_rows,
            2: encoded_typedefs,
            4: field_rows,
            6: method_rows,
            10: member_ref_rows,
            32: [assembly_row],
        }
        table_counts = {table: len(rows) for table, rows in table_rows.items()}

        valid_mask = 0
        counts_blob = bytearray()
        rows_blob = bytearray()
        for table in range(64):
            if table in table_rows:
                valid_mask |= 1 << table
                counts_blob.extend(struct.pack("<I", table_counts[table]))
        for table in range(64):
            if table in table_rows:
                for row in table_rows[table]:
                    rows_blob.extend(row)

        tables_stream = bytearray()
        tables_stream.extend(struct.pack("<IBBBBQQ", 0, 2, 0, 0, 1, valid_mask, 0))
        tables_stream.extend(counts_blob)
        tables_stream.extend(rows_blob)

        streams: list[tuple[str, bytes]] = [
            ("#~", bytes(tables_stream)),
            ("#Strings", bytes(self.strings)),
            ("#US", bytes(self.user_strings)),
            ("#GUID", bytes(self.guid)),
            ("#Blob", bytes(self.blobs)),
        ]
        version = b"v4.0.30319\x00"
        version_padded = version + b"\x00" * ((-len(version)) % 4)
        header_size = 16 + len(version_padded) + 4
        stream_header_size = 0
        for name, _ in streams:
            raw_name = name.encode("ascii") + b"\x00"
            padded = raw_name + b"\x00" * ((-len(raw_name)) % 4)
            stream_header_size += 8 + len(padded)
        data_start = header_size + stream_header_size
        data_start = (data_start + 3) & ~3

        stream_headers = bytearray()
        stream_data = bytearray()
        cursor = data_start
        for name, payload in streams:
            padding = (-cursor) % 4
            stream_data.extend(b"\x00" * padding)
            cursor += padding
            raw_name = name.encode("ascii") + b"\x00"
            padded_name = raw_name + b"\x00" * ((-len(raw_name)) % 4)
            stream_headers.extend(struct.pack("<II", cursor, len(payload)))
            stream_headers.extend(padded_name)
            stream_data.extend(payload)
            cursor += len(payload)

        root = bytearray()
        root.extend(b"BSJB")
        root.extend(struct.pack("<HHI", 1, 1, 0))
        root.extend(struct.pack("<I", len(version_padded)))
        root.extend(version_padded)
        root.extend(struct.pack("<HH", 0, len(streams)))
        root.extend(stream_headers)
        if len(root) < data_start:
            root.extend(b"\x00" * (data_start - len(root)))
        root.extend(stream_data)
        return bytes(root)

    def build(self) -> bytes:
        section = bytearray(0x100)  # reserve for CLI header
        method_rvas: list[int] = []
        for method in self.methods:
            code = method["code"]
            if code is None:
                method_rvas.append(0)
                continue
            if len(section) % 4:
                section.extend(b"\x00" * (4 - (len(section) % 4)))
            rva = 0x2000 + len(section)
            use_fat = method["fat"] or len(code) > 63
            if use_fat:
                body = struct.pack("<HHII", 0x3003, 8, len(code), 0) + code
            else:
                body = bytes([(len(code) << 2) | 0x2]) + code
            section.extend(body)
            method_rvas.append(rva)

        if len(section) % 4:
            section.extend(b"\x00" * (4 - (len(section) % 4)))
        metadata_rva = 0x2000 + len(section)
        metadata = self._assemble_metadata(method_rvas)
        section.extend(metadata)
        metadata_size = len(metadata)

        cli_header = bytearray(72)
        struct.pack_into("<IHH", cli_header, 0, 72, 2, 5)
        struct.pack_into("<II", cli_header, 8, metadata_rva, metadata_size)
        struct.pack_into("<I", cli_header, 16, 1)
        section[0:72] = cli_header

        raw_size = len(section)
        padded_size = (raw_size + 0x1FF) & ~0x1FF
        section.extend(b"\x00" * (padded_size - raw_size))

        headers = bytearray(0x200)
        headers[0:2] = b"MZ"
        struct.pack_into("<I", headers, 0x3C, 0x80)
        headers[0x80:0x84] = b"PE\x00\x00"
        struct.pack_into(
            "<HHIIIHH",
            headers,
            0x84,
            0x014C,
            1,
            0,
            0,
            0,
            0xE0,
            0x0102,
        )
        opt = 0x98
        struct.pack_into("<H", headers, opt, 0x010B)
        struct.pack_into("<I", headers, opt + 32, 0x2000)
        struct.pack_into("<I", headers, opt + 36, 0x200)
        struct.pack_into("<I", headers, opt + 56, 0x4000)
        struct.pack_into("<I", headers, opt + 60, 0x200)
        struct.pack_into("<H", headers, opt + 68, 3)
        struct.pack_into("<I", headers, opt + 92, 16)
        struct.pack_into("<II", headers, opt + 96 + 14 * 8, 0x2000, 72)

        section_header = 0x80 + 24 + 0xE0
        headers[section_header : section_header + 8] = b".text\x00\x00\x00"
        struct.pack_into(
            "<IIIIIIHHI",
            headers,
            section_header + 8,
            raw_size,
            0x2000,
            padded_size,
            0x200,
            0,
            0,
            0,
            0,
            0x60000020,
        )
        return bytes(headers) + bytes(section)


def build_basic_controller(*, fat: bool = False) -> tuple[PeBuilder, dict[str, int]]:
    builder = PeBuilder()
    base_record = builder.add_type_def("RecordTypeBase", "Synthetic")
    record_proc = builder.add_type_def(
        "RecordProc", "Synthetic", ("type_def", base_record)
    )
    form_base_ref = builder.add_type_ref("FormBase", "Synthetic.Base")
    controller = builder.add_type_def(
        "Controller", "Synthetic", ("type_ref", form_base_ref)
    )
    desc_field = builder.add_field(controller, "descriptor")
    grid_field = builder.add_field(controller, "grid")
    tables_field = builder.add_field(controller, "tables")

    descriptor_ref = builder.add_type_ref("DataTableDescriptor", "Marel.Mp5.Base.UI")
    collection_ref = builder.add_type_ref("DescriptorCollection", "Marel.Mp5.Base.UI")
    grid_ref = builder.add_type_ref("GridControl", "Marel.Mp5.Base.UI")
    type_ref = builder.add_type_ref("Type", "System")

    set_table = builder.add_member_ref("type_ref", descriptor_ref, "set_TableName", SIG_SETTER_1)
    set_record = builder.add_member_ref("type_ref", descriptor_ref, "set_RecordType", SIG_SETTER_1)
    set_base = builder.add_member_ref("type_ref", descriptor_ref, "set_BaseTableName", SIG_SETTER_1)
    collection_add = builder.add_member_ref("type_ref", collection_ref, "Add", SIG_SETTER_1)
    set_grid_name = builder.add_member_ref("type_ref", grid_ref, "set_DataTableName", SIG_SETTER_1)
    get_type_handle = builder.add_member_ref("type_ref", type_ref, "GetTypeFromHandle", SIG_STATIC_1)

    get_table_name = builder.add_method(
        record_proc,
        "get_TableName",
        SIG_GETTER_0,
        builder.ldstr("proc_materials") + b"\x2A",
    )

    code = bytearray()
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr("proc_materials")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_table))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += b"\xD0" + struct.pack("<I", builder.token("type_def", record_proc))
    code += b"\x28" + struct.pack("<I", builder.token("memberref", get_type_handle))
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_record))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr("proc_base")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_base))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", tables_field))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", collection_add))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", grid_field))
    code += builder.ldstr("proc_materials")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_grid_name))
    code += b"\x2A"

    builder.add_method(controller, "InitializeComponent", SIG_CTOR, bytes(code), fat=fat)
    return builder, {
        "controller": controller,
        "record_proc": record_proc,
        "desc_field": desc_field,
        "grid_field": grid_field,
        "get_table_name": get_table_name,
    }


def test_extract_typed_descriptor_and_record_type_facts() -> None:
    builder, ids = build_basic_controller()
    data = builder.build()

    factsets, record_tables = extract_assembly_facts(
        data,
        assembly_name="Synthetic.Test",
        target_controllers=frozenset({"Controller"}),
    )

    assert record_tables["RecordProc"].lower() == "proc_materials"
    assert "Synthetic.Controller" in factsets
    factset = factsets["Synthetic.Controller"]
    assert factset.assembly_name == "Synthetic.Test"
    assert factset.base_type == "FormBase"
    assert all(isinstance(item, DescriptorFact) for item in factset.facts)

    by_kind = {}
    for item in factset.facts:
        by_kind.setdefault(item.fact_kind, []).append(item)

    table_facts = by_kind["table_name"]
    assert len(table_facts) == 1
    assert table_facts[0].field_identity == "descriptor"
    assert table_facts[0].target_identifier == "proc_materials"
    assert table_facts[0].declaring_type == "Synthetic.Controller"

    assert by_kind["record_type"][0].target_identifier == "RecordProc"
    assert by_kind["base_table_name"][0].target_identifier == "proc_base"
    assert by_kind["register_descriptor"][0].field_identity == "descriptor"
    assert by_kind["grid_root_name"][0].target_identifier == "proc_materials"
    assert by_kind["grid_root_name"][0].field_identity == "grid"


def test_fat_method_header_is_supported() -> None:
    builder, _ = build_basic_controller(fat=True)
    factsets, _ = extract_assembly_facts(
        builder.build(),
        assembly_name="Synthetic.Test",
        target_controllers=frozenset({"Controller"}),
    )
    kinds = {item.fact_kind for item in factsets["Synthetic.Controller"].facts}
    assert "table_name" in kinds
    assert "grid_root_name" in kinds


def test_fake_opcode_bytes_in_operands_do_not_create_phantom_calls() -> None:
    builder = PeBuilder()
    controller = builder.add_type_def("Controller", "Synthetic")
    desc_field = builder.add_field(controller, "descriptor")
    descriptor_ref = builder.add_type_ref("DataTableDescriptor", "Marel.Mp5.Base.UI")
    set_table = builder.add_member_ref("type_ref", descriptor_ref, "set_TableName", SIG_SETTER_1)

    code = bytearray()
    # ldc.i4 immediate bytes include 0x28 (call) and 0x6F (callvirt).
    code += b"\x20" + bytes([0x28, 0x00, 0x00, 0x6F])
    # Another immediate includes 0x72 (ldstr) and 0x73 (newobj).
    code += b"\x20" + bytes([0x72, 0x73, 0x0A, 0x6F])
    # switch jump table target bytes include 0x28; pad the target region.
    code += b"\x16"  # ldc.i4.0
    code += b"\x45" + struct.pack("<I", 1) + struct.pack("<i", 0x28)
    code += b"\x00" * 40
    # Real descriptor assignment after the tricky operands.
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr("proc_real")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_table))
    code += b"\x2A"

    builder.add_method(controller, "InitializeComponent", SIG_CTOR, bytes(code))
    factsets, _ = extract_assembly_facts(
        builder.build(),
        assembly_name="Synthetic.Test",
        target_controllers=frozenset({"Controller"}),
    )
    table_facts = [
        item for item in factsets["Synthetic.Controller"].facts if item.fact_kind == "table_name"
    ]
    assert len(table_facts) == 1
    assert table_facts[0].target_identifier == "proc_real"


def test_gridfilter_table_name_is_ignored() -> None:
    builder = PeBuilder()
    controller = builder.add_type_def("Controller", "Synthetic")
    filter_field = builder.add_field(controller, "gridFilter")
    desc_field = builder.add_field(controller, "descriptor")
    filter_ref = builder.add_type_ref("GridFilter", "Marel.Mp5.Base.UI")
    descriptor_ref = builder.add_type_ref("DataTableDescriptor", "Marel.Mp5.Base.UI")
    filter_set = builder.add_member_ref("type_ref", filter_ref, "set_TableName", SIG_SETTER_1)
    desc_set = builder.add_member_ref("type_ref", descriptor_ref, "set_TableName", SIG_SETTER_1)

    code = bytearray()
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", filter_field))
    code += builder.ldstr("proc_wrong")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", filter_set))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr("proc_orders")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", desc_set))
    code += b"\x2A"
    builder.add_method(controller, "InitializeComponent", SIG_CTOR, bytes(code))

    factsets, _ = extract_assembly_facts(
        builder.build(),
        assembly_name="Synthetic.Test",
        target_controllers=frozenset({"Controller"}),
    )
    table_facts = [
        item for item in factsets["Synthetic.Controller"].facts if item.fact_kind == "table_name"
    ]
    assert [(f.field_identity, f.target_identifier) for f in table_facts] == [
        ("descriptor", "proc_orders")
    ]


def test_relations_joins_lookup_null_grid_and_this_helper() -> None:
    builder = PeBuilder()
    controller = builder.add_type_def("Controller", "Synthetic")
    desc_field = builder.add_field(controller, "descriptor")
    grid_field = builder.add_field(controller, "grid")
    rel_field = builder.add_field(controller, "relation")
    relations_field = builder.add_field(controller, "relations")

    descriptor_ref = builder.add_type_ref("DataTableDescriptor", "Marel.Mp5.Base.UI")
    grid_ref = builder.add_type_ref("GridControl", "Marel.Mp5.Base.UI")
    relation_ref = builder.add_type_ref("DataRelation", "System.Data")
    relation_collection_ref = builder.add_type_ref("RelationCollection", "System.Data")

    set_table = builder.add_member_ref("type_ref", descriptor_ref, "set_TableName", SIG_SETTER_1)
    set_grid = builder.add_member_ref("type_ref", grid_ref, "set_DataTableName", SIG_SETTER_1)
    set_parent = builder.add_member_ref("type_ref", relation_ref, "set_ParentTable", SIG_SETTER_1)
    set_child = builder.add_member_ref("type_ref", relation_ref, "set_ChildTable", SIG_SETTER_1)
    relation_add = builder.add_member_ref("type_ref", relation_collection_ref, "Add", SIG_SETTER_1)
    info_ref = builder.add_type_ref(
        "InfoJoinDescriptor", "Marel.Mp5.Base.ClientSupport.Data"
    )
    one_ref = builder.add_type_ref(
        "OneToOneJoinDescriptor", "Marel.Mp5.Base.ClientSupport"
    )
    info_field = builder.add_field(controller, "infoJoinDescriptor1")
    one_field = builder.add_field(controller, "oneToOneJoinDescriptor1")
    info_ctor = builder.add_member_ref("type_ref", info_ref, ".ctor", SIG_CTOR)
    info_set_table = builder.add_member_ref(
        "type_ref", info_ref, "set_TableName", SIG_SETTER_1
    )
    one_ctor = builder.add_member_ref("type_ref", one_ref, ".ctor", SIG_CTOR)
    one_set_table = builder.add_member_ref(
        "type_ref", one_ref, "set_TableName", SIG_SETTER_1
    )
    set_lookup = builder.add_member_ref("type_ref", descriptor_ref, "set_LookupTableName", SIG_SETTER_1)
    set_lookup_alt = builder.add_member_ref("type_ref", descriptor_ref, "set_SimpleLookup", SIG_SETTER_1)

    helper_code = bytearray()
    helper_code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    helper_code += builder.ldstr("base_helper")
    helper_code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_lookup_alt))
    helper_code += b"\x2A"
    helper = builder.add_method(controller, "PrepareHelper", SIG_CTOR, bytes(helper_code))

    code = bytearray()
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr("proc_orders")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_table))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", grid_field))
    code += builder.ldstr("proc_orders")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_grid))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", rel_field))
    code += builder.ldstr("proc_orders")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_parent))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", rel_field))
    code += builder.ldstr("proc_orderl")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_child))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", relations_field))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", rel_field))
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", relation_add))
    # Real InfoJoinDescriptor / OneToOneJoinDescriptor construction and setters.
    code += b"\x02" + b"\x73" + struct.pack("<I", builder.token("memberref", info_ctor))
    code += b"\x7D" + struct.pack("<I", builder.token("field", info_field))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", info_field))
    code += builder.ldstr("base_partners")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", info_set_table))
    code += b"\x02" + b"\x73" + struct.pack("<I", builder.token("memberref", one_ctor))
    code += b"\x7D" + struct.pack("<I", builder.token("field", one_field))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", one_field))
    code += builder.ldstr("base_companies")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", one_set_table))
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
    code += builder.ldstr("base_products")
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_lookup))
    # Call helper on this.
    code += b"\x02" + b"\x28" + struct.pack("<I", builder.token("method", helper))
    # Null nested grid.
    code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", grid_field))
    code += b"\x14"  # ldnull
    code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_grid))
    code += b"\x2A"
    builder.add_method(controller, "InitializeComponent", SIG_CTOR, bytes(code))

    factsets, _ = extract_assembly_facts(
        builder.build(),
        assembly_name="Synthetic.Test",
        target_controllers=frozenset({"Controller"}),
    )
    facts = factsets["Synthetic.Controller"].facts
    kinds = {item.fact_kind for item in facts}
    assert {"table_name", "grid_root_name", "relation", "info_join", "one_to_one_join", "lookup_table", "null_nested_grid"} <= kinds

    relations = [item for item in facts if item.fact_kind == "relation"]
    assert any(
        item.related_field_identity == "proc_orders"
        and item.target_identifier == "proc_orderl"
        for item in relations
    )
    lookups = {
        item.target_identifier
        for item in facts
        if item.fact_kind == "lookup_table"
    }
    assert {"base_products", "base_helper"} <= lookups
    assert any(
        item.fact_kind == "lookup_table"
        and item.target_identifier == "base_helper"
        and item.provenance == "helper"
        for item in facts
    )
    info = [item for item in facts if item.fact_kind == "info_join"]
    one = [item for item in facts if item.fact_kind == "one_to_one_join"]
    assert info[0].target_identifier == "base_partners"
    assert one[0].target_identifier == "base_companies"
    assert any(item.fact_kind == "null_nested_grid" for item in facts)


def test_invalid_truncated_unmanaged_oversized_and_bounds_errors(monkeypatch) -> None:
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            b"not a PE file",
            assembly_name="Bad",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "invalid_pe"

    builder, _ = build_basic_controller()
    valid = bytearray(builder.build())

    unmanaged = bytearray(valid)
    unmanaged[0x168:0x170] = b"\x00" * 8
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            bytes(unmanaged),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "not_managed_assembly"

    bad_offset = bytearray(valid)
    bad_offset[0x208:0x20C] = struct.pack("<I", 0x7FFFFFFF)
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            bytes(bad_offset),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "invalid_offset"

    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            bytes(valid[:1000]),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "truncated_metadata"

    monkeypatch.setattr(kg_pe, "MAX_ASSEMBLY_BYTES", 16)
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            bytes(valid),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "too_large"
    monkeypatch.setattr(kg_pe, "MAX_ASSEMBLY_BYTES", MAX_ASSEMBLY_BYTES)

    # Huge switch table must fail boundedly rather than allocating/looping.
    builder2 = PeBuilder()
    controller2 = builder2.add_type_def("Controller", "Synthetic")
    bad_code = b"\x45" + struct.pack("<I", 0xFFFFFFFF) + b"\x2A"
    builder2.add_method(controller2, "InitializeComponent", SIG_CTOR, bad_code)
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            builder2.build(),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "bounds_exceeded"


@pytest.mark.parametrize("value", [0, 127, 128, 129, 16383, 16384])
def test_compressed_uint_encoder_roundtrips_ecma335_boundaries(value: int) -> None:
    encoded = _compressed_uint(value)
    decoded, position = kg_pe._read_compressed_uint(encoded, 0)
    assert decoded == value
    assert position == len(encoded)


def _build_pe_with_call_signature(signature: bytes) -> bytes:
    builder = PeBuilder()
    controller = builder.add_type_def("Controller", "Synthetic")
    callee_ref = builder.add_type_ref("Callee", "Synthetic")
    callee = builder.add_member_ref("type_ref", callee_ref, "Call", signature)
    code = b"\x02" + b"\x6F" + struct.pack("<I", builder.token("memberref", callee))
    code += b"\x2A"
    builder.add_method(controller, "InitializeComponent", SIG_CTOR, code)
    return builder.build()


def test_signature_parameter_count_is_bounded_before_allocation() -> None:
    signature = bytes([0x20]) + _compressed_uint(536_870_911) + b"\x01"
    assert len(signature) == 6
    with pytest.raises(PeMetadataError):
        kg_pe._signature_shape(signature)


def test_malformed_signature_with_huge_param_count_fails_cleanly() -> None:
    import time

    signature = bytes([0x20]) + _compressed_uint(536_870_911) + b"\x01"
    data = _build_pe_with_call_signature(signature)
    started = time.perf_counter()
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            data,
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Synthetic.Controller"}),
        )
    assert exc.value.code == "bounds_exceeded"
    assert time.perf_counter() - started < 0.05


def test_aggregate_instruction_budget_aborts_extraction(monkeypatch) -> None:
    builder, _ = build_basic_controller()
    monkeypatch.setattr(kg_pe, "MAX_TOTAL_INSTRUCTIONS_PER_ASSEMBLY", 2)
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            builder.build(),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "bounds_exceeded"


def test_full_range_rva_validation_rejects_metadata_crossing_section_end() -> None:
    builder, _ = build_basic_controller()
    data = bytearray(builder.build())
    raw_size = struct.unpack_from("<I", data, 0x80 + 24 + 0xE0 + 16)[0]
    metadata_size = struct.unpack_from("<I", data, 0x20C)[0]
    assert metadata_size > 1
    struct.pack_into("<I", data, 0x208, 0x2000 + raw_size - 1)
    with pytest.raises(PeMetadataError) as exc:
        extract_assembly_facts(
            bytes(data),
            assembly_name="Synthetic.Test",
            target_controllers=frozenset({"Controller"}),
        )
    assert exc.value.code == "invalid_offset"


def test_cil_switch_targets_are_relative_to_end_of_switch_table() -> None:
    builder = PeBuilder()
    controller = builder.add_type_def("Controller", "Synthetic")
    code = b"\x45" + struct.pack("<I", 2)
    code += struct.pack("<ii", 0, 0) + b"\x2A"
    builder.add_method(controller, "InitializeComponent", SIG_CTOR, code)
    reader = kg_pe._PeReader(builder.build())
    rva = reader.tables.read_row(6, 1)[0]
    decoded = kg_pe._decode_method(reader, rva)
    assert decoded.branch_targets == frozenset({13})
    switch = next(item for item in decoded.instructions if item.opcode == 0x45)
    assert switch.operand == (13, 13)


def test_cil_switch_out_of_bounds_target_is_rejected() -> None:
    builder = PeBuilder()
    controller = builder.add_type_def("Controller", "Synthetic")
    code = b"\x45" + struct.pack("<I", 1)
    code += struct.pack("<i", 0x7FFFFFFF) + b"\x2A"
    builder.add_method(controller, "InitializeComponent", SIG_CTOR, code)
    reader = kg_pe._PeReader(builder.build())
    rva = reader.tables.read_row(6, 1)[0]
    with pytest.raises(PeMetadataError):
        kg_pe._decode_method(reader, rva)


def test_controllers_in_different_namespaces_do_not_collapse() -> None:
    builder = PeBuilder()
    descriptor_ref = builder.add_type_ref("DataTableDescriptor", "Marel.Mp5.Base.UI")
    grid_ref = builder.add_type_ref("GridControl", "Marel.Mp5.Base.UI")
    set_table = builder.add_member_ref("type_ref", descriptor_ref, "set_TableName", SIG_SETTER_1)
    set_grid = builder.add_member_ref("type_ref", grid_ref, "set_DataTableName", SIG_SETTER_1)
    for namespace, table_name in (("Alpha", "proc_alpha"), ("Beta", "proc_beta")):
        controller = builder.add_type_def("OrderForm", namespace)
        desc_field = builder.add_field(controller, "descriptor")
        grid_field = builder.add_field(controller, "grid")
        code = bytearray()
        code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", desc_field))
        code += builder.ldstr(table_name)
        code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_table))
        code += b"\x02" + b"\x7B" + struct.pack("<I", builder.token("field", grid_field))
        code += builder.ldstr(table_name)
        code += b"\x6F" + struct.pack("<I", builder.token("memberref", set_grid))
        code += b"\x2A"
        builder.add_method(controller, "InitializeComponent", SIG_CTOR, bytes(code))
    factsets, _ = extract_assembly_facts(
        builder.build(),
        assembly_name="Synthetic.Test",
        target_controllers=None,
    )
    assert set(factsets) == {"Alpha.OrderForm", "Beta.OrderForm"}
    alpha_tables = {
        item.target_identifier
        for item in factsets["Alpha.OrderForm"].facts
        if item.fact_kind == "table_name"
    }
    beta_tables = {
        item.target_identifier
        for item in factsets["Beta.OrderForm"].facts
        if item.fact_kind == "table_name"
    }
    assert alpha_tables == {"proc_alpha"}
    assert beta_tables == {"proc_beta"}

