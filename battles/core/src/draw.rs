//! Draws a choice from the model's scores: vespasian/model/sampling.py's `full_probs`, `trimmed` and `choose`, one row at a time.

use crate::record::Numbers;

/// The choice for a uniform `u` in [0, 1), with the log chance and entropy of the full distribution (as the learner needs them). `trim`: only
/// options at least that share of the favourite's chance can be drawn. None when a score isn't finite.
pub fn draw(scores: &[f32], value: f32, u: f64, trim: Option<f64>, chances: &mut Vec<f64>) -> Option<(usize, Numbers)> {
    if scores.is_empty() || !value.is_finite() || scores.iter().any(|x| !x.is_finite()) {
        return None;
    }
    let top = f64::from(scores.iter().copied().fold(f32::NEG_INFINITY, f32::max));
    chances.clear();
    chances.extend(scores.iter().map(|x| (f64::from(*x) - top).exp()));
    let sum: f64 = chances.iter().sum();
    chances.iter_mut().for_each(|p| *p /= sum);
    let entropy = -chances.iter().filter(|p| **p > 0.0).map(|p| p * p.ln()).sum::<f64>();
    let inverse = trim.map(|t| 1.0 / t);
    let most = chances.iter().copied().fold(0.0, f64::max);
    let stays = |p: f64| p > 0.0 && inverse.is_none_or(|i| p * i >= most);
    let whole: f64 = chances.iter().copied().filter(|p| stays(*p)).sum();
    let (mut left, mut choice) = (u * whole, 0);
    for (i, p) in chances.iter().copied().enumerate().filter(|(_, p)| stays(*p)) {
        choice = i;
        if left < p {
            break;
        }
        left -= p;
    }
    Some((choice, Numbers { logp: chances[choice].ln(), value: f64::from(value), entropy }))
}
