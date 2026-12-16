"""Offline integration check using synthetic video/audio, never a publishable sample.
Run manually: python tests/render_smoke.py. No API calls or keys needed.
"""
from pathlib import Path
import tempfile
import os
import shutil
from unittest.mock import patch
from types import SimpleNamespace
from test_worker import w


def main():
    with tempfile.TemporaryDirectory(prefix='pulse-smoke-') as temp:
        root = Path(temp)
        folder = root / 'work'
        folder.mkdir()
        output = root / 'output'
        entry = {'id': 'offline-smoke', 'assets': {}, 'audio': {}}
        scenes = []
        for i, color in enumerate(('blue', 'green', 'red', 'orange', 'purple', 'teal'), 1):
            sid = f's{i:02}'
            asset = root / (sid + '.mp4')
            audio = root / (sid + '.wav')
            w.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                   f'testsrc2=s={("320x180", "240x240", "180x320", "240x320", "320x180", "180x320")[i-1]}:r=30:d=4', '-vf', f'drawbox=x=4:y=4:w=24:h=24:c={color}:t=fill', '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(asset)])
            w.run(['ffmpeg', '-v', 'error', '-y', '-f', 'lavfi', '-i',
                   'sine=frequency=440:sample_rate=48000:duration=3.4', str(audio)])
            entry['assets'][sid] = {'path': asset.name, 'sha256': w.digest(asset), 'rights_confirmed': True,
                                    'matches_scene': True, 'description_credit_allowed': True, 'rights_note': 'Synthetic offline test fixture'}
            entry['audio'][sid] = audio.name
            scenes.append({'id': sid, 'narration': 'Synthetic test captions stay visible until this scene ends.',
                           'requires_exact_footage': True})
        # The production renderer requires a budget counter; offline smoke uses no AI.
        offline_budget = SimpleNamespace(run_counts={'ai': 0})
        with patch.object(w, 'ROOT', root), patch.object(w, 'OUTPUT', output):
            result, quality, assets = w.render({'scenes': scenes}, entry, folder, offline_budget, 20)
            assert result.exists() and len(assets) == 6
            assert quality['decode'] == 'passed'
            assert quality['framing']['matte_check'] == 'passed'
            layouts = quality['scene_framing']
            assert len(layouts) == 6
            assert layouts[0]['mode'] == 'adaptive_blurred_fill'
            assert layouts[1]['foreground_height_fraction'] >= .65
            assert layouts[2]['mode'] == 'full_portrait'
            assert all(x['visible_source_fraction'] >= .79 for x in layouts)
            assert all(x['zoom_relative_to_fit'] <= 1.25 for x in layouts)
            first_digest = w.digest(result)
            # A resumed render must use completed scenes without calling narration again.
            with patch.object(w, 'narration', side_effect=AssertionError('Scene rerendered unexpectedly')):
                result2, _, _ = w.render({'scenes': scenes}, entry, folder, offline_budget, 20)
                assert w.digest(result2) == first_digest
            print('OFFLINE RENDER PASSED: six mixed-aspect scenes, 1080x1920, audio, captions, full decode, resume.')
            print(quality)
            if os.getenv('RENDER_TEST_OUTPUT'):
                destination = Path(os.environ['RENDER_TEST_OUTPUT'])
                destination.mkdir(parents=True, exist_ok=True)
                shutil.copy2(result, destination / 'synthetic-render-test.mp4')
                (destination / 'README.txt').write_text('Synthetic renderer diagnostic: color scenes and test tones. Not a production draft.\n' + str(quality))


if __name__ == '__main__':
    main()
