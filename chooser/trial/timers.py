"""Adds clocks to a throwaway copy of the chooser. python timers.py <repo copy>"""
import re, sys
from pathlib import Path
r = Path(sys.argv[1]) / "chooser/src"
m = (r / "math.rs").read_text()
m += '''
pub static CLOCK: [std::sync::atomic::AtomicU64; 6] = [const { std::sync::atomic::AtomicU64::new(0) }; 6];
pub struct Lap(usize, std::time::Instant);
pub fn lap(i: usize) -> Lap { Lap(i, std::time::Instant::now()) }
impl Drop for Lap { fn drop(&mut self) { CLOCK[self.0].fetch_add(self.1.elapsed().as_nanos() as u64, std::sync::atomic::Ordering::Relaxed); } }
'''
def into(src, sig, i):
    assert src.count(sig) == 1, sig
    j = src.index("{\n", src.index(sig)) + 2
    return src[:j] + f"    let _lap = lap({i});\n" + src[j:]
for sig, i in (("pub fn gemm(", 1), ("pub fn gelu(", 2), ("pub fn layer_norm(", 3), ("pub fn layer_norm_in_place(", 3)):
    m = into(m, sig, i)
(r / "math.rs").write_text(m)
d = (r / "model.rs").read_text()
a = "for (qkv, out) in b[..rows * 3 * D].chunks_exact(TOK * 3 * D)"
assert d.count(a) == 1
d = d.replace(a, "let l4 = lap(4);\n        " + a).replace("        self.proj.add_to(rows, a, z);", "        drop(l4);\n        self.proj.add_to(rows, a, z);")
d = d.replace("            half.run(", "            let _l5 = lap(5);\n            half.run(")
assert "drop(l4)" in d and "lap(5)" in d
(r / "model.rs").write_text(d)
l = (r / "lib.rs").read_text()
l = l.replace("const CHUNK: usize = 64;", "").replace("        let m = &*m;\n", "        let m = &*m;\n        let _lap = math::lap(0);\n        #[allow(non_snake_case)] let CHUNK: usize = std::env::var(\"CHUNK\").map_or(64, |x| x.parse().unwrap());\n")
l += '''
/// # Safety
/// room for 6
#[no_mangle]
pub unsafe extern "C" fn chooser_clock(out: *mut u64) {
    for i in 0..6 { *out.add(i) = math::CLOCK[i].swap(0, Ordering::Relaxed); }
}
'''
(r / "lib.rs").write_text(l)
