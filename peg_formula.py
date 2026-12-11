"""One-round combat resolution from the live Formulae & Calculations page.

Ships fire only at a listed naval class that still has ships.
Primary 100%, secondary 70%, tertiary 50%.
If none of those classes remain, an attacker shoots the defender's turrets at 100%.
With no turrets either, it holds its fire. The shield is never a target.
Equal initiative uses the pre-tier ship counts, then the tier is applied.
Damage, EMP and steal are split across that class by ship count and do not overflow.
"""

from __future__ import annotations

import math
from typing import Any, List, Sequence, Tuple

EFFICIENCY = (1.0, 0.70, 0.50)


def _cls(group: Any) -> str:
    return (getattr(group, "category", "") or "").upper()


def _targets(group: Any) -> List[str]:
    out = []
    for attr in ("target_class1", "target_class2", "target_class3"):
        raw = getattr(group, attr, "") or ""
        if raw:
            out.append(str(raw).upper())
    return out


def _matches(group: Any, token: str) -> bool:
    token = token.upper()
    if _cls(group) == token:
        return True
    weight = (getattr(group, "ship_class", "") or "").upper()
    if token in ("LIGHT", "MEDIUM", "HEAVY", "SPECIAL", "PDS") and weight == token:
        return True
    if token == "ROIDS" and getattr(group, "asteroid_capacity", 0) > 0:
        return True
    if token == "RESOURCES" and (
        getattr(group, "resource_capacity", 0) > 0 or getattr(group, "non_combat", False)
    ):
        return True
    return False


def _can_steal(group: Any) -> bool:
    if getattr(group, "is_pds", False) or getattr(group, "non_combat", False):
        return False
    if (getattr(group, "ship_class", "") or "").upper() == "SPECIAL":
        return False
    return True


def _emp_resist(group: Any) -> float:
    ability = getattr(group, "capital_ability", None) or {}
    if isinstance(ability, dict) and ability.get("type") == "siege_barrier":
        return 100.0
    return float(getattr(group, "emp_resistance", 0) or 0)


def _active(group: Any) -> int:
    stunned = min(int(getattr(group, "emp_disabled", 0) or 0), int(group.count))
    return max(0, int(group.count) - stunned)


def _unit_cost(group: Any) -> int:
    cost = getattr(group, "cost", None) or {}
    return int(cost.get("metal", 0) + cost.get("crystal", 0) + cost.get("eonium", 0))


def _is_turret(group: Any) -> bool:
    return bool(getattr(group, "is_pds", False)) and not getattr(group, "is_shield", False)


def _gun_scale(group: Any) -> float:
    """A damaged turret hits for its remaining share of health."""
    if not _is_turret(group):
        return 1.0
    max_hp = float(getattr(group, "armor", 0) or 0)
    hp = float(getattr(group, "current_hp", 0) or 0)
    if max_hp <= 0:
        return 1.0
    return max(0.0, min(1.0, hp / max_hp))


