"""A dangling Authenticode table makes Store signing fail with 0x800700C1."""

import shutil
import struct
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).parents[1] / "desktop" / "scripts" / "pe-signatures.ps1"
PWSH = shutil.which("pwsh")
CERT_ENTRY = 0x80 + 24 + 112 + 32


def fake_pe(cert_offset: int, cert_size: int) -> bytes:
    data = bytearray(1024)
    data[:2] = b"MZ"
    struct.pack_into("<I", data, 0x3C, 0x80)
    data[0x80:0x84] = b"PE\0\0"
    struct.pack_into("<H", data, 0x80 + 24, 0x20B)
    struct.pack_into("<I", data, 0x80 + 24 + 108, 16)
    struct.pack_into("<II", data, CERT_ENTRY, cert_offset, cert_size)
    return bytes(data)


def run(folder: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [PWSH, "-NoProfile", "-File", str(SCRIPT), "-Path", str(folder), *args],
        capture_output=True,
        text=True,
    )


@pytest.mark.skipif(PWSH is None, reason="PowerShell 7 is required")
def test_dangling_signature_is_rejected_then_repaired(tmp_path):
    broken, intact = tmp_path / "broken.dll", tmp_path / "intact.dll"
    broken.write_bytes(fake_pe(1024, 200))
    intact.write_bytes(fake_pe(512, 512))

    assert run(tmp_path).returncode != 0
    assert run(tmp_path, "-Repair").returncode == 0
    assert broken.read_bytes() == fake_pe(0, 0)
    assert intact.read_bytes() == fake_pe(512, 512)
    assert run(tmp_path).returncode == 0
