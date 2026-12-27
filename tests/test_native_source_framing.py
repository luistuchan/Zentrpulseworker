import unittest
from unittest.mock import patch
from pathlib import Path
import clipper
from test_worker import w


class NativeSourceFramingTests(unittest.TestCase):
    def test_visual_cuts_split_framing_without_removing_original_audio(self):
        words = [{'word': 'source.', 'start': i, 'end': i+.95} for i in range(14)]
        shots = clipper.shot_plan(words, 0, 14, [], visual_cuts=[4.2, 6.5, 9.1])
        self.assertEqual(shots[0]['start'], 0)
        self.assertEqual(shots[-1]['end'], 14)
        self.assertEqual(sum(s['end']-s['start'] for s in shots), 14)
        self.assertEqual([s['start'] for s in shots if s['native_source_cut']], [4.2, 6.5, 9.1])
        self.assertTrue(all(s['end'] == n['start'] for s,n in zip(shots,shots[1:])))

    def test_fragmented_detector_ids_recover_only_one_stable_spatial_subject(self):
        words = [{'word': 'word', 'start': i*.5, 'end': (i+1)*.5} for i in range(12)]
        points = []
        for i in range(15):
            faces = [] if i in (4, 9) else [{'id': i//5, 'box': [250+i%3, 112, 105, 105], 'score': 1}]
            points.append({'time': i*.4, 'faces': faces})
        shot = clipper.shot_plan(words, 0, 6, points)[0]
        self.assertEqual(shot['mode'], 'stable_single_face')
        self.assertGreaterEqual(len(shot['centers']), 9)

    def test_competing_faces_do_not_inherit_single_speaker_crop(self):
        points = [{'time': i*.4, 'faces': [{'id': i//3, 'box': [240, 110, 100, 100], 'score': 0},
                     {'id': 9, 'box': [440, 110, 100, 100], 'score': 0}]} for i in range(12)]
        self.assertEqual(clipper.stable_single_face_centers(points, 0), [])

    def test_native_cut_detector_keeps_only_in_range_pts(self):
        from types import SimpleNamespace
        stderr = b'pts_time:0.5\npts_time:4.2\npts_time:7.4\npts_time:19.9\n'
        with patch.object(clipper.subprocess, 'run', return_value=SimpleNamespace(stderr=stderr)):
            self.assertEqual(clipper.native_visual_cuts(Path('fixture.mp4'), 3, 23, w), [4.2,7.4])

    def test_tighter_speaker_caption_band_can_avoid_lower_thirds(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp)/'caption.ass'
            clipper.caption_file([{'word': 'test', 'start': 0., 'end': 1.}], 0, 1, path, w, margin_v=560)
            self.assertIn(',110,110,560,1', path.read_text())

    def test_sentence_cuts_never_count_as_visual_variation(self):
        # Same speaker throughout, including short face-tracker ID resets.
        shots = [{'start': i*5, 'end': (i+1)*5, 'speaker_track':i,
                  'native_source_cut':False, 'centers':[[0,455+i,165,124],[1,456+i,165,124]]} for i in range(5)]
        result = clipper.visual_variation(shots,25)
        self.assertEqual(result['meaningful_visual_transitions'],0)
        self.assertEqual(result['longest_unchanged_visual_seconds'],25)
        with self.assertRaises(w.Hold):
            clipper.verify_visual_variation(shots,25,[],w)
        # A native edit or an actual source-specific B-roll interval is evidence.
        shots[2]['native_source_cut']=True
        self.assertEqual(clipper.visual_variation(shots,25)['meaningful_visual_transitions'],1)
        self.assertEqual(clipper.verify_visual_variation(shots,25,[{'start':16,'end':18}],w)['longest_unchanged_visual_seconds'],10)
