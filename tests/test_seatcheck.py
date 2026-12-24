import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))

import seatcheck  # noqa: E402


def square(height, size=1.0, up=True):
    """Two triangles covering x, z in 0..size at a height, facing up (or down): corners a, b, c."""
    p = np.array([[0, height, 0], [size, height, 0], [size, height, size], [0, height, size]], float)
    return (p[[0, 0]], p[[2, 3]], p[[1, 2]]) if up else (p[[0, 0]], p[[1, 2]], p[[2, 3]])


def test_vertical_gives_the_face_height_under_a_point_and_nan_beside_it():
    a, b, c = square(0.45)
    y = seatcheck.vertical(np.array([[0.3, 0.5, 0.6], [2.0, 0.5, 0.5]]), a, b, c)
    assert np.isclose(y[0], 0.45)
    assert np.isnan(y[1])


def test_vertical_takes_the_nearest_of_two_faces_one_over_the_other():
    lower, upper = square(0.45), square(0.70)
    a, b, c = (np.concatenate([x, y]) for x, y in zip(lower, upper))
    y = seatcheck.vertical(np.array([[0.5, 0.50, 0.5], [0.5, 0.66, 0.5]]), a, b, c)
    assert np.allclose(y, [0.45, 0.70])


def body(height, n=200, seed=1):
    """n points over the seat: half at the given underside height, half 20 cm higher."""
    rng = np.random.default_rng(seed)
    xz = rng.uniform(0.1, 0.9, (n, 2))
    y = np.where(np.arange(n) % 2, height + 0.2, height)
    return np.column_stack([xz[:, 0], y, xz[:, 1]])


def test_seated_reads_the_gap_of_the_lower_half():
    found = seatcheck.seated(body(0.48), *square(0.45))
    assert np.isclose(found['gap_cm'], 3.0)
    assert np.isclose(found['cover'], 1.0)


def test_a_sim_beside_the_seat_or_high_over_it_is_not_seated():
    a, b, c = square(0.45)
    assert seatcheck.seated(body(0.48) + [3, 0, 0], a, b, c) is None
    assert seatcheck.seated(body(0.65), a, b, c) is None


def test_a_sim_floating_over_the_seat_is_seated_with_its_gap_and_no_cover():
    found = seatcheck.seated(body(0.55), *square(0.45))
    assert np.isclose(found['gap_cm'], 10.0)
    assert found['cover'] == 0.0


