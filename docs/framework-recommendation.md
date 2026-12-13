# Framework and model size: PyTorch, ~5M parameters

**Decided by the user on 2026-12-13**, after a PyTorch vs MLX benchmark on this machine. This settles B6 (PyTorch or MLX) in [decisions-needed.md](decisions-needed.md) and picks the ~5M end of the agreed ~5–10M model size.

## What we use

| Setting | Choice |
|---|---|
| Framework | **PyTorch**, on the Mac's GPU (the MPS backend) |
| Model | **~5M parameters**: transformer with d_model 320, 4 layers, 5 heads (5,061,249 params in the benchmark model) |
| Training precision | fp16 mixed precision (`torch.autocast`) + `torch.compile` |
| Inference precision | fp32 or fp16 (about the same speed). Not bf16: the M1 has no native bf16 and it ran ~30% slower. |
| Inference batch | ~256–512 positions per model call (that many games in flight) |
| PPO minibatch | 512–1024. Avoid 4096: slower, and runs out of memory at larger sizes. |

## Why

**Training, not the simulator, is the bottleneck.** Each decision costs one forward pass in self-play, plus one training pass per PPO epoch. Training is ~4–6× more expensive per sample than inference, so the GPU sets the pace, and every size reduction buys more games per hour. Estimated sustained self-play rate (not measured end to end):

| Model | Decisions/sec, 2 PPO epochs | When the Mac is hot |
|---|---|---|
| ~2M | ~1,500 | ~900 |
| **~5M** | **~850** | **~500** |
| ~10M | ~350 | ~200 |

All three are far below the simulator's expected 3,000–5,000 decisions/sec.

**Why 5M over 10M:** about 2.4× the games per hour, plenty of memory headroom, and still inside the agreed size range. Move to 10M only if 5M clearly plateaus.

**Why PyTorch over MLX:** the two are close, and PyTorch wins on safety and flexibility rather than raw speed.

- **Training speed:** PyTorch's fp16 + compile is within 5–25% of MLX's fastest setup (inside this benchmark's noise). At 5M with batch 2048: ~1.9k vs ~2.0k samples/sec.
- **Numerical safety:** PyTorch keeps a full-precision copy of the weights during fp16 training. MLX's speed comes from running *everything* in fp16, which can be unstable and is untested on real training.
- **fp32 fallback:** PyTorch is ~1.6× faster for 10M training and uses less memory.
- **CPU fallback:** PyTorch on the CPU is 1.7–3× faster than MLX on the CPU.
- **Ecosystem:** more mature tools and RL code to borrow.
- **Against PyTorch:** it is ~1.5× slower per call at very small batches (~5.5 ms vs ~3.5 ms at batch 1). That doesn't matter for batched self-play.

**Inference at 5M** (positions/sec, batch 256–1024): PyTorch 7.1–8.2k, MLX 6.4–8.6k. Either is comfortably above what the simulator produces.

## Caveats

- **Heat matters more than the framework.** The fanless MacBook Air lost ~40% of its speed over the ~2-hour run, and it ran on battery. Treat all numbers as ±20%; long runs will sit near the "hot" column.
- **Not yet measured:** the model and the Node simulator running at the same time. Phase 0's combined-load test covers that.
- **Policy head:** the benchmark used a 2×64 per-slot policy head. The joint action head (A5) is bigger but adds well under 2% compute.
- **Revisit MLX** only if training speed becomes the limit *and* a short test shows its pure-fp16 training is stable.

Full tables, scripts and raw results: `bench/framework/` (local, not committed). Python 3.15.2, torch 2.15.0, mlx 0.32.5, macOS 27.2.1, M1 with a 7-core GPU, 16 GB.
