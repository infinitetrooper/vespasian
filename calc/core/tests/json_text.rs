//! U12: the binding's result text (`json_text`, written through serde_json's writer) is the same text as before
//! (`Value`'s `Display`, what `to_string()` gave).
use serde_json::json;

#[test]
fn json_text_is_the_display_text() {
    let cases = [
        json!({"hidden": {"side": "p2", "index": 3, "role": "target"}, "range": {"min": 12, "max": 48},
               "buckets": [{"stats": [1, 2, 3, 4, 5, 6], "values": {"rolls": [1, 2], "x": null, "f": 0.5}}]}),
        json!([1.5, -0.0, 1e300, 2.2250738585072014e-308, -7, true, false, null]),
        json!("quote \" backslash \\ newline \n tab \t unicode \u{e9} \u{1F600} control \u{1}"),
        json!({}),
        json!([]),
    ];
    for v in cases.iter() {
        assert_eq!(vespasian_calc::json_text(v), v.to_string());
    }
}