def resolve_engagement(
    attackers: Sequence[Any],
    defenders: Sequence[Any],
    attacker_damage_multiplier: float = 1.0,
    shield: Any = None,
) -> List[str]:
    """Resolve the single engagement round. Mutates counts, stuns, and steal losses.

    shield, when set, is a dict with "hp" and "pct". It soaks that fraction of
    attacker gun damage until its health is gone. EMP and stealing ignore it.
    """
    events: List[str] = []
    stolen: List[Tuple[Any, int]] = []

    inits = sorted({int(g.init) for g in list(attackers) + list(defenders)})
    for init in inits:
        atk = [g for g in attackers if g.count > 0]
        deff = [g for g in defenders if g.count > 0]
        snap = {id(g): int(g.count) for g in atk + deff}
        buckets: dict = {}

        for shooters, enemies, hitting_defenders, damage_mult in (
            (atk, deff, True, attacker_damage_multiplier),
            (deff, atk, False, 1.0),
        ):
            for shooter in shooters:
                if int(shooter.init) != init or _active(shooter) <= 0:
                    continue
                active = _active(shooter)
                scale = _gun_scale(shooter)
                listed = _targets(shooter)
                if not listed and shooter.emp_damage > 0:
                    key = (hitting_defenders, "*")
                    buckets.setdefault(key, [0.0, 0.0, 0.0])
                    buckets[key][1] += active * float(shooter.emp_damage) * scale
                    events.append(
                        f"{shooter.name} disruption field, {active} ships, {int(active * shooter.emp_damage * scale)} EMP shots across the enemy fleet"
                    )
                    continue
                chosen = None
                for index, token in enumerate(listed):
                    if any(
                        _matches(enemy, token) and not _is_turret(enemy) and snap.get(id(enemy), 0) > 0
                        for enemy in enemies
                    ):
                        chosen = (index, token)
                        break
                if chosen is None:
                    turrets = [
                        enemy for enemy in enemies
                        if hitting_defenders and _is_turret(enemy) and snap.get(id(enemy), 0) > 0
                    ]
                    if turrets:
                        bucket = buckets.setdefault((True, "TURRET"), [0.0, 0.0, 0.0])
                        bucket[0] += active * float(shooter.damage) * damage_mult * scale
                        bucket[1] += active * float(shooter.emp_damage) * scale
                        events.append(f"{shooter.name} x{active} -> turrets at 100%")
                    else:
                        events.append(f"{shooter.name} x{active} holds fire")
                    continue
                index, token = chosen
                efficiency = EFFICIENCY[index] if index < len(EFFICIENCY) else EFFICIENCY[-1]
                bucket = buckets.setdefault((hitting_defenders, token), [0.0, 0.0, 0.0])
                bucket[0] += active * float(shooter.damage) * damage_mult * scale * efficiency
                bucket[1] += active * float(shooter.emp_damage) * scale * efficiency
                bucket[2] += active * float(getattr(shooter, "subversion_damage", 0) or 0) * scale * efficiency
                events.append(
                    f"{shooter.name} x{active} -> {token} at {int(efficiency * 100)}%"
                )

        _soak_shield(buckets, shield, events)

        for (hitting_defenders, token), (damage, emp_shots, steal_shots) in buckets.items():
            enemies = deff if hitting_defenders else atk
            if token == "*":
                groups = [
                    g for g in enemies
                    if snap.get(id(g), 0) > 0 and not getattr(g, "is_shield", False) and not _is_turret(g)
                ]
            elif token == "TURRET":
                groups = [g for g in enemies if _is_turret(g) and snap.get(id(g), 0) > 0]
            else:
                groups = [
                    g for g in enemies
                    if _matches(g, token) and not _is_turret(g) and snap.get(id(g), 0) > 0
                ]
            total = sum(snap[id(g)] for g in groups)
            if total <= 0:
                continue
            for group in groups:
                share = snap[id(group)] / total
                if damage > 0 and _is_turret(group):
                    _hurt_turret(group, damage * share, events)
                elif damage > 0 and group.armor > 0:
                    kills = min(int(group.count), int(math.floor(damage * share / group.armor)))
                    group.count -= kills
                    group.gun_dead = int(getattr(group, "gun_dead", 0) or 0) + kills
                    if kills:
                        events.append(f"{group.name} lost {kills} to guns")
                left = int(group.count)
                if emp_shots > 0 and left > 0:
                    resist = _emp_resist(group)
                    stunned = min(left, int(math.floor(emp_shots * share * (100.0 - resist) / 100.0)))
                    group.emp_disabled = int(getattr(group, "emp_disabled", 0) or 0) + stunned
                    if stunned:
                        events.append(f"{group.name} stunned {stunned}")
                left = int(group.count)
                if steal_shots > 0 and left > 0 and group.armor > 0 and _can_steal(group):
                    resist = float(getattr(group, "subversion_resistance", 0) or 0)
                    taken = min(
                        left,
                        int(math.floor(steal_shots * share * (100.0 - resist) / 100.0 / group.armor)),
                    )
                    if taken:
                        group.count -= taken
                        group.stolen_away = int(getattr(group, "stolen_away", 0) or 0) + taken
                        stolen.append((group, taken))
                        events.append(f"{group.name} stolen {taken}")

    stolen_value = 0
    for source, taken in stolen:
        stolen_value += taken * _unit_cost(source)
        host = next((g for g in attackers if g.unit_id == source.unit_id), None)
        if host is None:
            attackers.append(_stolen_group(source, taken))
        else:
            host.count += taken

    _consume_stealers(attackers, stolen_value, events)
    return events


