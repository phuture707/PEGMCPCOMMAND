//! Live-catalog Monte Carlo / exhaustive matchup engine.
//! Updated for live server ship stats (November 2026).
//! Combat rules faithful to peg_combat.py and docs/calc.html:
//! - Specific ship class targeting (Fighter, Corvette, Frigate, Destroyer, Cruiser, Battleship)
//! - Efficiency tiers: T1 = 100%, T2 = 80%, T3 = 70%. No shot outside those classes.
//! - Per-ship EMP stun disruption: chance = max(0, 0.5 - empRes/100), zero hull damage
//! - Stunned ships cannot fire in the same round, reset at end of round

use std::time::Instant;

#[derive(Clone, Copy, PartialEq, Eq, Debug)]
pub enum HullClass {
    Fighter = 0,
    Corvette = 1,
    Frigate = 2,
    Destroyer = 3,
    Cruiser = 4,
    Battleship = 5,
}

#[derive(Clone, Copy)]
pub struct ShipDef {
    pub name: &'static str,
    pub faction: &'static str,
    pub class: HullClass,
    pub armor: f64,
    pub damage: f64,
    pub emp_damage: f64,
    pub emp_res: f64,
    pub init: u8,
    pub cost_m: f64,
    pub cost_c: f64,
    pub cost_e: f64,
    pub t1: Option<HullClass>,
    pub t2: Option<HullClass>,
    pub t3: Option<HullClass>,
    pub cloak: bool,
}

impl ShipDef {
    pub fn cost(&self) -> f64 {
        self.cost_m + self.cost_c + self.cost_e
    }
}

pub const N: usize = 23;
pub const N_ARCH: usize = 25;
pub const BUDGET: f64 = 10_000_000.0;

pub const VAN_CENTURION: usize = 0;
pub const VAN_COLOSSUS: usize = 1;
pub const VAN_GUARDIAN: usize = 2;
pub const VAN_IMPERATOR: usize = 3;
pub const VAN_PICKET: usize = 4;
pub const VAN_SENTINEL: usize = 5;
pub const VAN_SOVEREIGN: usize = 6;
pub const VAN_TITAN: usize = 7;
pub const ASH_FANG: usize = 8;
pub const ASH_JUGGERNAUT: usize = 9;
pub const ASH_MARAUDER: usize = 10;
pub const ASH_OBLIVION: usize = 11;
pub const ASH_RAVAGER: usize = 12;
pub const ASH_REAPER: usize = 13;
pub const ASH_TALON: usize = 14;
pub const ASH_VIPER: usize = 15;
pub const SYN_ARC: usize = 16;
pub const SYN_LATTICE: usize = 17;
pub const SYN_MONOLITH: usize = 18;
pub const SYN_NEXUS: usize = 19;
pub const SYN_OBELISK: usize = 20;
pub const SYN_PULSE: usize = 21;
pub const SYN_SINGULARITY: usize = 22;

