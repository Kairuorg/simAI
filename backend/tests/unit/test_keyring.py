import os
from pathlib import Path

import pytest

from simai.__main__ import main
from simai.vault.keyring import DecryptionError, Keyring, KeyringError, generate_key_line


def _write(path: Path, text: str, mode: int = 0o600) -> Path:
    path.write_text(text)
    os.chmod(path, mode)
    return path


def test_roundtrip_with_aad(tmp_path: Path) -> None:
    kr = Keyring.from_file(_write(tmp_path / "k", generate_key_line(1)))
    sealed = kr.seal(b"api-key-value", b"aad-1")
    assert b"api-key-value" not in sealed.ciphertext
    assert kr.open(sealed, b"aad-1") == b"api-key-value"


def test_wrong_aad_fails(tmp_path: Path) -> None:
    kr = Keyring.from_file(_write(tmp_path / "k", generate_key_line(1)))
    sealed = kr.seal(b"v", b"row-a")
    with pytest.raises(DecryptionError):
        kr.open(sealed, b"row-b")


def test_nonces_are_unique(tmp_path: Path) -> None:
    kr = Keyring.from_file(_write(tmp_path / "k", generate_key_line(1)))
    assert len({kr.seal(b"v", b"a").nonce for _ in range(1000)}) == 1000


def test_rotation_uses_newest_and_reads_old(tmp_path: Path) -> None:
    old = Keyring.from_file(_write(tmp_path / "k1", generate_key_line(1)))
    sealed_old = old.seal(b"v", b"a")
    line1 = (tmp_path / "k1").read_text()
    both = Keyring.from_file(_write(tmp_path / "k2", f"{line1}\n{generate_key_line(2)}\n"))
    assert both.current_version == 2
    assert both.open(sealed_old, b"a") == b"v"
    assert both.seal(b"v", b"a").key_version == 2


def test_unknown_version(tmp_path: Path) -> None:
    kr = Keyring.from_file(_write(tmp_path / "k", generate_key_line(1)))
    sealed = kr.seal(b"v", b"a")
    other = Keyring.from_file(_write(tmp_path / "k2", generate_key_line(2)))
    with pytest.raises(DecryptionError):
        other.open(sealed, b"a")


def test_world_readable_key_file_rejected(tmp_path: Path) -> None:
    with pytest.raises(KeyringError):
        Keyring.from_file(_write(tmp_path / "k", generate_key_line(1), mode=0o644))


@pytest.mark.parametrize("content", ["", "# only comment\n", "1:not-base64!!", "1:" + "QUFB"])
def test_malformed_files_rejected(tmp_path: Path, content: str) -> None:
    with pytest.raises(KeyringError):
        Keyring.from_file(_write(tmp_path / "k", content))


def test_cli_gen_master_key(capsys: pytest.CaptureFixture[str], tmp_path: Path) -> None:
    assert main(["gen-master-key"]) == 0
    line = capsys.readouterr().out.strip()
    Keyring.from_file(_write(tmp_path / "k", line))
