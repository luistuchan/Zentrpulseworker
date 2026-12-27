import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / 'scripts/ensure-media-tools.sh'


class MediaSetupTests(unittest.TestCase):
    def run_setup(self, *, ready=False, install_works=True, missing_after=False):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            commands = root / 'commands'
            commands.mkdir()
            mark = root / 'ready'
            log = root / 'apt.log'
            if ready:
                mark.touch()
            for name in ('grep', 'sed', 'touch'):
                (commands / name).symlink_to(shutil.which(name))
            def executable(name, contents):
                file = commands / name
                file.write_text('#!/bin/bash\n' + contents)
                file.chmod(0o755)
            executable('ffmpeg', '[[ -f "$MARK" ]] || exit 1\nprintf "Render text subtitles\\n"\n')
            executable('ffprobe', '[[ -f "$MARK" ]] || exit 1\nprintf "ffprobe mock\\n"\n')
            executable('fc-list', '[[ -f "$MARK" ]] || exit 1\nprintf "DejaVu Sans\\n"\n')
            executable('sudo', '''printf '%s\\n' "$*" >> "$LOG"
if [[ "$*" == *" install "* ]]; then
    [[ "$INSTALL_WORKS" = 1 ]] || exit 4
    [[ "$MISSING_AFTER" = 1 ]] || touch "$MARK"
fi
''')
            env = {**os.environ, 'PATH': str(commands), 'MARK': str(mark),
                   'LOG': str(log), 'INSTALL_WORKS': str(int(install_works)),
                   'MISSING_AFTER': str(int(missing_after))}
            result = subprocess.run(['/bin/bash', str(SCRIPT)], env=env,
                                    capture_output=True, text=True, timeout=5)
            return result, log.read_text() if log.exists() else ''

    def test_preinstalled_tools_skip_apt(self):
        result, log = self.run_setup(ready=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(log, '')

    def test_cold_runner_installs_required_tools(self):
        result, log = self.run_setup()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('update -qq', log)
        self.assertIn('--no-install-recommends ffmpeg fontconfig fonts-dejavu-core', log)
        self.assertIn('ffprobe mock', result.stdout)

    def test_package_error_fails_closed(self):
        result, _ = self.run_setup(install_works=False)
        self.assertNotEqual(result.returncode, 0)

    def test_missing_tools_after_successful_apt_fails_closed(self):
        result, _ = self.run_setup(missing_after=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('unavailable after setup', result.stdout)
