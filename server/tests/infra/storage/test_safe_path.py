import os

import pytest

from flowgate.infra.storage import safe_path


@pytest.mark.parametrize("value", ["a.txt", "src/app/main.py", "src/**/*.ts", "a?b", "./a", "a\\b\\c", "a..b"])
def test_safe_relative_value_is_accepted(value):
    assert safe_path.is_safe_relative(value) is True


@pytest.mark.parametrize("value", ["", "/etc/passwd", "\\win", "C:/x", "c:x", "../x", "a/../b", "a\\..\\b",
                                   "../secrets/*", None, 5])
def test_unsafe_relative_value_is_rejected(value):
    assert safe_path.is_safe_relative(value) is False


def test_resolve_in_root_gives_path_inside_root(tmp_path):
    (tmp_path / "a").mkdir()
    assert safe_path.resolve_in_root(tmp_path, "a/b.txt") == (tmp_path / "a" / "b.txt").resolve()


def test_resolve_in_root_empty_value_is_the_root(tmp_path):
    assert safe_path.resolve_in_root(tmp_path, "") == tmp_path.resolve()


def test_resolve_in_root_refuses_traversal(tmp_path):
    assert safe_path.resolve_in_root(tmp_path, "../outside") is None


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_resolve_in_root_refuses_symlink_escape(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "link").symlink_to(outside, target_is_directory=True)
    assert safe_path.resolve_in_root(root, "link/file.txt") is None


def test_mutation_target_missing_leaf_is_allowed_when_asked(tmp_path):
    target = safe_path.resolve_mutation_target_no_alias(tmp_path, "new/dir/file.txt", allow_missing_leaf=True)
    assert target == tmp_path.resolve() / "new" / "dir" / "file.txt"


def test_mutation_target_missing_leaf_is_refused_otherwise(tmp_path):
    with pytest.raises(safe_path.MutationPathUnsafeError):
        safe_path.resolve_mutation_target_no_alias(tmp_path, "missing.txt", allow_missing_leaf=False)


def test_mutation_target_existing_file_is_accepted(tmp_path):
    (tmp_path / "f.txt").write_text("x")
    target = safe_path.resolve_mutation_target_no_alias(tmp_path, "f.txt", allow_missing_leaf=False)
    assert target.name == "f.txt"


@pytest.mark.parametrize("value", ["", "../x", "/abs", "a/../b", ".", "./"])
def test_mutation_target_unsafe_shape_is_refused(tmp_path, value):
    with pytest.raises(safe_path.MutationPathUnsafeError):
        safe_path.resolve_mutation_target_no_alias(tmp_path, value, allow_missing_leaf=True)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_mutation_target_through_alias_is_refused_even_inside_root(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "alias").symlink_to(tmp_path / "real", target_is_directory=True)
    with pytest.raises(safe_path.MutationPathAliasError):
        safe_path.resolve_mutation_target_no_alias(tmp_path, "alias/file.txt", allow_missing_leaf=True)


@pytest.mark.skipif(os.name == "nt", reason="symlinks need privileges on Windows")
def test_mutation_target_through_alias_out_of_root_is_refused(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "alias").symlink_to(outside, target_is_directory=True)
    with pytest.raises(safe_path.MutationPathAliasError):
        safe_path.resolve_mutation_target_no_alias(root, "alias/file.txt", allow_missing_leaf=True)


def test_alias_error_is_an_unsafe_path_error():
    assert issubclass(safe_path.MutationPathAliasError, safe_path.MutationPathUnsafeError)
