from functools import cache
import tempfile
import unittest
from pathlib import Path


@cache
def can_create_symlinks() -> bool:
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory)
        target_file = base / 'target.txt'
        target_file.write_text('ok', encoding='utf-8')
        target_dir = base / 'target-dir'
        target_dir.mkdir()
        link_file = base / 'link.txt'
        link_dir = base / 'link-dir'
        try:
            link_file.symlink_to(target_file)
            link_dir.symlink_to(target_dir, target_is_directory=True)
            return link_file.is_symlink() and link_dir.is_symlink()
        except (OSError, NotImplementedError):
            return False


skip_without_symlinks = unittest.skipUnless(
    can_create_symlinks(),
    'symbolic links are not available in this environment',
)
