"""tools/modfix.py: the report lists a package's seats and seated clips with the advice for their kind."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import modfix  # noqa: E402


def test_report_lists_seats_props_and_seated_clips():
    results = [{'name': 'chairs.package', 'written': None, 'fixed': 0,
                'jazz': [{'machine': '00000000000000AB', 'object': '00000000:0000000000000007', 'actor': 'cup'}],
                'seats': ['seat: chairs.package 0000000000000001 ChairDining: 2 seat poses, gap +8.0..+8.2 cm: '
                          'sit_template a2o_sitTemplate_sit_loopBreathe: floats 8.0 cm over the seat'],
                'clips': [{'name': 'a2o_chair_sit_read', 'changed': '', 'notes': [],
                           'left': ['seated: 5 seats, gap +9.0..+11.0 cm: floats 9.0..11.0 cm (every seat)']}]}]
    text = modfix.report(results)
    assert '- **seat** (1 packages): ' + modfix.ADVICE['seat'] in text
    assert '- **seated** (1 clips): ' + modfix.ADVICE['seated'] in text
    assert '- **prop** (1 packages): ' in text
    assert '- seat: chairs.package 0000000000000001 ChairDining' in text
    assert '  - left: seated: 5 seats' in text