def _soak_shield(buckets: dict, shield: Any, events: List[str]) -> None:
    """Cut attacker gun damage by the shield's percent, limited by its remaining health."""
    if not shield or float(shield.get("hp", 0) or 0) <= 0 or float(shield.get("pct", 0) or 0) <= 0:
        return
    keys = [key for key, vals in buckets.items() if key[0] and vals[0] > 0]
    total = sum(buckets[key][0] for key in keys)
    if total <= 0:
        return
    absorbed = min(float(shield["hp"]), total * float(shield["pct"]))
    shield["hp"] = float(shield["hp"]) - absorbed
    keep = (total - absorbed) / total
    for key in keys:
        buckets[key][0] *= keep
    events.append(f"Shield absorbed {int(absorbed)} damage, {int(shield['hp'])} HP left")


def _hurt_turret(group: Any, dealt: float, events: List[str]) -> None:
    hp = float(getattr(group, "current_hp", 0) or 0)
    taken = min(hp, dealt)
    group.current_hp = hp - taken
    if group.current_hp <= 0:
        group.count = 0
        group.current_hp = 0
        group.gun_dead = int(getattr(group, "gun_dead", 0) or 0) + 1
        events.append(f"{group.name} destroyed")
    elif taken > 0:
        events.append(f"{group.name} took {int(taken)} damage, {int(group.current_hp)} HP left")


def _stolen_group(source: Any, taken: int) -> Any:
    clone = type(source)(
        unit_id=source.unit_id,
        name=source.name,
        count=taken,
        armor=source.armor,
        gun=source.gun,
        damage=source.damage,
        emp_damage=source.emp_damage,
        emp_resistance=source.emp_resistance,
        init=source.init,
        ship_class=source.ship_class,
        target_class1=source.target_class1,
        target_class2=source.target_class2,
        target_class3=source.target_class3,
        side="attacker",
        cost=dict(source.cost or {}),
        resource_capacity=getattr(source, "resource_capacity", 0),
        asteroid_capacity=getattr(source, "asteroid_capacity", 0),
        category=source.category,
        non_combat=getattr(source, "non_combat", False),
    )
    clone.initial_count = 0
    clone.subversion_damage = getattr(source, "subversion_damage", 0)
    clone.subversion_resistance = getattr(source, "subversion_resistance", 0)
    return clone


def _consume_stealers(attackers: Sequence[Any], stolen_value: int, events: List[str]) -> None:
    if stolen_value <= 0:
        return
    stealers = [g for g in attackers if float(getattr(g, "subversion_damage", 0) or 0) > 0 and g.count > 0]
    pool = sum(g.count * _unit_cost(g) for g in stealers)
    if pool <= 0:
        return
    for group in stealers:
        part = stolen_value * (group.count * _unit_cost(group) / pool)
        lose = min(int(group.count), int(round(part / _unit_cost(group)))) if _unit_cost(group) else 0
        if lose <= 0:
            continue
        group.count -= lose
        group.steal_spent = int(getattr(group, "steal_spent", 0) or 0) + lose
        events.append(f"{group.name} spent {lose} stealing")
