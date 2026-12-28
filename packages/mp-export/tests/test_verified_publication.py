"""One successfully published verification replaces only its own previous output."""

from datetime import UTC, datetime
from pathlib import Path

import pytest
from mp_export import csv_to_calls, export_verified_csv
from mp_export.csv_publication import csv_publication, is_csv_artifact
from mp_models import AuditContext, DeedCall, LegalDescription, RunMetadata, Tract
from mp_verify import verify_closure


def _square(side):
    return [
        DeedCall(
            course=i, direction_text="line", bearing_azimuth_deg_from_north=az, distance_ft=side
        )
        for i, az in enumerate((0, 90, 180, 270), 1)
    ]


def _publish(output, sides, *, audit=False, fail_last=False):
    tracts = [
        Tract(label=f"Tract {i}", tract_type="main", role_basis="heading", calls=_square(side))
        for i, side in enumerate(sides, 1)
    ]
    if fail_last:
        tracts[-1].calls.pop()
    calls = [call for t in tracts for call in t.calls]
    context = (
        AuditContext(
            run_metadata=RunMetadata(
                parser_version="fixture",
                llm_provider="none",
                llm_model="none",
                prompt_hash="",
                timestamp_utc=datetime.now(UTC),
                source_pdf="parcel.pdf",
                cache_enabled=False,
            )
        )
        if audit
        else None
    )
    results = verify_closure(calls, tracts=tracts, audit_context=context)
    return export_verified_csv(
        calls,
        results[0],
        str(output),
        tract_results=list(zip(tracts, results, strict=True)),
        audit_context=context,
    )


def _snapshot(directory):
    return {p.name: p.read_bytes() for p in directory.iterdir()}


@pytest.mark.parametrize(
    ("output_name", "candidate", "expected"),
    [
        ("deed_VERIFIED.csv", "deed_VERIFIED.audit.json", True),
        ("deed_VERIFIED.csv", "DEED_verified.AUDIT.JSON", True),
        ("deed_VERIFIED.csv", "deed.audit.json", False),
        ("deed_verified.csv", "deed.audit.json", True),
        ("caf\u00e9.csv", "cafe\u0301.audit.json", True),
    ],
)
def test_batch_summary_reserves_actual_raw_audit_names_and_aliases(
    output_name, candidate, expected
):
    assert is_csv_artifact(Path(output_name), candidate) is expected


@pytest.mark.parametrize("base", ["parcel.csv", "parcel_verified.csv", "parcel [east].v1.csv"])
def test_republish_retires_only_failed_or_removed_tracts_and_old_audit(tmp_path, base):
    output = tmp_path / base
    first, second, third = _publish(output, [100, 50, 40], audit=True)
    stem = first.stem.removesuffix("_tract1")
    neighbor = tmp_path / f"{stem}_tract99.csv"
    neighbor.write_text("other data")
    for extension in ("audit.json", "audit.html"):
        assert (tmp_path / f"{stem}.{extension}").exists()
    assert _publish(output, [80, 50], fail_last=True) == [first]
    assert csv_to_calls(str(first))[0].distance_ft == 80
    assert not second.exists() and not third.exists()
    assert not (tmp_path / f"{stem}.audit.json").exists()
    assert not (tmp_path / f"{stem}.audit.html").exists()
    assert "Tract 2" in (tmp_path / f"{stem}.verification.txt").read_text()
    assert neighbor.read_text() == "other data"


def test_switching_single_and_multiple_tracts_retires_previous_files(tmp_path):
    output = tmp_path / "parcel.csv"
    original = _publish(output, [100, 50], audit=True)
    calls = _square(70)
    (single,) = export_verified_csv(
        calls,
        verify_closure(calls),
        str(output),
        LegalDescription(calls=calls, source_doc="square.pdf"),
    )
    assert not any(p.exists() for p in original)
    metadata = single.with_suffix(".metadata.txt")
    assert metadata.is_file()
    paths = _publish(output, [90, 75])
    assert not single.exists() and not metadata.exists()
    assert all(p.exists() for p in paths)