pub const DEFS: [ShipDef; N] = [
    ship("Centurion", "Vanguard", HullClass::Fighter, 20.0, 12.0, 0.0, 35.0, 10, 92.0, 92.0, 105.0, Some(HullClass::Frigate), None, None, false),
    ship("Colossus", "Vanguard", HullClass::Destroyer, 55.0, 0.0, 15.0, 90.0, 3, 250.0, 250.0, 250.0, Some(HullClass::Fighter), Some(HullClass::Corvette), Some(HullClass::Battleship), false),
    ship("Guardian", "Vanguard", HullClass::Corvette, 35.0, 20.0, 0.0, 65.0, 11, 150.0, 150.0, 180.0, Some(HullClass::Fighter), Some(HullClass::Frigate), None, false),
    ship("Imperator", "Vanguard", HullClass::Battleship, 85.0, 0.0, 25.0, 88.0, 5, 510.0, 510.0, 510.0, Some(HullClass::Cruiser), Some(HullClass::Destroyer), None, false),
    ship("Picket", "Vanguard", HullClass::Fighter, 20.0, 11.0, 0.0, 35.0, 9, 90.0, 90.0, 110.0, Some(HullClass::Corvette), None, None, false),
    ship("Sentinel", "Vanguard", HullClass::Frigate, 50.0, 30.0, 0.0, 88.0, 12, 220.0, 220.0, 250.0, Some(HullClass::Corvette), Some(HullClass::Fighter), None, false),
    ship("Sovereign", "Vanguard", HullClass::Cruiser, 75.0, 0.0, 20.0, 83.0, 4, 420.0, 420.0, 420.0, Some(HullClass::Frigate), Some(HullClass::Battleship), None, false),
    ship("Titan", "Vanguard", HullClass::Frigate, 50.0, 32.0, 0.0, 90.0, 12, 210.0, 210.0, 260.0, Some(HullClass::Cruiser), Some(HullClass::Battleship), None, false),
    ship("Fang", "Ashkari", HullClass::Fighter, 14.0, 8.0, 0.0, 30.0, 8, 100.0, 70.0, 70.0, Some(HullClass::Frigate), Some(HullClass::Corvette), None, false),
    ship("Juggernaut", "Ashkari", HullClass::Battleship, 86.0, 50.0, 0.0, 94.0, 6, 525.0, 470.0, 470.0, Some(HullClass::Cruiser), None, None, false),
    ship("Marauder", "Ashkari", HullClass::Destroyer, 46.0, 26.0, 0.0, 88.0, 7, 300.0, 265.0, 265.0, Some(HullClass::Cruiser), None, None, false),
    ship("Oblivion", "Ashkari", HullClass::Battleship, 90.0, 55.0, 0.0, 96.0, 24, 450.0, 580.0, 580.0, None, None, None, true),
    ship("Ravager", "Ashkari", HullClass::Destroyer, 48.0, 25.0, 0.0, 87.0, 8, 280.0, 250.0, 250.0, Some(HullClass::Battleship), None, None, false),
    ship("Reaper", "Ashkari", HullClass::Battleship, 82.0, 50.0, 0.0, 94.0, 6, 500.0, 450.0, 450.0, Some(HullClass::Destroyer), None, None, false),
    ship("Talon", "Ashkari", HullClass::Corvette, 28.0, 15.0, 0.0, 55.0, 7, 180.0, 145.0, 145.0, Some(HullClass::Fighter), Some(HullClass::Destroyer), None, false),
    ship("Viper", "Ashkari", HullClass::Destroyer, 40.0, 22.0, 0.0, 86.0, 6, 260.0, 225.0, 225.0, Some(HullClass::Corvette), None, None, false),
    ship("Arc", "Synthara", HullClass::Corvette, 20.0, 0.0, 4.0, 55.0, 2, 150.0, 180.0, 150.0, Some(HullClass::Fighter), Some(HullClass::Corvette), None, false),
    ship("Lattice", "Synthara", HullClass::Corvette, 22.0, 0.0, 5.0, 57.0, 2, 160.0, 180.0, 160.0, Some(HullClass::Frigate), None, None, false),
    ship("Monolith", "Synthara", HullClass::Frigate, 35.0, 0.0, 10.0, 80.0, 1, 225.0, 260.0, 225.0, Some(HullClass::Cruiser), Some(HullClass::Battleship), None, false),
    ship("Nexus", "Synthara", HullClass::Corvette, 22.0, 0.0, 7.0, 57.0, 2, 155.0, 180.0, 155.0, Some(HullClass::Destroyer), None, None, false),
    ship("Obelisk", "Synthara", HullClass::Cruiser, 57.0, 0.0, 20.0, 92.0, 2, 400.0, 440.0, 400.0, Some(HullClass::Battleship), Some(HullClass::Cruiser), None, false),
    ship("Pulse", "Synthara", HullClass::Fighter, 12.0, 0.0, 2.0, 39.0, 1, 95.0, 125.0, 95.0, Some(HullClass::Corvette), Some(HullClass::Frigate), None, false),
    ship("Singularity", "Synthara", HullClass::Cruiser, 57.0, 0.0, 19.0, 92.0, 1, 410.0, 450.0, 410.0, Some(HullClass::Destroyer), None, None, false),
];

