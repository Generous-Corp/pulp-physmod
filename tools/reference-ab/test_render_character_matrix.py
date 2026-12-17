"""Checks for the loaded Audio Unit identity gate."""

from pathlib import Path
import unittest

from render_character_matrix import verify_au_load


class AudioUnitLoadTest(unittest.TestCase):
    pulp = Path('/opt/pulp/bin/pulp')
    binary = Path('/Library/Audio/Plug-Ins/Components/Example.component/Contents/MacOS/Example')
    duplicate = Path('/Users/qa/Library/Audio/Plug-Ins/Components/Example.component/Contents/MacOS/Example')

    @staticmethod
    def log(*images):
        return '\n'.join(
            f'dyld[{pid}]: <12345678-1234-1234-1234-123456789000> {path}'
            for pid, path in images
        )

    def test_worker_must_load_exact_component(self):
        log = self.log((10, self.pulp), (12, self.pulp), (12, self.binary))
        self.assertEqual(verify_au_load(log, self.pulp, self.binary), 12)

    def test_rejects_wrong_path_unrelated_process_and_ambiguous_load(self):
        for images in (
            ((12, self.pulp), (12, self.duplicate)),
            ((12, self.pulp), (15, self.binary)),
            ((12, self.pulp), (12, self.binary), (12, self.duplicate)),
            ((12, self.pulp), (12, self.binary), (15, self.pulp), (15, self.binary)),
        ):
            with self.subTest(images=images), self.assertRaises(ValueError):
                verify_au_load(self.log(*images), self.pulp, self.binary)


if __name__ == '__main__':
    unittest.main()
