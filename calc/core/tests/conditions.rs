//! U5: what the condition handlers (src/handlers/conditions.rs) and Showdown's helpers (src/battle.rs) leave out
//! because the pinned Champions data cannot hold it. If a new pin adds one of these ids, this test fails, so the
//! left-out part of the Showdown function is ported before the calculator is used with that pin.

use vespasian_calc::battle::opt_sym;
use vespasian_calc::dex;
use vespasian_calc::events::{orders, run_numeric, Key, Ret};
use vespasian_calc::arith::Chain;

#[test]
fn ids_the_helpers_leave_out_are_not_in_the_pinned_data() {
    // Pokemon.ignoringAbility: Neutralizing Gas and Ability Shield; effectiveWeather: Utility Umbrella;
    // isGrounded: Telekinesis; isSemiInvulnerable: Shadow Force and Sky Drop; Sunny Day: Hydro Steam;
    // Grassy Terrain: Magnitude
    for id in ["neutralizinggas", "abilityshield", "utilityumbrella", "telekinesis", "shadowforce", "skydrop",
        "hydrosteam", "magnitude", "embargo"]
    {
        let present = opt_sym(id).map_or(false, |s| dex::move_data(s).is_some() || dex::ability_bits(s) != 0);
        assert!(!present, "{} is in the pinned data now: port the part of the Showdown helper that tests it", id);
    }
    // the only weather-suppressing ability in the data is Cloud Nine
    let cloud = opt_sym("cloudnine").expect("cloudnine is in the dictionary");
    assert!(dex::ability_bits(cloud) & dex::ability_flags::SUPPRESS_WEATHER != 0);
}

#[test]
fn tied_handlers_are_tried_in_every_order() {
    // two side handlers with the same priority and sub-order tie (Showdown shuffles them): 2 orders
    let side = Key::new(0, false, 4);
    assert_eq!(orders(&[side, side]).unwrap().len(), 2);
    // a Pokemon's handler beside a field handler of the same priority: the order is not known (speed)
    let mon = Key::new(6, true, 2);
    let field = Key::new(6, false, 5);
    assert_eq!(orders(&[mon, field]).unwrap().len(), 2);
    // different priorities: one order, high priority first
    let o = orders(&[Key::new(6, false, 5), Key::new(14, true, 2)]).unwrap();
    assert_eq!(o, vec![vec![1, 0]]);
    // the same value in every order is exact; different values are not computed
    let same = run_numeric(&[(side, 1i64), (side, 2i64)], 100, |_, _, c: &mut Chain| {
        c.chain(2732, 4096);
        Ret::Same
    });
    assert_eq!(same, Ok(Chain::new().apply(100) * 0 + {
        let mut c = Chain::new();
        c.chain(2732, 4096);
        c.chain(2732, 4096);
        c.apply(100)
    }));
    let differ = run_numeric(&[(side, 1i64), (side, 2i64)], 100, |h, v, _| Ret::Value(if *h == 1 { v + 1 } else { v * 2 }));
    assert!(differ.is_err());
}

/// Handlers that only chain modifiers, worked out once (`Chained`), give every value what running them on it gives, a tie
/// whose orders differ included.
#[test]
fn chained_modifiers_are_the_event_run_on_each_value() {
    use vespasian_calc::events::{handler_orders, Chained};
    let tied = Key::new(0, true, 7);
    let sets: [&[(Key, f64)]; 6] = [
        &[],
        &[(tied, 1.5)],
        &[(Key::new(5, false, 5), 1.3), (tied, 0.5)],
        &[(tied, 1.3), (tied, 0.75)],
        &[(tied, 2732.0 / 4096.0), (tied, 4915.0 / 4096.0), (tied, 4915.0 / 4096.0)],
        &[(tied, 1.2), (tied, 1.1), (tied, 0.33), (Key::new(-1, true, 7), 0.9)],
    ];
    let mut differ = 0;
    for set in sets {
        let all = if set.is_empty() { Vec::new() } else { handler_orders(set).unwrap() };
        let chained = Chained::new(set, &all, |m, c| c.chain_f(*m, 1.0));
        for value in (0..3000).chain([65535, 1 << 20]) {
            let want = run_numeric(set, value, |m, _, c| {
                c.chain_f(*m, 1.0);
                Ret::Same
            });
            differ += want.is_err() as i32;
            assert_eq!(chained.apply(value), want, "{value} by {set:?}");
        }
    }
    assert!(differ > 0, "no tie gave different values");
}