const fn ship(
    name: &'static str,
    faction: &'static str,
    class: HullClass,
    armor: f64,
    damage: f64,
    emp_damage: f64,
    emp_res: f64,
    init: u8,
    cost_m: f64,
    cost_c: f64,
    cost_e: f64,
    t1: Option<HullClass>,
    t2: Option<HullClass>,
    t3: Option<HullClass>,
    cloak: bool,
) -> ShipDef {
    ShipDef {
        name,
        faction,
        class,
        armor,
        damage,
        emp_damage,
        emp_res,
        init,
        cost_m,
        cost_c,
        cost_e,
        t1,
        t2,
        t3,
        cloak,
    }
}

pub const ARCH_NAMES: [&str; N_ARCH] = [
    // Vanguard (0..8)
    "VG Titan (Frigate line)",
    "VG Guardian (Corvette)",
    "VG Sentinel (Frigate)",
    "VG Centurion (Fighter)",
    "VG Picket (Screen)",
    "VG Colossus/Sov (EMP)",
    "VG Balanced Warfleet",
    "VG Heavy Armada",
    // Ashkari (8..16)
    "Ash Reaper (Battleship)",
    "Ash Juggernaut (Heavy)",
    "Ash Viper (Destroyer)",
    "Ash Marauder (Line)",
    "Ash Ravager (Capital-hunt)",
    "Ash Talon (Corvette)",
    "Ash Fang (Fighter rush)",
    "Ash Combined Raid",
    // Synthara (16..22)
    "Syn Pulse (Fighter EMP)",
    "Syn Arc/Lattice (Screen)",
    "Syn Nexus (Destroyer-lock)",
    "Syn Monolith (Frigate EMP)",
    "Syn Obelisk/Sing (Cruiser)",
    "Syn Full EMP Fleet",
    // Hybrids / Variants (22..25)
    "VG Titan+Sentinel Wall",
    "Ash Reaper+Juggernaut",
    "Ash Fang+Reaper Blitz",
];

pub const ARCH_FAC: [&str; N_ARCH] = [
    "Vanguard", "Vanguard", "Vanguard", "Vanguard", "Vanguard", "Vanguard", "Vanguard", "Vanguard",
    "Ashkari", "Ashkari", "Ashkari", "Ashkari", "Ashkari", "Ashkari", "Ashkari", "Ashkari",
    "Synthara", "Synthara", "Synthara", "Synthara", "Synthara", "Synthara",
    "Vanguard", "Ashkari", "Ashkari",
];

fn buy(counts: &mut [u32; N], idx: usize, spend: f64) {
    let n = (spend / DEFS[idx].cost()).max(0.0) as u32;
    counts[idx] = n;
}

pub fn fleet_total(arch: usize, budget: f64) -> [u32; N] {
    let mut c = [0u32; N];
    match arch {
        // Vanguard
        0 => buy(&mut c, VAN_TITAN, budget),
        1 => buy(&mut c, VAN_GUARDIAN, budget),
        2 => buy(&mut c, VAN_SENTINEL, budget),
        3 => buy(&mut c, VAN_CENTURION, budget),
        4 => buy(&mut c, VAN_PICKET, budget),
        5 => {
            buy(&mut c, VAN_COLOSSUS, budget * 0.50);
            buy(&mut c, VAN_SOVEREIGN, budget * 0.50);
        }
        6 => {
            buy(&mut c, VAN_TITAN, budget * 0.40);
            buy(&mut c, VAN_GUARDIAN, budget * 0.30);
            buy(&mut c, VAN_CENTURION, budget * 0.30);
        }
        7 => {
            buy(&mut c, VAN_TITAN, budget * 0.35);
            buy(&mut c, VAN_SENTINEL, budget * 0.25);
            buy(&mut c, VAN_IMPERATOR, budget * 0.20);
            buy(&mut c, VAN_COLOSSUS, budget * 0.20);
        }
        // Ashkari
        8 => buy(&mut c, ASH_REAPER, budget),
        9 => buy(&mut c, ASH_JUGGERNAUT, budget),
        10 => buy(&mut c, ASH_VIPER, budget),
        11 => buy(&mut c, ASH_MARAUDER, budget),
        12 => buy(&mut c, ASH_RAVAGER, budget),
        13 => buy(&mut c, ASH_TALON, budget),
        14 => buy(&mut c, ASH_FANG, budget),
        15 => {
            buy(&mut c, ASH_REAPER, budget * 0.35);
            buy(&mut c, ASH_JUGGERNAUT, budget * 0.25);
            buy(&mut c, ASH_VIPER, budget * 0.20);
            buy(&mut c, ASH_TALON, budget * 0.20);
        }
        // Synthara
        16 => buy(&mut c, SYN_PULSE, budget),
        17 => {
            buy(&mut c, SYN_ARC, budget * 0.50);
            buy(&mut c, SYN_LATTICE, budget * 0.50);
        }
        18 => buy(&mut c, SYN_NEXUS, budget),
        19 => buy(&mut c, SYN_MONOLITH, budget),
        20 => {
            buy(&mut c, SYN_OBELISK, budget * 0.50);
            buy(&mut c, SYN_SINGULARITY, budget * 0.50);
        }
        21 => {
            buy(&mut c, SYN_PULSE, budget * 0.25);
            buy(&mut c, SYN_LATTICE, budget * 0.25);
            buy(&mut c, SYN_MONOLITH, budget * 0.25);
            buy(&mut c, SYN_OBELISK, budget * 0.25);
        }
        // Hybrids
        22 => {
            buy(&mut c, VAN_TITAN, budget * 0.50);
            buy(&mut c, VAN_SENTINEL, budget * 0.50);
        }
        23 => {
            buy(&mut c, ASH_REAPER, budget * 0.50);
            buy(&mut c, ASH_JUGGERNAUT, budget * 0.50);
        }
        _ => {
            buy(&mut c, ASH_FANG, budget * 0.40);
            buy(&mut c, ASH_REAPER, budget * 0.60);
        }
    }
    c
}

