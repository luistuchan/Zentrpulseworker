import unittest
from unittest.mock import patch
from pathlib import Path
import tempfile
import wave
import struct
import math
import press_story as p
from test_worker import w

class PressTimingTests(unittest.TestCase):
    def setUp(self):
        self.r=next(r for r in p.catalog() if r.get('source_group')=='times-square-2027-numeral-installation')
    def test_shorter_voice_preserves_actual_visual_payoff(self):
        speech=[3.3,3.3,3.4,3.0]
        spans=p.plan_timing(self.r,speech,30)
        self.assertGreaterEqual(spans[1],3.6)
        self.assertGreaterEqual(spans[2],3.8)
        self.assertTrue(p.timing_proof_valid(self.r,spans,speech))
        self.assertTrue(all(0<=s-v<=.600001 for s,v in zip(spans,speech)))
        self.assertGreaterEqual(sum(spans),14)
    def test_too_long_or_too_short_is_held_with_actual_scene_diagnostic(self):
        with self.assertRaisesRegex(ValueError,r'seven: narration 4.200s; reviewed visual bounds 2.900–4.000s'):
            p.plan_timing(self.r,[4.2,4,4,4],30)
        with self.assertRaisesRegex(ValueError,r'install: narration 3.000s'):
            p.plan_timing(self.r,[3.3,3.4,3.0,3.0],30)
        self.assertFalse(p.timing_proof_valid(self.r,[3.5,4,4,4],[3.3,4.2,4,4]))
        self.assertFalse(p.timing_proof_valid(self.r,[3.5,4,4,4],[3.3,3,4,4]))
    def test_protected_audio_intact_without_tempo_even_when_over_target(self):
        # Two non-silent boundary markers on a natural 5.4s WAV. Exact
        # protected leading/tail preservation is tested, not an ASR claim.
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);scene={'id':'sample','narration':'First and last words.'}
            original=folder/'input.wav'
            with wave.open(str(original),'wb') as f:
                f.setnchannels(1);f.setsampwidth(2);f.setframerate(48000)
                data=[int(8000*math.sin(2*math.pi*440*i/48000)) if i<4800 or i>=254400 else 0 for i in range(259200)]
                f.writeframes(struct.pack('<'+'h'*len(data),*data))
            run=w.run
            with patch.object(w,'local_file',return_value=original),patch.object(w,'run',wraps=run) as call:
                out,seconds=w.narration(scene,folder,{'audio':{'sample':'input.wav'}},natural_timing=True)
                self.assertAlmostEqual(seconds,5.62,places=3)
                self.assertFalse(any('atempo' in str(a) for a,k in call.call_args_list))
            with wave.open(str(out),'rb') as f:
                data=struct.unpack('<'+'h'*f.getnframes(),f.readframes(f.getnframes()))
            self.assertTrue(any(data[5760:10560]))
            self.assertTrue(any(data[260160:264960]))
            self.assertFalse(any(data[:5760]))
            self.assertFalse(any(data[-4800:]))

    def test_impossible_preflight_runs_no_scene_encoder(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp)
            api=SimpleNamespace(Hold=w.Hold,with_consistent_narrator=w.with_consistent_narrator,narration=Mock(side_effect=[(folder/'audio.wav',t) for t in (4.2,4.,4.,4.,4.1)]),duration=lambda _:5.,run=Mock())
            files={a['id']:folder/(a['id']+'.mp4') for a in self.r['assets']}
            with patch.object(p,'verify_recipe',return_value=self.r),patch.object(p,'checked_asset',return_value={}):
                with self.assertRaisesRegex(w.Hold,r'seven: narration 4.100s'):
                    p.render_verified({},self.r,files,folder,30,api=api)
            self.assertEqual(api.narration.call_count,5)
            self.assertTrue(all(k['natural_timing'] for a,k in api.narration.call_args_list))
            api.run.assert_not_called()
    def test_measured_direction_uses_one_exact_alternate_only(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as temp:
            folder=Path(temp);r=self.r
            files={a['id']:folder/(a['id']+'.mp4') for a in r['assets']}
            durations={str(files[a['id']]):a['duration_seconds'] for a in r['assets']}
            n=Mock(side_effect=[(folder/'audio.wav',t) for t in (4.2,3.3,3.0,3.4,3.4,3.6)])
            api=SimpleNamespace(Hold=w.Hold,narration=n,duration=lambda path:durations[str(path)])
            voices,speech,initial,source,choices=p.preflight_narration(r,files,folder,api,None)
            self.assertEqual(choices,['short','default','long','default'])
            self.assertEqual(n.call_count,6)
            self.assertEqual(n.call_args_list[4].args[0]['narration'],r['scenes'][0]['timing_variants']['short'])
            self.assertEqual(n.call_args_list[5].args[0]['narration'],r['scenes'][2]['timing_variants']['long'])
            self.assertEqual(n.call_args_list[4].args[0]['id'],'seven-timing-short')
            spans=p.plan_timing(r,speech,30,source)
            q={'scene_narration_seconds':speech,'scene_initial_narration_seconds':initial,'scene_source_seconds':source,'scene_narration_choices':choices}
            self.assertTrue(p.variant_proof_valid(r,spans,q))
            self.assertFalse(p.variant_proof_valid(r,spans,{**q,'scene_initial_narration_seconds':[3.5,3.3,3.4,3.4]}))
            with self.assertRaises(ValueError):p.selected_scenes(r,['invented','default','long','default'])
            selected=p.selected_scenes(r,choices)
            self.assertEqual(selected[2]['narration'],r['scenes'][2]['timing_variants']['long'])
            self.assertEqual(selected[2]['id'],r['scenes'][2]['id'])
