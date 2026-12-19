from meta_facebook_mcp_publisher.youtube_batch_runner import tick


def test_worker_is_off_without_network_or_client_setup():
    def forbidden():
        raise AssertionError("must not initialize uploader")
    assert tick({}, client_factory=forbidden)["paused"] == "disabled"


def ready(tmp_path):
    sha = "a" * 40
    return dict(YOUTUBE_BATCH_WORKER_ENABLED="true",
                YOUTUBE_MCP_PUBLIC_UPLOAD_ENABLED="true", YOUTUBE_PUBLIC_POSTING_AUDITED="true",
                CINEFORGE_RELEASE_SHA=sha, YOUTUBE_APPROVED_RELEASE_SHA=sha,
                YOUTUBE_BATCH_INBOX=str(tmp_path))


def test_release_mismatch_keeps_uploader_off(tmp_path):
    env = ready(tmp_path)
    env["YOUTUBE_APPROVED_RELEASE_SHA"] = "b" * 40
    assert tick(env, client_factory=lambda: 1/0)["paused"] == "release_mismatch"


def test_first_uncertain_result_stops_the_tick(tmp_path):
    env = ready(tmp_path)
    (tmp_path / ("a"*32 + ".json")).write_text("{}")
    (tmp_path / ("b"*32 + ".json")).write_text("{}")
    calls = []
    def process(**k):
        calls.append(k["job_name"])
        return "unknown"
    result = tick(env, client_factory=object, process=process)
    assert result["paused"] == "unknown" and calls == ["a"*32 + ".json"]


def test_scanner_ignores_unrelated_and_symlinked_jobs(tmp_path):
    env = ready(tmp_path)
    real = tmp_path / "unrelated"
    real.write_text("{}")
    (tmp_path / ("b"*32 + ".json")).symlink_to(real)
    assert tick(env, client_factory=lambda: 1/0)["results"] == {}


def test_bounded_queue_fails_closed(tmp_path):
    for n in range(65):
        (tmp_path / f"{n:032x}.json").touch()
    assert tick(ready(tmp_path), client_factory=lambda: 1/0)["paused"] == "inbox_over_capacity"
