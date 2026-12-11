"""Check the whole manuscript, including rows beyond the visible preview."""
import sys
from pathlib import Path
from unittest.mock import patch

with patch.object(sys, 'path', [str(Path(__file__).resolve().parents[1] / 'dialogue_cue' / 'site'), *sys.path]):
    from scr_import import preview


def inspect_times(values, origin='01:00:00:00', rate='25'):
    rows = [dict(line=i, section='', role='甲', corrected_text='测试',
                 source_values={'in': value, 'out': ''}) for i, value in enumerate(values)]
    return preview(dict(rate=rate, origin=origin, rows=rows,
                        scr_source_mode='auto', scr_source_type='mixed'))


def test_early_rows_beyond_table_are_counted():
    result = inspect_times(['01:00:00:00'] * 30 + ['00:59:59:24', '00:00:00:00'])
    assert len(result['rows']) == 30
    assert result['before_origin'] == 2
    assert result['first_early'] == dict(line=31, time='00:59:59:24')


def test_relative_subtitles_missing_and_exact_origin_are_not_early():
    result = inspect_times(['00:00:01,250', '00:00:01.000', '', '01:00:00:00', '未定'])
    assert result['before_origin'] == 0 and result['first_early'] is None


def test_drop_frame_origin():
    result = inspect_times(['00:59:59;29', '01:00:00;00'], '01:00:00;00', '30000/1001')
    assert result['before_origin'] == 1
