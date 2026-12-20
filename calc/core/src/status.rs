//! The reviewed statuses of handler-table rows that are not ported (calc/data/handler-status.json, compiled in
//! at build time): 'not_computed' with its cause [C12], or 'not_affecting' with its reason (3.1c).

#[derive(Clone, Copy, Debug, PartialEq, Eq)]
pub struct ReviewedStatus {
    pub kind: &'static str,
    pub id: &'static str,
    /// 'not_computed' | 'not_affecting'
    pub status: &'static str,
    /// the cause (not computed) or the reason (not affecting)
    pub text: &'static str,
}

include!(concat!(env!("OUT_DIR"), "/status_gen.rs"));

/// The cause a row is 'not computed', if it is.
pub fn not_computed_cause(kind: &str, id: &str) -> Option<&'static str> {
    STATUS.iter().find(|s| s.kind == kind && s.id == id && s.status == "not_computed").map(|s| s.text)
}
