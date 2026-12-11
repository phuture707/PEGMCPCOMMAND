"""Checks the live one-round formulae against hand totals."""
from peg_combat import simulate_combat

FANG = "main-ashkari-fang"
SENT = "main-vanguard-sentinel"
TITAN = "main-vanguard-titan"
COLOSSUS = "main-vanguard-colossus"
IMP = "main-vanguard-imperator"
VIPER = "main-ashkari-viper"
MARAUDER = "main-ashkari-marauder"
RAVAGER = "main-ashkari-ravager"
SUB = "main-vanguard-subverter"


def test_colossus_stuns_every_fang_and_loses_none():
    result = simulate_combat(
        attacker_fleet={COLOSSUS: 40000},
        defender_fleet={FANG: 125000},
        defender_research={"SoldierBonus": -0.10},
    )
    assert result["attacker"]["lostCounts"].get(COLOSSUS, 0) == 0
    assert result["defender"]["survivedCounts"].get(FANG, 0) == 125000
    stunned = result["roundDetails"][0]["events"]
    assert any("Fang stunned 125000" in line for line in stunned)


def test_fang_kills_half_the_frigates_then_sentinel_answers():
    result = simulate_combat(
        attacker_fleet={FANG: 125000},
        defender_fleet={SENT: 21739, TITAN: 22058},
        defender_research={"SoldierBonus": -0.10},
    )
    assert result["defender"]["lostCounts"][SENT] == 9927
    assert result["defender"]["lostCounts"][TITAN] == 10072
    assert result["attacker"]["lostCounts"][FANG] == 17717


def test_titan_does_not_shoot_a_fighter():
    result = simulate_combat(
        attacker_fleet={TITAN: 1000},
        defender_fleet={FANG: 1000},
        defender_research={"SoldierBonus": -0.10},
    )
    assert result["defender"]["lostCounts"].get(FANG, 0) == 0
    assert any("Titan" in line and "holds fire" in line for line in result["roundDetails"][0]["events"])


def test_titan_shoots_a_turret_when_no_listed_class_is_present():
    result = simulate_combat(
        attacker_fleet={TITAN: 100},
        defender_fleet={},
        defender_pds={"Laser Battery": 1},
        defender_research={"SoldierBonus": -0.10},
    )
    events = result["roundDetails"][0]["events"]
    assert any("Titan" in line and "turrets at 100%" in line for line in events)
    assert any("Laser Battery destroyed" in line for line in events)
    # Laser fires first at Medium, 74 * 70% = 51.8, one Titan of armor 50.
    assert result["attacker"]["lostCounts"].get(TITAN, 0) == 1


def test_shield_halves_gun_damage_until_its_health_runs_out():
    bare = simulate_combat(
        attacker_fleet={FANG: 100},
        defender_fleet={SENT: 100},
        defender_research={"SoldierBonus": -0.10},
    )
    shielded = simulate_combat(
        attacker_fleet={FANG: 100},
        defender_fleet={SENT: 100},
        defender_pds={"Shield Generator": 5},
        defender_research={"SoldierBonus": -0.10},
    )
    assert bare["defender"]["lostCounts"][SENT] == 16
    assert shielded["defender"]["lostCounts"][SENT] == 8
    assert any("Shield absorbed" in line for line in shielded["roundDetails"][0]["events"])


def test_a_turret_damaged_before_it_fires_hits_at_half_strength():
    from peg_combat import CombatGroup
    from peg_formula import resolve_engagement

    shooter = CombatGroup(
        unit_id="gun", name="Gun", count=1, armor=60, gun=1, damage=100,
        emp_damage=0, emp_resistance=0, init=1, ship_class="LIGHT",
        target_class1="FRIGATE", target_class2="", target_class3="", side="attacker",
    )
    bait = CombatGroup(
        unit_id="fang", name="Fang", count=1, armor=1000, gun=0, damage=0,
        emp_damage=0, emp_resistance=0, init=9, ship_class="LIGHT",
        target_class1="", target_class2="", target_class3="", side="defender",
        category="FIGHTER",
    )
    turret = CombatGroup(
        unit_id="laser", name="Laser", count=1, armor=200, gun=1, damage=100,
        emp_damage=0, emp_resistance=0, init=5, ship_class="PDS",
        target_class1="LIGHT", target_class2="", target_class3="", side="defender",
        is_pds=True, current_hp=200,
    )
    resolve_engagement([shooter], [bait, turret])
    assert turret.current_hp == 100
    assert shooter.count == 1


def test_imperator_stuns_the_destroyer_pack():
    result = simulate_combat(
        attacker_fleet={IMP: 19607},
        defender_fleet={VIPER: 14084, MARAUDER: 12048, RAVAGER: 12820},
        defender_research={"SoldierBonus": -0.10},
    )
    assert result["attacker"]["lostCounts"].get(IMP, 0) == 0
    events = result["roundDetails"][0]["events"]
    assert any("Viper stunned 14084" in line for line in events)
    assert any("Marauder stunned 12048" in line for line in events)
    assert any("Ravager stunned 12820" in line for line in events)


def test_subverter_steal_uses_armor_and_spends_its_own_ships():
    result = simulate_combat(
        attacker_fleet={SUB: 1000},
        defender_fleet={VIPER: 1000},
        defender_research={"SoldierBonus": -0.10},
    )
    # 1000 * 40 shots, resist 86, armor 40: floor(40000 * 0.14 / 40) = 140 stolen.
    stolen = 1000 - result["defender"]["survivedCounts"].get(VIPER, 0)
    assert stolen == 140
    assert result["attacker"]["lostCounts"][SUB] > 0


def test_salvage_is_a_shared_twenty_eighty_pool():
    result = simulate_combat(
        attacker_fleet={FANG: 100},
        defender_fleet={SENT: 100},
        defender_research={"SoldierBonus": -0.10},
    )
    pool = result["salvage"]["total"]
    assert result["salvage"]["attacker"]["total"] == int(pool * 0.20) or abs(
        result["salvage"]["attacker"]["total"] - pool * 0.20
    ) < 3
    assert result["salvage"]["defender"]["total"] > result["salvage"]["attacker"]["total"]


if __name__ == "__main__":
    test_colossus_stuns_every_fang_and_loses_none()
    test_fang_kills_half_the_frigates_then_sentinel_answers()
    test_titan_does_not_shoot_a_fighter()
    test_titan_shoots_a_turret_when_no_listed_class_is_present()
    test_shield_halves_gun_damage_until_its_health_runs_out()
    test_a_turret_damaged_before_it_fires_hits_at_half_strength()
    test_imperator_stuns_the_destroyer_pack()
    test_subverter_steal_uses_armor_and_spends_its_own_ships()
    test_salvage_is_a_shared_twenty_eighty_pool()
    print("9 passed")
