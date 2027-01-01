"""Adam with its two moments in two flat tensors: the learner's optimiser with few GPU kernels (ppo5.FLAT_ADAM).

    FlatAdam(params, lr)    a torch.optim.Adam(params, lr=lr, foreach=True) whose steps give the same numbers, bit for bit
                            (on the Mac's GPU and x86; an M1's own processor rounds a tensor's end differently: last bits)
        .step()             Adam's step on the flat tensors, or Adam's own when flat_grad() is None
        .flat_grad()        the gradients as one new flat tensor; None when the step cannot be a flat one
        .step_flat(grad)    the step from that tensor (which the caller may have scaled: the gradient clip)
        .fallbacks          {reason: how many steps were Adam's own}; each reason is said once on stderr

Why: on the Mac's GPU PyTorch's grouped kernels run once per parameter (191 of them), eight times a step. Here a step is
one kernel per operation over all 5M numbers, one to gather the gradients, one the weights, and one grouped copy back into
the parameters. The operations are torch.optim.adam._multi_tensor_adam's, in its order.

What others see is plain Adam: state[p] holds "step", "exp_avg" and "exp_avg_sq" (the last two are views of the flat
tensors, so writing into them in place is writing the moments), and state_dict() is that of Adam(foreach=True), with tensors of
their own, so a file never holds a flat tensor once per parameter. Either kind loads the other's state.
"""
from __future__ import annotations

import sys

import torch
from torch.optim.optimizer import _get_scalar_dtype


class FlatAdam(torch.optim.Adam):
    def __init__(self, params, lr):
        super().__init__(params, lr=lr, foreach=True)
        self._flat = None               # (exp_avg, exp_avg_sq) of all parameters, one after the other
        self._views = []                # each parameter's (exp_avg, exp_avg_sq) in them
        self.fallbacks: dict = {}

    def __setstate__(self, state) -> None:              # load_state_dict and copies: the state's tensors are new ones
        super().__setstate__(state)
        self._flat, self._views = None, []
        self.__dict__.setdefault("fallbacks", {})

    def state_dict(self) -> dict:
        d = super().state_dict()
        d["state"] = {i: {k: v.clone() if torch.is_tensor(v) else v for k, v in s.items()} for i, s in d["state"].items()}
        return d

    def _why_not(self) -> str | None:
        """Why the next step cannot be a flat one, or None."""
        g, params = self.param_groups[0], self.param_groups[0]["params"]
        if len(self.param_groups) != 1:
            return "more than one parameter group"
        if (g["weight_decay"] != 0 or any(g.get(k) for k in ("amsgrad", "maximize", "capturable", "differentiable", "fused"))
                or any(torch.is_tensor(x) for x in (g["lr"], *g["betas"]))):
            return "a setting it does not cover"
        if any(p.grad is None for p in params):
            return "a parameter has no gradient"
        p0 = params[0]
        if not p0.is_floating_point() or any(p.dtype != p0.dtype or p.device != p0.device or p.grad.is_sparse
                                             for p in params):
            return "parameters of different kinds"
        steps = {float(self.state[p]["step"]) if self.state.get(p) else 0.0 for p in params}
        return "the parameters' step counts differ" if len(steps) > 1 else None

    @torch.no_grad()
    def flat_grad(self) -> torch.Tensor | None:
        if self._why_not() is not None:
            return None
        return torch.cat([p.grad.reshape(-1) for p in self.param_groups[0]["params"]])

    @torch.no_grad()
    def step(self, closure=None):
        if closure is None:
            grad = self.flat_grad()
            if grad is not None:
                return self.step_flat(grad)
            why = self._why_not()
        else:
            why = "a closure"
        self.fallbacks[why] = self.fallbacks.get(why, 0) + 1
        if self.fallbacks[why] == 1:
            print(f"FlatAdam: {why}: Adam's own step instead (the same numbers, slower on the GPU)", file=sys.stderr,
                  flush=True)
        return super().step(closure)

    def _rooms(self, params) -> list[int]:
        """How many numbers of a flat tensor each parameter gets."""
        return [p.numel() for p in params]

    def _bind(self, params) -> None:
        """Makes every parameter's moments views of the flat tensors, with the values they have (zeros when it has none)."""
        if self._flat is None:
            sizes = self._rooms(params)
            self._flat = tuple(torch.zeros(sum(sizes), dtype=params[0].dtype, device=params[0].device) for _ in range(2))
            self._views = [tuple(x[:p.numel()].view(p.shape) for x in pair)
                           for p, *pair in zip(params, *(f.split(sizes) for f in self._flat))]
        for p, views in zip(params, self._views):
            st = self.state[p]
            if not st:
                st["step"] = torch.tensor(0.0, dtype=_get_scalar_dtype())
            for k, view in zip(("exp_avg", "exp_avg_sq"), views):
                if k not in st:
                    st[k] = view.zero_()
                elif st[k] is not view:
                    st[k] = view.copy_(st[k])

    def _begin(self, params) -> float:
        """Binds the state and counts the step -> its number."""
        self._bind(params)
        steps = [self.state[p]["step"] for p in params]
        torch._foreach_add_(steps, torch.tensor(1.0, device="cpu"), alpha=1.0)
        return float(steps[0])

    @torch.no_grad()
    def step_flat(self, grad: torch.Tensor) -> None:
        g = self.param_groups[0]
        params = g["params"]
        step, (beta1, beta2), (m, v) = self._begin(params), g["betas"], self._flat
        m.lerp_(grad, 1 - beta1)
        v.mul_(beta2)
        v.addcmul_(grad, grad, value=1 - beta2)
        denom = v.sqrt()
        denom.div_((1 - beta2 ** step) ** 0.5)
        denom.add_(g["eps"])
        w = torch.cat([p.reshape(-1) for p in params])
        w.addcdiv_(m, denom, value=(g["lr"] / (1 - beta1 ** step)) * -1)
        torch._foreach_copy_(params, [x.view(p.shape) for x, p in zip(w.split([p.numel() for p in params]), params)])


__all__ = ["FlatAdam"]
