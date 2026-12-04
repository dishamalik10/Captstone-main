# FASHN VTON 1.5 trial (2026-12-03): parked

**Decision:** keep **CatVTON** for launch. Come back to FASHN VTON 1.5 only after deployment, if there is time; restart the discussion from this file. (ENGINEERING_PLAN decision log: "Try-on model: FASHN VTON 1.5 trial".)

**Model:** https://github.com/fashn-AI/fashn-vton-1.5, commit `7c0f10a` (1 Feb 2026); weights at https://huggingface.co/fashn-ai/fashn-vton-1.5.

## What it is

- **Maskless try-on:** it finds the pose itself (DWPose) and decides what to repaint. CatVTON instead repaints inside a mask we draw from the old clothes, which causes AURA's shape-copying and leftover bugs.
- **Architecture:** 972M-parameter MMDiT in pixel space (no VAE). About 2 GB of weights in bf16; output 576×864. Categories: `tops`, `bottoms`, `one-pieces`. `garment_photo_type` is `model` or `flat-lay`.
- **Licence:** code and weights are Apache-2.0. But the pipeline **always** runs `fashn-human-parser`, which inherits NVIDIA's SegFormer licence (non-commercial), so the whole pipeline is effectively non-commercial, like CatVTON (LQ11).
- **No benchmarks** against CatVTON or others have been published; the paper is "coming soon".

## Running it on the host Mac (16 GB Apple Silicon)

It doesn't run as shipped. Three changes are needed:

1. **Install:** `pyproject.toml` requires `onnxruntime-gpu`, which has no Mac build. Install the dependencies by hand with plain `onnxruntime`, then `pip install --no-deps -e .`.
2. **Apple GPU:** auto-detect picks CUDA or else CPU, never MPS, so pass `device="mps"`. `rope()` uses float64, which MPS lacks; compute it on the CPU instead.
3. **Memory:** upstream builds the model in fp32 on the CPU (~3.9 GB) *and* loads the weights onto the device, which peaks at ~6 GB. On MPS, run it in bf16 and build the model directly on the GPU from a memory-mapped checkpoint.

All three code changes are in [`fashn_vton_mps.patch`](fashn_vton_mps.patch); apply it with `git apply` in a clone at `7c0f10a`. The memory guard used for the runs is [`fashn_trial_guard.py`](fashn_trial_guard.py). It kills the run above 14 GB of RAM in use, on any memory-pressure warning, on more than 2 GB of swap growth, or on a thermal warning.

## Results

**Inputs:** the owner's full-body photo (standing, hands in pockets, busy backdrop) and four wardrobe items. 30 steps, seed 42, `flat-lay`. The photos and renders were deleted after the trial.

| Garment (input photo) | Result |
|---|---|
| Brown corduroy trousers (clean cut-out) | **Good.** The black trousers were fully replaced down to the shoes, with no leftovers at the ankles or hands, and a believable fit. The colour drifted (bright mustard instead of dark beige), the corduroy texture was lost, and the belt disappeared |
| White shirt (clean cut-out) | **Good.** The blue shirt was fully replaced, with no blue beside the hidden hands; collar, buttons and pocket were natural. It came out cream rather than white |
| Grey printed tee (flat on a patterned bedsheet) | **Failed.** The bedsheet pattern became part of the garment: a long-sleeved, high-necked top printed with the sheet. The tee's own print was lost |
| Striped shirt (flat on a bedsheet) | Not finished (stopped by the owner) |

- **Memory:** about 11.4 GB system-wide with the API running (the Mac sits at ~6–7 GB without it). Pressure stayed normal, there were no thermal warnings, and the process RSS was ~2.4 GB (the GPU's share isn't in RSS).
- **Speed:** about **8–10 minutes per garment** on MPS in bf16, including the first load. At that speed a public site queues badly. The first sampling step took ~1 s, so something later (CPU fallbacks? bf16 on MPS?) is slow; this hasn't been investigated.
- **Every render:** the whole image is regenerated, so background text (logos) gets slightly garbled.
- **CatVTON on the same inputs:** not measured; the owner stopped it to focus on FASHN.

## Verdict and what to try when we come back

**Not good to go for launch:** it's too slow, and it breaks on garment photos with busy backgrounds. Its quality on clean garments is clearly better than AURA's CatVTON on the hard cases (hidden hands, leftovers).

Next steps, in order:

1. **Speed:**
   - profile a render on MPS to find which ops fall back to the CPU;
   - try 20 steps (the README's "fast" setting);
   - try fp16 instead of bf16.

   Target: 3 minutes or less per garment.
2. **Inputs:** give FASHN AURA's ISNet cut-outs (`tryon_service.cut_garments`) instead of the raw photos, then re-test the tee and the striped shirt.
3. **Output:** paste only the person's region back onto the original photo, so the background stays untouched.
4. **Blind comparison** with CatVTON on the same 4–6 cases (see `learning/` lesson 1 and the checklist), judged by 2–3 people.
5. Only then, a plan to put it in `tryon_worker` (still one model in the worker process; same queue).

**Teaching material:** the `learning/` folder at the repo root (ignored by git on the owner's Mac) has lesson 1 ("Masked vs maskless try-on") and a try-on model checklist.
