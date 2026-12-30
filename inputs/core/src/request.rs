//! What a player is asked: Showdown's request, typed. An engine that has these values fills in the struct; one that writes
//! Showdown's JSON goes through `Request::parse`.

use serde::{Deserialize, Deserializer};

/// A field JavaScript reads as true or false whatever it holds (`disabled` can be a text).
fn truthy<'de, D: Deserializer<'de>>(d: D) -> Result<bool, D::Error> {
    #[derive(Deserialize)]
    #[serde(untagged)]
    enum Any {
        Bool(bool),
        Number(f64),
        Text(String),
        Null(()),
    }
    Ok(match Any::deserialize(d)? {
        Any::Bool(b) => b,
        Any::Number(x) => x != 0.0 && !x.is_nan(),
        Any::Text(s) => !s.is_empty(),
        Any::Null(()) => false,
    })
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Request {
    pub wait: bool,
    pub team_preview: bool,
    pub max_chosen_team_size: Option<usize>,
    pub force_switch: Option<Vec<bool>>,
    /// by field slot
    pub active: Option<Vec<Option<Active>>>,
    pub side: Side,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Side {
    pub pokemon: Vec<Member>,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default, rename_all = "camelCase")]
pub struct Member {
    pub ident: String,
    pub details: String,
    pub condition: String,
    pub active: bool,
    pub stats: Option<Stats>,
    pub moves: Vec<String>,
    pub base_ability: String,
    pub ability: String,
    pub item: String,
    pub commanding: bool,
    pub reviving: bool,
}

#[derive(Clone, Copy, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Stats {
    pub atk: Option<f64>,
    pub def: Option<f64>,
    pub spa: Option<f64>,
    pub spd: Option<f64>,
    pub spe: Option<f64>,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Active {
    pub moves: Vec<Move>,
    #[serde(deserialize_with = "truthy")]
    pub trapped: bool,
    #[serde(rename = "canMegaEvo", deserialize_with = "truthy")]
    pub mega: bool,
    #[serde(rename = "canMegaEvoX", deserialize_with = "truthy")]
    pub mega_x: bool,
    #[serde(rename = "canMegaEvoY", deserialize_with = "truthy")]
    pub mega_y: bool,
}

#[derive(Clone, Debug, Default, Deserialize)]
#[serde(default)]
pub struct Move {
    pub id: String,
    pub pp: Option<f64>,
    pub maxpp: Option<f64>,
    /// Showdown's target type; a locked move has none
    pub target: String,
    #[serde(deserialize_with = "truthy")]
    pub disabled: bool,
}

impl Request {
    pub fn parse(json: &str) -> Result<Request, String> {
        serde_json::from_str(json).map_err(|e| format!("a request that can't be read: {e}"))
    }

    pub fn team(&self) -> &[Member] {
        &self.side.pokemon
    }
}

impl Member {
    pub fn fainted(&self) -> bool {
        self.condition.ends_with(" fnt")
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn reads_what_showdown_writes() {
        let r = Request::parse(r#"{"rqid":3,"active":[{"moves":[{"move":"Scald","id":"scald","pp":15,"maxpp":16,"target":"normal","disabled":""},
            {"id":"outrage","disabled":"x"}],"trapped":true,"canMegaEvo":true},null],"side":{"name":"A","id":"p1","pokemon":[
            {"ident":"p1: Milotic","condition":"0 fnt","stats":{"atk":80},"moves":["scald"]}]}}"#).unwrap();
        let a = r.active.as_ref().unwrap();
        let first = a[0].as_ref().unwrap();
        assert!(a[1].is_none() && first.trapped && first.mega && !first.mega_x);
        assert_eq!((first.moves[0].disabled, first.moves[1].disabled, first.moves[1].pp), (false, true, None));
        assert!(r.team()[0].fainted() && !r.wait);
        assert!(Request::parse("{").is_err());
    }
}
