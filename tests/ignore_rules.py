import shutil
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def ignored(path):
    with tempfile.TemporaryDirectory() as directory:
        subprocess.run(['git', 'init', '-q', directory], check=True)
        shutil.copyfile(ROOT / '.gitignore', Path(directory) / '.gitignore')
        result = subprocess.run(['git', '-C', directory, 'check-ignore', '-q', path])
        if result.returncode not in (0, 1):
            raise RuntimeError(f'git check-ignore failed for {path}')
        return result.returncode == 0
