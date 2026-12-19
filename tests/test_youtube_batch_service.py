import json

import pytest

from meta_facebook_mcp_publisher import youtube_batch_service as service


@pytest.mark.parametrize("env", [{}, {"CINEFORGE_APPROVAL_ENABLED": "true", "YOUTUBE_TOKEN": "unused"}])
def test_no_publisher_credentials_or_implicit_enable(env):
    with pytest.raises(ValueError, match="disabled or mixed"):
        service.from_environment(env)


@pytest.mark.parametrize("origin", ["http://external.example", "https://example.com/other",
                                   "https://person@example.com", "http://127.0.0.1:1234?path=x"])
def test_vault_rejects_unsafe_origin(origin):
    with pytest.raises(ValueError):
        service._writer(origin, "/not-used", "transit", "batch")


def test_signer_checks_path_before_loading_token():
    signer = service._writer("http://127.0.0.1:8200", "/missing", "transit", "batch")
    with pytest.raises(ValueError, match="outside signer scope"):
        signer("transit/sign/other", {})


def test_local_manifest_reads_exact_pending_id_and_rejects_symlink(tmp_path):
    lot = "a" * 32
    target = tmp_path / (lot + ".json")
    target.write_text(json.dumps({"manifest": {}, "entries": {}}))
    assert service._pending(tmp_path)(lot) == ({}, {})
    (tmp_path / ("b" * 32 + ".json")).symlink_to(target)
    with pytest.raises(ValueError):
        service._pending(tmp_path)("b" * 32)
