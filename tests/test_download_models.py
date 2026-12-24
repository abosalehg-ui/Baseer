"""اختبارات سكربت تنزيل النماذج — بلا شبكة."""

from __future__ import annotations

import hashlib
import io
from pathlib import Path

import pytest

from scripts import download_models as module

_PAYLOAD = b"weights"
_DIGEST = hashlib.sha256(_PAYLOAD).hexdigest()


class _Response(io.BytesIO):
    headers = {"content-length": str(len(_PAYLOAD))}  # noqa: RUF012


@pytest.fixture()
def run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    """يشغّل السكربت على نموذج وهمي بالبصمة المعطاة ويُرجع رمز الخروج."""
    monkeypatch.setattr(module, "urlopen", lambda _url: _Response(_PAYLOAD))

    def _run(expected: str | None, *flags: str) -> int:
        monkeypatch.setattr(module, "MODELS", {"m.pt": ("https://example.test/m.pt", expected)})
        monkeypatch.setattr("sys.argv", ["download_models", "--dest", str(tmp_path), *flags])
        return module.main()

    return _run


def test_every_model_is_pinned() -> None:
    for name, (url, digest) in module.MODELS.items():
        assert url.startswith("https://") and url.endswith(name)
        assert digest is not None and len(digest) == 64


def test_verified_download_writes_sidecar(run, tmp_path: Path) -> None:
    assert run(_DIGEST) == 0
    assert (tmp_path / "m.pt").read_bytes() == _PAYLOAD
    assert _DIGEST in (tmp_path / "m.pt.sha256").read_text(encoding="utf-8")


def test_mismatched_download_is_discarded(run, tmp_path: Path) -> None:
    assert run("0" * 64) == 2
    assert list(tmp_path.iterdir()) == []


def test_print_hashes_never_leaves_a_loadable_model(run, tmp_path: Path, capsys) -> None:
    assert run(None, "--print-hashes") == 0
    assert [p.name for p in tmp_path.iterdir()] == ["m.pt.unverified"]
    assert _DIGEST in capsys.readouterr().out
