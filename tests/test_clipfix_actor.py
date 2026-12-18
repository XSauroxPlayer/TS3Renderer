"""tools/clipfix.py actor: the actor a clip is for, read from its name past a mod's own prefix and by its ending."""
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'tools'))
import clipfix  # noqa: E402


@pytest.mark.parametrize('name, who', [
    ('a2o_counterfeitingMachine_counterfeit_loopCrank', 'a'),
    ('a_idle_neutral_armsSide_wtC_breatheLoop50', 'a'),
    ('A2O_flamingo_kick', 'a'),
    ('a_[FT]DieExhaustedS4toS3_x', 'a'),
    ('cpTS4_a2o_cowplant_feed_idle_x', 'a'),         # a mod's prefix in front
    ('dlTS4_a2o_dolphin_interaction_wave_x', 'a'),
    ('rcT_c2o_controller_get_x', 'c'),
    ('c2o_carousel_idles_sittingLoop_rideForward_x', 'c'),
    ('p2o_trampoline_stop_x', 'p'),
    ('ac2a_soc_neutral_attackSim_insulting_neutral_x', 'ac'),   # a cat's, not an adult Sim's
    ('ah_run_speed2_x', 'ah'),
    ('ad2o_staircaseL_Mansion_descend_right_x', 'ad'),
    ('a2p_feedToddlerOnLap_loop2_x', 'a'),
    ('a2p_feedToddlerOnLap_loop2_y', 'p'),              # the second actor's: a toddler's
    ('a2c_soc_neutral_hug_y', 'c'),
    ('c2a_soc_neutral_hug_y', 'a'),
    ('ac2a_soc_neutral_attackSim_insulting_neutral_y', 'a'),
    ('a2a_soc_talkToHeldChild_shy_z', None),            # a third actor's: not told by the name
    ('ac_wheeze_x2', 'ac'),
    ('a2o_tent_wooHoo_stop_y', 'a'),                    # the second Sim on an object: the same kind as the first
    ('a_elanvrOFB_soc_dining_propose_proposee_45cw_accept_y', 'a'),
    ('a2t_pool_splash_laugh_y', 'a'),                   # a teen's: the adult rig
    ('a_elanvrOFB_toastingGlass_toast_seated_listen_sequence_z', 'a'),
    ('o2a_counterfeitingMachine_counterfeit_loopCrank', None),
    ('elanvrOFB_cashRegister_x', None),
])
def test_actor(name, who):
    assert clipfix.actor(name) == who
