"""Trusted-root GAC inventory tests using temporary fake GAC layouts."""

from __future__ import annotations

import hashlib
from pathlib import Path

import pytest

from innova_reader.kg_gac import GacInventoryError, discover_gac_assemblies


def make_assembly(
    root: Path,
    name: str,
    version: str,
    token: str,
    data: bytes,
    *,
    version_prefix: str = "v4.0_",
) -> Path:
    version_dir = root / name / f"{version_prefix}{version}__{token}"
    version_dir.mkdir(parents=True, exist_ok=True)
    dll = version_dir / f"{name}.dll"
    dll.write_bytes(data)
    return dll


def test_discover_from_gac_msil_and_gac_32_with_architecture_and_hash(
    tmp_path: Path,
) -> None:
    msil = tmp_path / "GAC_MSIL"
    gac32 = tmp_path / "GAC_32"
    msil.mkdir()
    gac32.mkdir()

    msil_bytes = b"MZ synthetic managed assembly"
    native_bytes = b"MZ synthetic x86 assembly with different bytes"
    make_assembly(msil, "Test.Lib", "1.2.3.4", "abcdef0123456789", msil_bytes)
    make_assembly(
        gac32,
        "Test.Cef",
        "2.0.0.0",
        "0011223344556677",
        native_bytes,
        version_prefix="",
    )

    discovered = discover_gac_assemblies(
        assembly_names=("Test.Lib", "Test.Cef"),
        gac_roots=(msil, gac32),
    )

    lib_identity, lib_data = discovered["Test.Lib"]
    assert lib_identity.name == "Test.Lib"
    assert lib_identity.version == "1.2.3.4"
    assert lib_identity.public_key_token == "abcdef0123456789"
    assert lib_identity.architecture == "msil"
    assert lib_identity.sha256 == hashlib.sha256(msil_bytes).hexdigest()
    assert lib_data == msil_bytes

    cef_identity, cef_data = discovered["Test.Cef"]
    assert cef_identity.name == "Test.Cef"
    assert cef_identity.version == "2.0.0.0"
    assert cef_identity.public_key_token == "0011223344556677"
    assert cef_identity.architecture == "x86"
    assert cef_identity.sha256 == hashlib.sha256(native_bytes).hexdigest()
    assert cef_data == native_bytes


def test_explicit_version_selection_and_ambiguous_unversioned(tmp_path: Path) -> None:
    msil = tmp_path / "GAC_MSIL"
    msil.mkdir()
    make_assembly(msil, "Test.Lib", "1.0.0.0", "aaaa", b"one")
    make_assembly(msil, "Test.Lib", "2.0.0.0", "aaaa", b"two")

    selected = discover_gac_assemblies(
        assembly_names=("Test.Lib",),
        version="1.0.0.0",
        gac_roots=(msil,),
    )
    assert selected["Test.Lib"][0].version == "1.0.0.0"
    assert selected["Test.Lib"][1] == b"one"

    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(msil,),
        )
    assert exc.value.code == "ambiguous_version"


def test_single_assembly_without_version_is_deterministic_and_missing_errors(
    tmp_path: Path,
) -> None:
    msil = tmp_path / "GAC_MSIL"
    msil.mkdir()
    make_assembly(msil, "Test.Lib", "1.0.0.0", "aaaa", b"payload")

    first = discover_gac_assemblies(
        assembly_names=("Test.Lib",), gac_roots=(msil,)
    )
    second = discover_gac_assemblies(
        assembly_names=("Test.Lib",), gac_roots=(msil,)
    )
    assert first == second

    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            version="9.9.9.9",
            gac_roots=(msil,),
        )
    assert exc.value.code == "version_not_found"

    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Missing.Assembly",),
            gac_roots=(msil,),
        )
    assert exc.value.code == "version_not_found"


def test_no_trusted_gac_root_returns_source_unavailable(tmp_path: Path) -> None:
    missing = tmp_path / "missing-gac"
    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(missing,),
        )
    assert exc.value.code == "source_unavailable"


def test_relative_and_unc_roots_are_rejected_without_filesystem_probing(
    tmp_path: Path,
) -> None:
    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(Path("relative/GAC_MSIL"),),
        )
    assert exc.value.code == "invalid_root"

    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(Path(r"\\server\share\GAC_MSIL"),),
        )
    assert exc.value.code == "invalid_root"


@pytest.mark.skipif(not hasattr(Path, "is_junction"), reason="requires junction support")
def test_junction_root_and_assembly_directory_are_rejected(tmp_path: Path) -> None:
    import _winapi

    outside = tmp_path / "outside"
    outside.mkdir()
    make_assembly(outside, "Test.Lib", "1.0.0.0", "aaaa", b"outside")

    linked_root = tmp_path / "GAC_MSIL"
    _winapi.CreateJunction(str(outside), str(linked_root))
    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(linked_root,),
        )
    assert exc.value.code == "unsafe_path"

    real_root = tmp_path / "RealGAC_MSIL"
    real_root.mkdir()
    outside_assembly = tmp_path / "outside-assembly"
    make_assembly(outside_assembly, "Test.Lib", "1.0.0.0", "aaaa", b"escaped")
    assembly_link = real_root / "Test.Lib"
    _winapi.CreateJunction(str(outside_assembly / "Test.Lib"), str(assembly_link))

    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(real_root,),
        )
    assert exc.value.code == "unsafe_path"


@pytest.mark.skipif(not hasattr(Path, "is_junction"), reason="requires junction support")
def test_gac_root_inside_junctioned_parent_is_rejected(tmp_path: Path) -> None:
    import _winapi

    real_parent = tmp_path / "real_parent"
    real_root = real_parent / "GAC_MSIL"
    real_root.mkdir(parents=True)
    make_assembly(real_root, "Test.Lib", "1.0.0.0", "aaaa", b"payload")
    linked_parent = tmp_path / "linked_parent"
    _winapi.CreateJunction(str(real_parent), str(linked_parent))
    linked_root = linked_parent / "GAC_MSIL"
    with pytest.raises(GacInventoryError) as exc:
        discover_gac_assemblies(
            assembly_names=("Test.Lib",),
            gac_roots=(linked_root,),
        )
    assert exc.value.code == "unsafe_path"

