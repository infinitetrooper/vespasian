'use strict';
// How a caller of the calculator picks its load mode, and the only JavaScript that reads VESPASIAN_CALC_VERIFY
// (development only; docs/v2-plan.md 1.12; the Python side is vespasian/calc/mode.py). With the variable at '1' a
// calculator build that calc/manifest.json does not name yet can be tried: callers load it in 'verify' mode. Any other
// value changes nothing here. A real run refuses to start while the variable is set (vespasian/ops/run.py,
// vespasian/verify/__main__.py, showdown-live/showdown_live/run.py). binding.load does not read it: asked for 'production', it
// always checks the manifest.
//
//   switchOn() -> boolean
//   calcMode() -> 'verify' with the switch; else 'production' once calc/manifest.json exists, 'verify' until then
//   asked(mode) -> 'verify' with the switch; else `mode`   (for a caller that was told a mode)

const fs = require('node:fs');
const manifest = require('./manifest');

const SWITCH = 'VESPASIAN_CALC_VERIFY';

const switchOn = () => process.env[SWITCH] === '1';
const asked = mode => (switchOn() ? 'verify' : mode);
const calcMode = () => asked(fs.existsSync(manifest.MANIFEST_PATH) ? 'production' : 'verify');

module.exports = {switchOn, calcMode, asked};
