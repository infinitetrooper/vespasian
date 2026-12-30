//! Weather, terrain, rooms, and the sides' conditions.

use super::{Condition, Reader};
use crate::ids::{group, Sym};
use crate::text::{effect, Parts};

impl Reader {
    /// An effect's turns, and whether its setter's item is hidden and could make it last longer.
    fn turns_of(&mut self, id: Sym, p: &Parts, tags: usize) -> (Option<i32>, bool) {
        let known = self.ids.dex.known;
        let Some(turns) = self.ids.dex.condition(id).and_then(|c| c.turns).filter(|_| !self.ids.dex.is(id, group::ENDLESS)) else {
            return (None, false);
        };
        let k = &known;
        let item = match () {
            _ if id == k.raindance => k.damprock,
            _ if id == k.sunnyday => k.heatrock,
            _ if id == k.sandstorm => k.smoothrock,
            _ if id == k.snowscape || id == k.hail => k.icyrock,
            _ if self.ids.dex.is(id, group::TERRAINS) => k.terrainextender,
            _ if id == k.reflect || id == k.lightscreen || id == k.auroraveil => k.lightclay,
            _ => return (Some(turns), false),
        };
        let of = p.tag(tags, "of").filter(|x| !x.is_empty()).and_then(|x| self.named(x));
        let Some(setter) = of.or_else(|| self.act.as_ref().and_then(|a| self.sides[a.slot.0].mon(a.k))) else { return (Some(turns), false) };
        if self.pool[setter].item == item && !self.ignores_item(setter) {
            (Some(8), false)
        } else {
            (Some(turns), !self.pool[setter].item_known)
        }
    }

    pub(super) fn weather(&mut self, p: &Parts) {
        if p.tag(3, "upkeep").is_some() {
            return;
        }
        let id = self.ids.id(p.at(2));
        if !id.some() || p.at(2) == "none" {
            (self.field.weather, self.field.weather_turns) = (Sym::NONE, None);
            return;
        }
        let (turns, unsure) = self.turns_of(id, p, 3);
        (self.field.weather, self.field.weather_turns, self.field.weather_unsure) = (id, turns, unsure);
    }

    pub(super) fn field_start(&mut self, p: &Parts) {
        let id = self.ids.id(effect(p.at(2)));
        let (turns, unsure) = self.turns_of(id, p, 3);
        if self.ids.dex.is(id, group::TERRAINS) {
            (self.field.terrain, self.field.terrain_turns, self.field.terrain_unsure) = (id, turns, unsure);
        } else {
            self.field.set(id, turns);
        }
    }

    pub(super) fn field_activate(&mut self, p: &Parts) {
        if p.at(2) == "move: Fairy Lock" {
            let id = self.ids.dex.known.fairylock;
            let turns = self.ids.dex.condition(id).and_then(|c| c.turns);
            self.field.set(id, turns);
        }
    }

    pub(super) fn field_end(&mut self, p: &Parts) {
        let id = self.ids.id(effect(p.at(2)));
        if !self.ids.dex.is(id, group::TERRAINS) {
            self.field.pseudo.retain(|x| x.0 != id);
        } else if self.field.terrain == id {
            (self.field.terrain, self.field.terrain_turns) = (Sym::NONE, None);
        }
    }

    pub(super) fn side_start(&mut self, p: &Parts) {
        let Some(s) = super::side_of(p.at(2)) else { return };
        let known = self.ids.dex.known;
        let id = self.ids.id(effect(p.at(3)));
        let layered = id == known.spikes || id == known.toxicspikes;
        if let Some(c) = self.sides[s].condition(id).filter(|_| layered) {
            c.layers = c.layers.map(|n| n + 1);
            return;
        }
        let (turns, unsure) = self.turns_of(id, p, 4);
        self.sides[s].set_condition(Condition { id, turns, layers: layered.then_some(1), unsure });
    }

    pub(super) fn side_end(&mut self, p: &Parts) {
        let Some(s) = super::side_of(p.at(2)) else { return };
        let id = self.ids.id(effect(p.at(3)));
        self.sides[s].end_condition(id);
    }

    /// Court Change. Wide Guard and Quick Guard stay.
    pub(super) fn swap_conditions(&mut self) {
        let [a, b] = &mut self.sides;
        let dex = &self.ids.dex;
        let take = |s: &mut super::Side| -> Vec<Condition> {
            let (go, stay) = s.conditions.drain(..).partition(|c| dex.is(c.id, group::COURT_CHANGE));
            s.conditions = stay;
            go
        };
        let (x, y) = (take(a), take(b));
        a.conditions.extend(y);
        b.conditions.extend(x);
    }
}
