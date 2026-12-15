import shutil
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from ignore_rules import ignored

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
        vault_readme = read('vault/README.md')
        for needle in ('`brain.toml`', '`Projects.base`', '`wisdom/`'):
            self.assertIn(needle, vault_readme)
        vault_map = read('core/templates/vault/Vault Map.md')
        self.assertIn('`projects/<id>/savepoints/`', vault_map)
        self.assertNotIn('| `savepoints/` |', vault_map)
        self.assertIn('`projects/<id>/savepoints/`', read('core/ownership.md'))

    def test_obsidian_state_inside_the_vault_is_ignored_by_git(self):
        if shutil.which('git') is None:
            self.skipTest('needs Git')
        for name in ('vault/.obsidian/app.json', 'vault/Pending review.md', 'vault/projects/demo/demo.md'):
            self.assertTrue(ignored(name), f'{name} must be ignored')
        self.assertFalse(ignored('vault/README.md'), 'vault/README.md must stay tracked')


if __name__ == '__main__':
    unittest.main()
