//! Reading Showdown's lines: the parts of a line, idents, tags, HP texts and JavaScript's Number().

const MAX_PARTS: usize = 24;

/// A line cut at '|': [0] is what comes before the first bar (nothing), [1] the command. A part that is not there reads ''.
pub struct Parts<'a> {
    list: [&'a str; MAX_PARTS],
    len: usize,
}

impl<'a> Parts<'a> {
    pub fn of(line: &'a str) -> Parts<'a> {
        let mut p = Parts { list: [""; MAX_PARTS], len: 0 };
        for x in line.split('|').take(MAX_PARTS) {
            p.list[p.len] = x;
            p.len += 1;
        }
        p
    }

    pub fn at(&self, i: usize) -> &'a str {
        self.list[i]
    }

    pub fn cmd(&self) -> &'a str {
        self.list[1]
    }

    pub fn from(&self, i: usize) -> &[&'a str] {
        &self.list[i.min(self.len)..self.len]
    }

    /// The text of the last '[name] text' part from part `i` on: Some("") when the tag has no text.
    pub fn tag(&self, i: usize, name: &str) -> Option<&'a str> {
        self.from(i).iter().rev().find_map(|x| tag_text(x, name))
    }

    /// The Pokémon of the first '[of] ident' part from part `i` on.
    pub fn of_tag(&self, i: usize) -> Option<&'a str> {
        self.from(i).iter().find_map(|x| x.strip_prefix("[of] "))
    }
}

/// '[from] item: X' with name 'from' -> 'item: X'
pub fn tag_text<'a>(part: &'a str, name: &str) -> Option<&'a str> {
    let rest = part.strip_prefix('[')?.strip_prefix(name)?.strip_prefix(']')?;
    Some(rest.strip_prefix(' ').unwrap_or(rest))
}

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct Ident<'a> {
    /// 0: p1, 1: p2
    pub side: usize,
    /// field position (0: a, 1: b), None off the field
    pub pos: Option<usize>,
    pub name: &'a str,
}

/// 'p2a: Milotic', 'p2: Milotic'
pub fn ident(s: &str) -> Option<Ident<'_>> {
    let s = s.trim();
    let side = match s.as_bytes() {
        [b'p', b'1', ..] => 0,
        [b'p', b'2', ..] => 1,
        _ => return None,
    };
    let rest = &s[2..];
    let (pos, rest) = match rest.as_bytes().first() {
        Some(b'a') => (Some(0), &rest[1..]),
        Some(b'b') => (Some(1), &rest[1..]),
        _ => (None, rest),
    };
    let name = rest.strip_prefix(':')?;
    Some(Ident { side, pos, name: name.strip_prefix(' ').unwrap_or(name) })
}

/// JavaScript's Number(s): NaN for what is no number.
pub fn number(s: &str) -> f64 {
    let s = s.trim();
    if s.is_empty() { 0.0 } else { s.parse().unwrap_or(f64::NAN) }
}

/// A boost count: Number(s) || 0
pub fn count(s: &str) -> i32 {
    number(s) as i32
}

#[derive(Clone, Copy, Debug, PartialEq)]
pub struct Hp {
    pub now: f64,
    pub max: Option<f64>,
}

/// '54/100y' -> (54, 100)
fn fraction(s: &str) -> Option<(f64, f64)> {
    let digits = |s: &str| s.bytes().take_while(u8::is_ascii_digit).count();
    let a = digits(s);
    let rest = s[a..].strip_prefix('/')?;
    let b = digits(rest);
    if a == 0 || b == 0 {
        return None;
    }
    Some((s[..a].parse().ok()?, rest[..b].parse().ok()?))
}

/// '54/100y', '155/155 brn', '0 fnt' (tracker.js parseCondition)
pub struct Condition<'a> {
    pub hp: Hp,
    pub status: &'a str,
    pub fainted: bool,
}

pub fn condition(s: &str) -> Option<Condition<'_>> {
    let mut words = s.split_whitespace();
    let hp = words.next().unwrap_or("");
    let status = words.next().unwrap_or("");
    if hp == "0" || status == "fnt" {
        return Some(Condition { hp: Hp { now: 0.0, max: None }, status: "", fainted: true });
    }
    let (now, max) = fraction(hp)?;
    Some(Condition { hp: Hp { now, max: Some(max) }, status, fainted: false })
}

/// The HP alone (history.js parseHP).
pub fn hp(s: &str) -> Option<Hp> {
    let s = s.trim();
    if s == "0" || s.starts_with("0 ") {
        return Some(Hp { now: 0.0, max: None });
    }
    fraction(s).map(|(now, max)| Hp { now, max: Some(max) })
}

/// 'Charizard-Mega-Y, L50, F' -> 'Charizard-Mega-Y'
pub fn species_of(details: &str) -> &str {
    details.split(',').next().unwrap_or("").trim()
}

/// The name without 'move: ', 'ability: ' or 'item: '.
pub fn effect(s: &str) -> &str {
    ["move: ", "ability: ", "item: "].iter().find_map(|p| s.strip_prefix(p)).unwrap_or(s)
}

/// The name without 'move: '.
pub fn after_move(s: &str) -> &str {
    s.strip_prefix("move: ").unwrap_or(s)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn parts_and_tags() {
        let p = Parts::of("|-heal|p2a: Zoroark|50/100y|[from] item: Leftovers|[of] p1b: X|[silent]");
        assert_eq!((p.cmd(), p.at(3), p.at(9)), ("-heal", "50/100y", ""));
        assert_eq!(p.tag(3, "from"), Some("item: Leftovers"));
        assert_eq!(p.tag(3, "silent"), Some(""));
        assert_eq!(p.tag(3, "miss"), None);
        assert_eq!(p.of_tag(3), Some("p1b: X"));
        assert_eq!(Parts::of("|move|p1a: X|Dig|p2a: Y|[from]lockedmove").tag(4, "from"), Some("lockedmove"));
    }

    #[test]
    fn idents() {
        assert_eq!(ident("p2b: Mr. Mime"), Some(Ident { side: 1, pos: Some(1), name: "Mr. Mime" }));
        assert_eq!(ident("p1: Akhil: x"), Some(Ident { side: 0, pos: None, name: "Akhil: x" }));
        assert_eq!(ident("p3a: X"), None);
        assert_eq!(ident(""), None);
    }

    #[test]
    fn hp_texts() {
        let c = condition("54/100y par").unwrap();
        assert_eq!((c.hp.now, c.hp.max, c.status, c.fainted), (54.0, Some(100.0), "par", false));
        assert!(condition("0 fnt").unwrap().fainted);
        assert!(condition("").is_none() && condition("x/3").is_none());
        assert_eq!(hp("0 fnt"), Some(Hp { now: 0.0, max: None }));
        assert_eq!(hp("07/10"), Some(Hp { now: 7.0, max: Some(10.0) }));
        assert_eq!(hp("[from] x"), None);
    }

    #[test]
    fn numbers() {
        assert!(number("x").is_nan());
        assert_eq!((number(""), number(" 3 "), count("x"), count("2")), (0.0, 3.0, 0, 2));
    }
}