pub fn fleet_income(arch: usize) -> [u32; N] {
    let wallet_m = BUDGET * 0.47;
    let wallet_c = BUDGET * 0.31;
    let wallet_e = BUDGET * 0.22;
    let shares = fleet_total(arch, BUDGET);
    let mut out = [0u32; N];
    let mut spent_frac = [0.0f64; N];
    let mut tot_cost = 0.0;
    for i in 0..N {
        let v = shares[i] as f64 * DEFS[i].cost();
        spent_frac[i] = v;
        tot_cost += v;
    }
    if tot_cost <= 0.0 {
        return out;
    }
    for i in 0..N {
        if shares[i] == 0 {
            continue;
        }
        let f = spent_frac[i] / tot_cost;
        let d = &DEFS[i];
        let n_m = if d.cost_m > 0.0 { (wallet_m * f) / d.cost_m } else { f64::MAX };
        let n_c = if d.cost_c > 0.0 { (wallet_c * f) / d.cost_c } else { f64::MAX };
        let n_e = if d.cost_e > 0.0 { (wallet_e * f) / d.cost_e } else { f64::MAX };
        out[i] = n_m.min(n_c).min(n_e).max(0.0) as u32;
    }
    out
}

pub fn value(counts: &[u32; N]) -> f64 {
    let mut v = 0.0;
    for i in 0..N {
        v += counts[i] as f64 * DEFS[i].cost();
    }
    v
}

fn collect_targets(
    enemy: &[u32; N],
    t1: Option<HullClass>,
    t2: Option<HullClass>,
    t3: Option<HullClass>,
    round: u32,
) -> (Vec<usize>, f64) {
    let cloak_ok = |i: usize| !(round == 1 && DEFS[i].cloak);
    let uncloaked_exist = (0..N).any(|i| enemy[i] > 0 && cloak_ok(i));
    let visible = |i: usize| enemy[i] > 0 && (!uncloaked_exist || cloak_ok(i));

    let matching = |cls: HullClass| -> Vec<usize> {
        let mut v = Vec::new();
        for i in 0..N {
            if visible(i) && DEFS[i].class == cls {
                v.push(i);
            }
        }
        v
    };

    for (p, cls) in [(0, t1), (1, t2), (2, t3)] {
        if let Some(cls) = cls {
            let m = matching(cls);
            if !m.is_empty() {
                let eff = if p == 0 { 1.0 } else if p == 1 { 0.80 } else { 0.70 };
                return (m, eff);
            }
        }
    }
    // Listed classes only. Absent or dead classes do not open fire on anyone else.
    (Vec::new(), 1.0)
}