def test_half_off_the_seat_lowers_the_cover():
    points = body(0.48)
    points[: len(points) * 3 // 4, 0] += 3       # three quarters beside the seat
    found = seatcheck.seated(points, *square(0.45))
    assert found is not None and found['cover'] < 0.5


def test_faults_name_what_is_past_the_game_seats_limits():
    assert seatcheck.faults(6.5, 0.08, 9.0, 5.5) == []       # as far as the game's own seats go
    assert seatcheck.faults(7.5, 0.3, 4.0, 0.0) == ['floats 7.5 cm over the seat']
    assert seatcheck.faults(1.0, 0.3, 11.0, 0.0) == ['sinks 11.0 cm into the seat']
    assert seatcheck.faults(3.0, 0.05, 4.0, 6.5) == ['barely on the seat (cover 0.05: half off it, or floating over it)',
                                                     'arms inside the object (6.5 cm)']



def test_a_sim_sunk_into_a_cushion_reads_the_cushion_top_not_its_underside():
    top, under = square(0.45), square(0.38, up=False)
    a, b, c = (np.concatenate([x, y]) for x, y in zip(top, under))
    found = seatcheck.seated(body(0.42), a, b, c)
    assert np.isclose(found['gap_cm'], -3.0)


def test_postures_by_class():
    assert seatcheck.postures('Sims3.Gameplay.Objects.Seating.ChairDining') == seatcheck.DINING
    assert seatcheck.postures('Sims3.Gameplay.Objects.Seating.Mimics.BarstoolValue') == seatcheck.BARSTOOL
    assert seatcheck.postures('Sims3.Gameplay.Objects.Seating.Mimics.SofaClub') == seatcheck.LIVING
    assert seatcheck.postures('Sims3.Gameplay.Objects.Seating.ChairLounge') == ()
    assert seatcheck.postures('Sims3.Gameplay.Objects.Seating.Mimics.LoveseatLounge') == seatcheck.LIVING
    assert seatcheck.DINING[0] in seatcheck.LIVING          # a living seat starts upright, then leans back


def test_objk_class():
    data = b'\x00\x05Sims3.Gameplay.Objects.Seating.Mimics.SofaClub\x00'
    m = seatcheck.OBJK_CLASS.search(data)
    assert m.group() == b'Sims3.Gameplay.Objects.Seating.Mimics.SofaClub'
    assert seatcheck.SEAT_CLASS.search(m.group().decode())
    assert not seatcheck.SEAT_CLASS.search('Sims3.Gameplay.Objects.Tables.Mimics.TableCoffee')
    assert not seatcheck.SEAT_CLASS.search('Sims3.Gameplay.Objects.TS2OFB.FlowerWorkbench')
    assert seatcheck.SEAT_CLASS.search('Sims3.Gameplay.Objects.Seating.BenchPicnic')


def test_may_sit():
    sim = {seatcheck.PELVIS}
    seat = [[(0, 'diningChair', '_IKtarget_sitTemplate_butt'), (1, 'x', 'rootWorld')]]
    assert seatcheck.may_sit('a_wedding_happyLook_seated_loop_x', seat, sim)
    assert seatcheck.may_sit('a_drink_spitOut_seated_x', [[(0, 'x', 'rootWorld')]], sim)     # a seated name
    assert seatcheck.may_sit('a2o_chair_sit_02_x', [[(0, 'chair', 'sit_template_02')]], sim)  # a sofa's seat bone
    assert seatcheck.may_sit('mymod_a_sit_x', [], sim)                                        # a mod's prefix
    assert not seatcheck.may_sit('a_idle_breathe_x', [[(0, 'x', 'rootWorld')]], sim)          # nothing says sit
    assert not seatcheck.may_sit('a2o_bathtub_sit_x', [[(0, 'bathtub', '_slot_0')]], sim)     # an object's slot
    assert not seatcheck.may_sit('ad_sit_x', [], sim)                                         # a dog's
    assert not seatcheck.may_sit('a2o_book_carry_sit_book', [], set())                        # the book's half
    assert seatcheck.may_sit('a2o_book_readBook_sitting_x', [], sim)                           # a prop, seated
    assert not seatcheck.may_sit('a2o_lemonadeStand_getAdvice_start_sit_x', [], sim)          # the stand's own seat
    assert not seatcheck.may_sit('a2o_sitTemplate_getIn_x', [], sim)                          # starts standing
    assert not seatcheck.may_sit('a2o_hotTub_idles_x', [[(0, 'hotTub', 'sit_template_01')]], sim)
    assert seatcheck.may_sit('a2o_gameTable_roll_x', [[(0, 'chairX', 'sit_template')]], sim)


def test_grouped_faults():
    rows = [{'seat': '364 sit_template', 'faults': seatcheck.faults(9.0, 0.04, 0.0, 0.0)},
            {'seat': '598 sit_template', 'faults': []},
            {'seat': '365 sit_template', 'faults': seatcheck.faults(10.2, 0.02, 0.0, 0.0)}]
    assert seatcheck.grouped(rows) == ['floats 9.0..10.2 cm over the seat (seats 364, 365)',
                                       'barely on the seat (cover 0.02..0.04: half off it, or floating over it) '
                                       '(seats 364, 365)']


def test_thigh_angle():
    class Legs:
        names = ['b__L_Thigh__', 'b__L_Calf__', 'b__R_Thigh__', 'b__R_Calf__']

    def at(*points):
        m = np.tile(np.eye(4), (len(points), 1, 1))
        m[:, 3, :3] = points
        return m

    standing = at((0.1, 0.9, 0), (0.1, 0.45, 0), (-0.1, 0.9, 0), (-0.1, 0.45, 0))
    seated = at((0.1, 0.5, 0), (0.1, 0.48, 0.45), (-0.1, 0.5, 0), (-0.1, 0.48, 0.45))
    assert seatcheck.thigh_angle(Legs, standing) == 0
    assert 85 < seatcheck.thigh_angle(Legs, seated) < 90


def test_seats_for():
    assert seatcheck.seats_for('a2o_chairDining_idle_breathe') == seatcheck.DINING_SEATS
    assert seatcheck.seats_for('a_GraphicalXTC_CouchSitDown_AF') == seatcheck.LIVING_SEATS
    assert seatcheck.seats_for('a_drink_spitOut_seated_barStool_glass') == seatcheck.STOOLS
    assert seatcheck.seats_for('a_drink_spitOut_seated_x') == seatcheck.DINING_SEATS + seatcheck.LIVING_SEATS
    assert seatcheck.seats_for('a_elanvrOFB_toastingGlass_toast_seated_side_start_bar_x') == seatcheck.STOOLS
    assert seatcheck.seats_for('a_toast_seated_barrel_x') == seatcheck.DINING_SEATS + seatcheck.LIVING_SEATS


def test_own_seat():
    assert seatcheck.own_seat('a_elanvrOFB_chairBooth_cuddle_cuddler_accept_loop01_x', []) == 'chairBooth'
    assert seatcheck.own_seat('a2o_lifeguard_survey_breathe_x', [[(0, 'ChairLifeguard', 'sit_template')]]) == \
        'ChairLifeguard'
    for name in ('a2o_chairDining_idle_breathe', 'a_barStoolOut_idle_x', 'a2o_livingChairSeated_read_x',
                 'a_couchPotato_x', 'a2o_psyDisc_seated_x', 'a2o_chair_sit_x'):
        assert seatcheck.own_seat(name, [[(0, 'x', 'b__L_Hand__'), (1, 'diningChair', 'sit_template')]]) is None


def test_words_and_seat_objects():
    assert seatcheck._words('TsmInterrogationChair') == {'tsm', 'interrogation', 'chair'}
    assert seatcheck._words('chairInterrogation') == {'chair', 'interrogation'}
    objects = [(1, 'Sims3.Gameplay.Objects.TS3Medieval.TsmInterrogationChair'),
               (2, 'Sims3.Gameplay.Objects.TS3Medieval.TsmThrone'),
               (3, 'Sims3.Gameplay.Objects.Seating.ChairDining')]
    assert seatcheck.seat_objects('chairInterrogation', objects) == objects[:1]
    assert seatcheck.seat_objects('throne', objects) == objects[1:2]
    assert seatcheck.seat_objects('chairBooth', objects) == []
    assert seatcheck.own_seat('a2o_gameTable_placeBet_x', [[(0, 'chairX', 'sit_template')]]) is None
    bench = [(4, 'Sims3.Gameplay.Objects.TinkerBenches.TinkerHandRocket'),
             (5, 'Sims3.Gameplay.Objects.TinkerBenches.RocketBench')]
    assert seatcheck.seat_objects('tinkerRocketBench', bench) == bench[1:]