def test_render_failure_keeps_the_entire_previous_export(tmp_path, monkeypatch):
    output = tmp_path / "parcel.csv"
    _publish(output, [100, 50], audit=True)
    before = _snapshot(tmp_path)

    def fail(*args):
        raise OSError("cannot render HTML")

    monkeypatch.setattr("mp_export.audit_html.write_report", fail)
    with pytest.raises(OSError, match="cannot render"):
        _publish(output, [80, 40], audit=True, fail_last=True)
    assert _snapshot(tmp_path) == before


def test_modified_tract_is_preserved_and_publication_stops_before_changes(tmp_path):
    output = tmp_path / "parcel.csv"
    _, second = _publish(output, [100, 50])
    second.write_text("manually revised")
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="modified"):
        _publish(output, [80])
    assert _snapshot(tmp_path) == before


def test_publication_rolls_back_if_final_replacement_fails(tmp_path, monkeypatch):
    output = tmp_path / "parcel.csv"
    _publish(output, [100, 50], audit=True)
    before = _snapshot(tmp_path)
    replace = Path.replace
    failed = False

    def fail_summary_once(self, target):
        nonlocal failed
        if not failed and target == tmp_path / "parcel_verified.verification.txt":
            failed = True
            raise OSError("cannot publish summary")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", fail_summary_once)
    with pytest.raises(OSError, match="cannot publish"):
        _publish(output, [80, 60, 40])
    assert _snapshot(tmp_path) == before


def test_interrupt_after_rename_does_not_leave_a_new_verified_tract(tmp_path, monkeypatch):
    output = tmp_path / "parcel.csv"
    _publish(output, [100, 50])
    before = _snapshot(tmp_path)
    replace = Path.replace

    def interrupt_after_rename(self, target):
        published = replace(self, target)
        if target == tmp_path / "parcel_verified_tract3.csv":
            raise KeyboardInterrupt
        return published

    monkeypatch.setattr(Path, "replace", interrupt_after_rename)
    with pytest.raises(KeyboardInterrupt):
        _publish(output, [80, 60, 40])
    assert _snapshot(tmp_path) == before


def test_new_tract_cannot_overwrite_an_unowned_csv(tmp_path):
    output = tmp_path / "parcel.csv"
    _publish(output, [100])
    (tmp_path / "parcel_verified_tract2.csv").write_text("independent work")
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="ownership"):
        _publish(output, [80, 50])
    assert _snapshot(tmp_path) == before


def test_simultaneous_publications_cannot_mix_two_runs(tmp_path, monkeypatch):
    output = tmp_path / "parcel.csv"
    replace = Path.replace
    nested = False

    def overlap(self, target):
        nonlocal nested
        if not nested and target == tmp_path / "parcel_verified.verification.txt":
            nested = True
            with pytest.raises(ValueError, match="in progress"):
                _publish(output, [40, 25])
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", overlap)
    paths = _publish(output, [80, 50])
    assert nested
    assert [csv_to_calls(str(p))[0].distance_ft for p in paths] == [80, 50]
    assert _publish(output, [90, 60]) == paths


@pytest.mark.parametrize(
    "derived",
    [
        "parcel_verified_tract1.csv",
        "PARCEL_verified_tract2_verified.csv",
        "parcel_veri\ufb01ed_tract1.csv",
    ],
)
def test_raw_writer_cannot_claim_a_tract_during_verified_publication(tmp_path, derived):
    with csv_publication(tmp_path / "parcel.csv", verified=True) as target:
        target.write_text("verified data")
        target.with_suffix(".verification.txt").write_text("current run")
        with pytest.raises(ValueError, match="in progress"):
            with csv_publication(tmp_path / derived, verified=False):
                pytest.fail("Both writers acquired the same output family")


def test_persistent_failure_preserves_original_files_for_recovery(tmp_path, monkeypatch):
    output = tmp_path / "parcel.csv"
    _publish(output, [100, 50], audit=True)
    before = _snapshot(tmp_path)
    replace = Path.replace
    summary = tmp_path / "parcel_verified.verification.txt"

    def refuse_summary(self, target):
        if target == summary:
            raise OSError("cannot publish summary")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", refuse_summary)
    with pytest.raises(OSError) as error:
        _publish(output, [80, 60, 40])
    for name, original in before.items():
        matches = [p for p in tmp_path.rglob(name) if p.read_bytes() == original]
        assert len(matches) == 1
        if matches[0].parent != tmp_path:
            assert str(matches[0].parent) in str(error.value)


