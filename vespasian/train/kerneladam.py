"""The gradient clip and Adam's step as three GPU kernels of our own (ppo5.ADAM_KERNEL; decisions.md "The clip and Adam's step as
three GPU kernels").

    KernelAdam(params, lr)      a FlatAdam whose weights lie in one flat tensor too: from the first step on, every parameter's
                                .data is a window on it
        .flat_grad()            as FlatAdam's, with room between some parameters
        .step_flat(grad, max_norm, scale)   the clip (ppo5._clip_scale's rule; grad itself is not changed) and the step
                                -> the gradient's norm

The same rule, settings, and order of operations as FlatAdam's, but the norm is added up in another order, so the results agree to
rounding, not to the bit (tests/phase5/test_kerneladam5.py). States and files are FlatAdam's: either loads the other's.

Only for the Mac's GPU. What is saved there: FlatAdam takes a norm of each of the 191 parameters, gathers their weights, and copies
them back, a small GPU job each. The gradients are still gathered from where the backward pass leaves them, about 200 copies in one call.
"""
from __future__ import annotations

import math
from functools import lru_cache

import torch

from vespasian.train.flatadam import FlatAdam

CHUNK = 1024                    # numbers whose squares one thread of sumsq adds up; the flat tensors are a multiple of it long

# clip[0]: the gradient's norm, clip[1]: what each of its numbers is multiplied by.
# torch.mps.compile_shader compiles with Metal's safe maths, which clip's compensated sum needs (PYTORCH_MPS_FAST_MATH would undo it).
SOURCE = f"#define CHUNK {CHUNK}\n" + r"""
#include <metal_stdlib>
using namespace metal;

kernel void sumsq(device const float4* g [[buffer(0)]], device float* part [[buffer(1)]], uint i [[thread_position_in_grid]]) {
    device const float4* p = g + i * (CHUNK / 4);
    float4 s = 0, t = 0;
    for (uint c = 0; c < CHUNK / 4; c += 2) {
        s += p[c] * p[c];
        t += p[c + 1] * p[c + 1];
    }
    s += t;
    part[i] = (s.x + s.y) + (s.z + s.w);
}

// One thread. It adds up with compensation (Kahan): 4,898 sums one after the other would lose digits
kernel void clip(device const float* part [[buffer(0)]], device float* out [[buffer(1)]], constant long& parts [[buffer(2)]],
                 constant float& max_norm [[buffer(3)]], constant float& scale [[buffer(4)]], uint i [[thread_position_in_grid]]) {
    float sum = 0, lost = 0;
    for (uint c = 0; c < uint(parts); c++) {
        const float y = part[c] - lost;
        const float t = sum + y;
        lost = (t - sum) - y;
        sum = t;
    }
    const float total = sqrt(sum) / scale, factor = max_norm / (total + 1e-6f);
    out[0] = total;
    out[1] = (factor > 1.0f ? 1.0f : factor) / scale;       // (not min(): that would make 1 of a norm that is not a number)
}

// k: beta2, 1 - beta1, 1 - beta2, sqrt(1 - beta2^t), eps, -lr / (1 - beta1^t)
kernel void adam(device float4* w [[buffer(0)]], device float4* m [[buffer(1)]], device float4* v [[buffer(2)]],
                 device const float4* g [[buffer(3)]], device const float* clip [[buffer(4)]], constant float* k [[buffer(5)]],
                 uint i [[thread_position_in_grid]]) {
    const float4 e = g[i] * clip[1];
    const float4 a = m[i] + k[1] * (e - m[i]);
    const float4 b = v[i] * k[0] + (k[2] * e) * e;
    m[i] = a;
    v[i] = b;
    w[i] += k[5] * (a / (sqrt(b) / k[3] + k[4]));
}
"""


@lru_cache(maxsize=1)
def _lib():
    return torch.mps.compile_shader(SOURCE)


class KernelAdam(FlatAdam):
    def __init__(self, params, lr):
        super().__init__(params, lr)
        self._weights = self._zeros = None      # all parameters' weights, laid out as the moments are; what fills the gaps

    def __setstate__(self, state) -> None:
        super().__setstate__(state)
        self._weights = self._zeros = None

    def _rooms(self, params) -> list[int]:
        """Every parameter starts at a multiple of four numbers: these kernels and model5/metal.py's read four at a time."""
        rooms = [-(-p.numel() // 4) * 4 for p in params]
        rooms[-1] += -sum(rooms) % CHUNK
        return rooms

    def _bind(self, params) -> None:
        super()._bind(params)
        if self._weights is None:
            self._weights = torch.empty_like(self._flat[0])
        at = self._weights.data_ptr()
        for p, room in zip(params, self._rooms(params)):
            if p.data_ptr() != at:              # the first step, or somebody gave the parameter another tensor
                start = (at - self._weights.data_ptr()) // p.element_size()
                p.data = self._weights[start:start + p.numel()].view(p.shape).copy_(p)
            at += room * p.element_size()

    @torch.no_grad()
    def flat_grad(self) -> torch.Tensor | None:
        if self._why_not() is not None:
            return None
        params = self.param_groups[0]["params"]
        if self._zeros is None:
            self._zeros = params[0].new_zeros(CHUNK)
        pieces = []
        for p, room in zip(params, self._rooms(params)):
            pieces.append(p.grad.reshape(-1))
            if room > p.numel():
                pieces.append(self._zeros[:room - p.numel()])
        return torch.cat(pieces)

    @torch.no_grad()
    def step_flat(self, grad: torch.Tensor, max_norm: float = math.inf, scale: float = 1.0) -> torch.Tensor:
        g, parts = self.param_groups[0], grad.numel() // CHUNK
        step, (beta1, beta2), (m, v) = self._begin(g["params"]), g["betas"], self._flat
        part, clip = grad.new_empty(parts), grad.new_empty(2)
        lib = _lib()
        lib.sumsq(grad, part, threads=parts)
        lib.clip(part, clip, parts, float(max_norm), float(scale), threads=1)
        k = [beta2, 1 - beta1, 1 - beta2, (1 - beta2 ** step) ** 0.5, g["eps"], (g["lr"] / (1 - beta1 ** step)) * -1]
        lib.adam(self._weights, m, v, grad, clip, k, threads=grad.numel() // 4)
        torch.autograd.graph.increment_version(g["params"])  # (torch does not see what a kernel writes: net.KEEP_TABLES, autograd)
        return clip[0]


__all__ = ["KernelAdam", "SOURCE"]