fn fire(
    shooter: usize,
    atk: bool,
    round: u32,
    atk_c: &mut [u32; N],
    def_c: &mut [u32; N],
    atk_emp: &mut [u32; N],
    def_emp: &mut [u32; N],
) {
    let (own_c, enemy_c, own_emp, enemy_emp) = if atk {
        (&mut *atk_c, &mut *def_c, &mut *atk_emp, &mut *def_emp)
    } else {
        (&mut *def_c, &mut *atk_c, &mut *def_emp, &mut *atk_emp)
    };

    let total_count = own_c[shooter];
    let stunned_count = own_emp[shooter].min(total_count);
    let active_count = total_count.saturating_sub(stunned_count);
    if active_count == 0 {
        return;
    }

    let s = &DEFS[shooter];
    let (targets, eff) = collect_targets(enemy_c, s.t1, s.t2, s.t3, round);
    if targets.is_empty() {
        return;
    }

    // 1. Kinetic Firepower
    if s.damage > 0.0 {
        let mut remaining = active_count as f64 * s.damage * eff;
        for &t in &targets {
            if remaining <= 0.0 {
                break;
            }
            let live = enemy_c[t];
            if live == 0 {
                continue;
            }
            let armor = DEFS[t].armor;
            let mut killed = ((remaining / armor).floor() as u32).min(live);
            if killed == 0 && remaining > armor * 0.75 {
                killed = 1;
            }
            if killed == 0 {
                break;
            }
            let used = killed as f64 * armor;
            enemy_c[t] -= killed;
            enemy_emp[t] = enemy_emp[t].min(enemy_c[t]);
            remaining -= used;
        }
    }

    // 2. EMP Disruption (per-ship stun, zero direct damage)
    if s.emp_damage > 0.0 {
        let mut remaining_shots = active_count as f64 * s.emp_damage * eff;
        for &t in &targets {
            if remaining_shots <= 0.0 {
                break;
            }
            let live = enemy_c[t];
            let available = live.saturating_sub(enemy_emp[t].min(live));
            if available == 0 {
                continue;
            }
            let emp_chance = (0.50 - DEFS[t].emp_res / 100.0).clamp(0.0, 1.0);
            if emp_chance <= 0.0 {
                continue;
            }
            let stunned = available.min((remaining_shots * emp_chance) as u32);
            if stunned == 0 {
                break;
            }
            enemy_emp[t] += stunned;
            remaining_shots -= stunned as f64 / emp_chance;
        }
    }
}

pub fn simulate(mut atk: [u32; N], mut def: [u32; N], rounds: u32) -> (f64, f64) {
    let atk0 = value(&atk);
    let def0 = value(&def);
    for round in 1..=rounds {
        if value(&atk) <= 0.0 || value(&def) <= 0.0 {
            break;
        }
        let mut atk_emp = [0u32; N];
        let mut def_emp = [0u32; N];

        for init in 1u8..=25 {
            for i in 0..N {
                if DEFS[i].init == init {
                    fire(i, true, round, &mut atk, &mut def, &mut atk_emp, &mut def_emp);
                }
            }
            for i in 0..N {
                if DEFS[i].init == init {
                    fire(i, false, round, &mut atk, &mut def, &mut atk_emp, &mut def_emp);
                }
            }
        }
    }
    (atk0 - value(&atk), def0 - value(&def))
}

