import shutil
import subprocess
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def read(path):
    return (ROOT / path).read_bytes().decode('utf-8').replace('\r\n', '\n')


class ObsidianGuidanceTests(unittest.TestCase):
    def test_every_place_that_mentions_obsidian_for_reading_says_which_folder(self):
        for path in ('README.md', 'vault/README.md', 'core/pending-review.md'):
            text = read(path)
            self.assertIn('Obsidian', text, path)
            self.assertIn('`vault/`', text, path)
        readme = read('README.md')
        self.assertIn('open the `vault/` folder as the Obsidian vault, not the Brain checkout', readme)
        self.assertIn('Obsidian is not required', readme)

    def test_obsidian_state_inside_the_vault_is_ignored_by_git(self):
        if shutil.which('git') is None or not (ROOT / '.git').exists():
            self.skipTest('needs a Git checkout')
        for name in ('vault/.obsidian/app.json', 'vault/Pending review.md', 'vault/projects/demo/demo.md'):
            result = subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '-q', name], capture_output=True)
            self.assertEqual(result.returncode, 0, f'{name} must be ignored')
        tracked = subprocess.run(['git', '-C', str(ROOT), 'check-ignore', '-q', 'vault/README.md'], capture_output=True)
        self.assertEqual(tracked.returncode, 1, 'vault/README.md must stay tracked')


if __name__ == '__main__':
    unittest.main()