@pytest.mark.parametrize("phase", ["unpublish", "restore"])
def test_interrupt_during_rollback_preserves_originals_and_stops_writers(
    tmp_path, monkeypatch, phase
):
    output = tmp_path / "parcel.csv"
    _publish(output, [100, 50], audit=True)
    before = _snapshot(tmp_path)
    replace = Path.replace

    def interrupt_recovery(self, target):
        if self.parent.name == "previous":
            if phase == "restore":
                raise KeyboardInterrupt
        elif self.parent == tmp_path and target.parent.name.startswith(".metes-csv-"):
            if phase == "unpublish":
                raise KeyboardInterrupt
        elif target == tmp_path / "parcel_verified.verification.txt":
            raise OSError("cannot publish summary")
        return replace(self, target)

    monkeypatch.setattr(Path, "replace", interrupt_recovery)
    with pytest.raises(KeyboardInterrupt) as exc:
        _publish(output, [80, 60, 40])

    backups = list(tmp_path.glob(".metes-csv-*/previous"))
    assert len(backups) == 1
    assert _snapshot(backups[0]) == before
    assert any(str(backups[0]) in note for note in exc.value.__notes__)
    with pytest.raises(ValueError, match="interrupted"):
        _publish(output, [90])


def test_replacing_legacy_multi_tract_data_never_guesses_ownership(tmp_path):
    output = tmp_path / "parcel.csv"
    summary = tmp_path / "parcel_verified.verification.txt"
    summary.write_text("Legacy verification")
    other = tmp_path / "parcel_verified_tract2.csv"
    other.write_text("preserved")
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="ownership"):
        _publish(output, [80])
    assert _snapshot(tmp_path) == before
    with pytest.raises(ValueError, match="ownership"):
        _publish(output, [80, 70])
    assert _snapshot(tmp_path) == before


def test_manual_summary_edits_are_preserved(tmp_path):
    output = tmp_path / "parcel.csv"
    _publish(output, [100, 50])
    summary = tmp_path / "parcel_verified.verification.txt"
    summary.write_text("reviewer's comment\n" + summary.read_text())
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="modified"):
        _publish(output, [80])
    assert _snapshot(tmp_path) == before


def test_dangling_symlink_cannot_be_claimed_on_next_run(tmp_path):
    output = tmp_path / "parcel.csv"
    _publish(output, [100])
    symlink = tmp_path / "parcel_verified_tract2.csv"
    symlink.symlink_to(tmp_path / "absent")
    with pytest.raises(ValueError, match="non-regular"):
        _publish(output, [80, 50])
    assert symlink.is_symlink()
    assert not (tmp_path / "absent").exists()


@pytest.mark.parametrize(
    "bad_inventory",
    [
        pytest.param("[" * 50000 + "]" * 50000, id="decoder-depth"),
        '["a"]',
        '{"../neighbor.csv": "abc"}',
    ],
)
def test_bad_inventory_is_rejected_before_any_replacement(tmp_path, bad_inventory):
    output = tmp_path / "parcel.csv"
    _publish(output, [100])
    summary = tmp_path / "parcel_verified.verification.txt"
    summary.write_text("Existing\n\nPublished files (SHA-256)\n" + bad_inventory)
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError):
        _publish(output, [80])
    assert _snapshot(tmp_path) == before


def test_duplicate_inventory_filename_stops_replacement(tmp_path):
    output = tmp_path / "parcel.csv"
    _publish(output, [100])
    summary = tmp_path / "parcel_verified.verification.txt"
    text = summary.read_text()
    summary.write_text(text.replace("{", '{"parcel_verified_tract1.csv": "conflict",', 1))
    before = _snapshot(tmp_path)
    with pytest.raises(ValueError, match="Duplicate"):
        _publish(output, [80])
    assert _snapshot(tmp_path) == before