fn print_matrix(title: &str, fleets: &[[u32; N]; N_ARCH], rounds: u32) {
    println!("\n=== {title}  rounds={rounds}  budget≈{BUDGET:.0} ===");
    println!(
        "{:<26} {:>10} {:>10} {:>10} {:>10}",
        "archetype", "win%", "loss%", "draw%", "avg net M"
    );
    let mut fac_w = [0u64; 3];
    let mut fac_n = [0u64; 3];
    let fac_i = |f: &str| match f {
        "Vanguard" => 0,
        "Ashkari" => 1,
        _ => 2,
    };
    let mut rows: Vec<(usize, f64, f64, f64, f64)> = Vec::new();
    for i in 0..N_ARCH {
        let mut w = 0u64;
        let mut l = 0u64;
        let mut d = 0u64;
        let mut net = 0.0;
        let mut n = 0u64;
        for j in 0..N_ARCH {
            if i == j {
                continue;
            }
            let (atk_lost, def_lost) = simulate(fleets[i], fleets[j], rounds);
            let nv = def_lost - atk_lost;
            net += nv;
            n += 1;
            if nv > BUDGET * 0.05 {
                w += 1;
            } else if nv < -BUDGET * 0.05 {
                l += 1;
            } else {
                d += 1;
            }
            let fi = fac_i(ARCH_FAC[i]);
            fac_n[fi] += 1;
            if nv > BUDGET * 0.05 {
                fac_w[fi] += 1;
            }
        }
        let tot = n as f64;
        rows.push((i, w as f64 / tot * 100.0, l as f64 / tot * 100.0, d as f64 / tot * 100.0, net / tot / 1e6));
    }
    rows.sort_by(|a, b| b.1.partial_cmp(&a.1).unwrap());
    for (i, wr, lr, dr, nv) in &rows {
        println!(
            "{:<26} {:>9.1}% {:>9.1}% {:>9.1}% {:>+10.2}  {}",
            ARCH_NAMES[*i], wr, lr, dr, nv, ARCH_FAC[*i]
        );
    }
    println!("\nFaction attacker win rate (excluding mirrors, ±5% of budget = draw):");
    for (name, i) in [("Ashkari", 1), ("Vanguard", 0), ("Synthara", 2)] {
        let wr = fac_w[i] as f64 / fac_n[i].max(1) as f64 * 100.0;
        println!("  {name:<10} {wr:>5.1}%");
    }
}

fn print_cost_mix() {
    println!("Live combat hull mineral mix (vs claimed planetary 47/31/22):");
    for fac in ["Vanguard", "Ashkari", "Synthara"] {
        let mut m = 0.0;
        let mut c = 0.0;
        let mut e = 0.0;
        for d in &DEFS {
            if d.faction == fac {
                m += d.cost_m;
                c += d.cost_c;
                e += d.cost_e;
            }
        }
        let t = m + c + e;
        println!(
            "  {fac:<10} M {:4.1}%  C {:4.1}%  E {:4.1}%   metal-vs-47 {:+.1} pp",
            m / t * 100.0,
            c / t * 100.0,
            e / t * 100.0,
            m / t * 100.0 - 47.0
        );
    }
}

fn main() {
    println!("Pegasus live-catalog matchup engine");
    println!("Source: peg_combat.SHIP_DEFINITIONS (Live November 2026)");
    println!("Kinetic: active_count * damage * eff  |  EMP: active_count * emp_damage * eff (chance: 0.5 - res/100)");
    print_cost_mix();

    let total: [[u32; N]; N_ARCH] = core::array::from_fn(|i| fleet_total(i, BUDGET));
    let income: [[u32; N]; N_ARCH] = core::array::from_fn(fleet_income);

    let t0 = Instant::now();
    print_matrix("EQUAL TOTAL MINERALS 10M  (1 round / 1 tick)", &total, 1);
    print_matrix("EQUAL TOTAL MINERALS 10M  (3 rounds)", &total, 3);
    print_matrix("INCOME-LIMITED 47/31/22 wallet of 10M  (3 rounds)", &income, 3);
    println!("\nTotal simulation time: {:?}", t0.elapsed());
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reaper_shoots_before_titan() {
        assert!(DEFS[ASH_REAPER].init < DEFS[VAN_TITAN].init);
    }

    #[test]
    fn reaper_does_not_shoot_a_frigate() {
        let mut atk = [0u32; N];
        let mut def = [0u32; N];
        buy(&mut atk, ASH_REAPER, 1_000_000.0);
        buy(&mut def, VAN_TITAN, 1_000_000.0);
        let (al, dl) = simulate(atk, def, 1);
        // Reaper lists Destroyer only. Titan is a Frigate, so Reaper deals nothing.
        // Titan lists Battleship second, so Titan does shoot the Reaper.
        assert_eq!(dl, 0.0, "Reaper must not damage a Frigate, destroyed {dl}");
        assert!(al > 0.0, "Titan should still fire on the Battleship");
    }

    #[test]
    fn titan_emp_immune() {
        let chance = (0.50 - DEFS[VAN_TITAN].emp_res / 100.0).clamp(0.0, 1.0);
        assert_eq!(chance, 0.0, "Titan 90% EMP resistance makes it immune to EMP stun");
    }
}
