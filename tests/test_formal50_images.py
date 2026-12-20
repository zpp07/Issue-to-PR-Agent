from types import SimpleNamespace

import pytest

from benchmark import formal50_images as images


IDENTITY = "sha256:" + "a" * 64
TAG = "issue-to-pr-formal:swe-rebench-example"


def test_archive_rejects_wrong_tags_and_modified_bytes(tmp_path, monkeypatch):
    monkeypatch.setattr(images, "inspect", lambda reference: {"Id": IDENTITY})

    def fake_save(argv, *, stdout, **kwargs):
        assert argv == ["docker", "image", "save", TAG]
        stdout.write(b"saved image fixture")

    monkeypatch.setattr(images, "subprocess", SimpleNamespace(run=fake_save))
    with pytest.raises(ValueError, match="Only campaign"):
        images.archive_image(tmp_path, IDENTITY, "unrelated:latest")
    record = images.archive_image(tmp_path, IDENTITY, TAG)
    archive, verified = images.evidence(tmp_path, IDENTITY)
    assert verified == record
    assert images.archive_image(tmp_path, IDENTITY, TAG) == record
    archive.write_bytes(b"other image fixture")
    with pytest.raises(ValueError, match="evidence mismatch"):
        images.evidence(tmp_path, IDENTITY)


def test_restore_never_overwrites_foreign_tag_and_requires_same_id(tmp_path, monkeypatch):
    loaded = {TAG: {"Id": IDENTITY}}
    monkeypatch.setattr(images, "inspect", loaded.get)
    history = []

    def fake_docker(argv, *, stdout=None, **kwargs):
        history.append(argv[:3])
        if argv[2] == "save":
            stdout.write(b"test image archive")
        else:
            loaded[TAG] = {"Id": IDENTITY}

    monkeypatch.setattr(images, "subprocess", SimpleNamespace(run=fake_docker))
    images.archive_image(tmp_path, IDENTITY, TAG)
    loaded[TAG] = {"Id": "sha256:" + "b" * 64}
    with pytest.raises(ValueError, match="different local image"):
        images.restore_image(tmp_path, IDENTITY)
    assert history == [["docker", "image", "save"]]
    del loaded[TAG]
    assert images.restore_image(tmp_path, IDENTITY) is True
    assert history[-1] == ["docker", "image", "load"]
    loaded[IDENTITY] = loaded[TAG]
    assert images.restore_image(tmp_path, IDENTITY) is False
