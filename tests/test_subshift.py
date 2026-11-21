import io
import tempfile
import unittest
from contextlib import redirect_stdout, redirect_stderr
from pathlib import Path

from subshift import Sync, main, parse_time, transform


class TimingTests(unittest.TestCase):
    def test_exact_anchor_math(self):
        sync = Sync.anchors([(2000, 2400), (22000, 22600)])
        self.assertEqual([sync(t) for t in (2000, 12000, 22000, 25100)], [2400, 12500, 22600, 25731])

    def test_reversed_anchor(self):
        for points in ([(1, 3), (2, 1)], [(1, 2), (1, 3)]):
            with self.assertRaises(ValueError):
                Sync.anchors(points)

    def test_crlf_bom_and_no_final_newline(self):
        text = '\ufeff1\r\n00:00:01,230   -->  00:00:02,230\r\nA --> B'
        corrected, events = transform(text, Sync(target=100))
        self.assertEqual(corrected, text.replace(',230', ',330'))
        self.assertEqual(events[0].line, 2)

    def test_vtt_notes_and_settings(self):
        text = Path('examples/workshop.vtt').read_text(encoding='utf-8')
        result, cues = transform(text, Sync(target=500))
        self.assertIn('00:02.500 --> 00:04.500 align:start position:10%', result)
        self.assertIn('Wide shot --> close-up', result)
        self.assertEqual(len(cues), 3)

    def test_hour_rollover(self):
        text = 'WEBVTT\n\n59:59.800 --> 01:00:00.500\nText\n'
        self.assertIn('01:00:00.100 --> 01:00:00.800', transform(text, Sync(target=300))[0])

    def test_zero_offset_preserves_examples(self):
        for file in Path('examples').glob('workshop.*'):
            source = file.read_text(encoding='utf-8')
            self.assertEqual(transform(source, Sync())[0], source)

    def test_overlap_counter(self):
        text = ('WEBVTT\n\n00:00.000 --> 00:08.000\nA\n\n'
                '00:01.000 --> 00:02.000\nB\n\n00:03.000 --> 00:04.000\nC')
        self.assertEqual([event.overlaps for event in transform(text, Sync())[1]], [False, True, True])

    def test_reject_invalid(self):
        for text in ('00:61.123', '1:2.123', '00:45,123', '00:00:00.5'):
            with self.assertRaises(ValueError):
                parse_time(text)
        for text in ('', 'WEBVTT\n\n00:00.000 --> 00:08.000\n<00:01.200>Word',
                     '1\n00:00:01,000 --> 00:00:01,000\nX',
                     'WEBVTT\n\n00:00.000 --> 00:01.000\nA\n00:02.000 --> 00:03.000\nB'):
            with self.assertRaises(ValueError):
                transform(text, Sync())

    def test_output_exclusive_and_validation(self):
        with tempfile.TemporaryDirectory() as tmp, redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            out = Path(tmp, 'fixed.srt')
            args = ['examples/workshop.srt', '-o', str(out), '--offset-ms']
            self.assertEqual(main(args + ['-2100']), 2)
            self.assertFalse(out.exists())
            self.assertEqual(main(args + ['-2000']), 0)
            saved = out.read_bytes()
            self.assertIn(b'00:00:00,000', saved)
            self.assertEqual(main(args + ['800']), 2)
            self.assertEqual(out.read_bytes(), saved)

    def test_rounding_at_half_millisecond(self):
        sync = Sync.anchors([(0, 1), (4, 3)])
        self.assertEqual([sync(t) for t in (0, 1, 2, 3, 4)], [1, 2, 2, 2, 3])
