# Shearlets and directional decomposition

[中文](shearlet.md) · [User guide](../README.en.md)

## Separate three crossing events

Choose 剖面处理 → 剪切波变换 on the welcome screen or press Ctrl+K, type shearlet and press Ctrl+Enter in an empty workspace. The example has 256 traces and 384 samples per trace. Sample indices increase downwards.

1. The tool opens on the highest coefficient energy. In this example the middle scale at +26.6° corresponds to 0.5 extra samples for each trace to the right.
2. Click 沿线选方向 and draw along an event on the left, or Shift+drag. On release the closest direction is selected, independently of drawing order. Press Esc to cancel.
3. Compare the reconstruction (保留该方向) with the remainder (去掉该方向). Click 方向与尺度 for coefficients and finer control of scale and direction. At the middle scale, events at −26.6°, 0° and +26.6° account for about 30.13%, 20.71% and 42.67% of the total coefficient energy.
4. Press ← or → to cycle through directions. Each scale remembers its last selection. Click 最强分量 to return to the highest energy across all scales. Closing the controls switches the coefficient view back to reconstruction.
5. The views share pan, zoom and cursor readings. Each uses its own peak colour limit by default. Select 统一色标 for a common symmetric range. Display limits leave the numerical values unchanged.

## Interpreting the result

Each glyph shows the tangent to an event. A trace step and a sample step have equal length in the index plane. Positive angles point down and to the right. Horizontal is 0° and vertical is −90°. Zoom and screen aspect ratio do not affect the selection. For sample interval Δt, trace spacing Δx and slope s samples per trace, the time gradient is s Δt / Δx. Geological dip requires additional geometry, velocity and imaging information.

There are 4, 8 and 16 bands on the three directional scales plus one low-pass channel. A bar is scaled to the highest energy at that scale. The numerical percentage is the squared norm of that band's coefficients divided by the squared norm of the input. The fractions for all 29 channels sum to one up to rounding.

- **系数** shows the full-resolution coefficients obtained by applying the analysis window once.
- **重构** shows the band's contribution to reconstruction, after applying the synthesis window. The sum of all contributions recovers the input up to rounding.
- **剩余** subtracts that contribution from the input. Nearby directions and scales overlap. Interpret leakage, edge stripes and weak oscillations with care.

## Input

Choose 变换域分析 → 剪切波变换 or search for shearlet. The tool uses the complete current reference time section with zero-based indices. Check the section number when launching from a time slice. Switch sources and slices here and use 返回原分析 to restore your previous selection. Provide finite real samples on at least 16 traces with 16 samples each, up to one million values. The boundary is periodic. Discontinuities at the ends may cause artifacts.

## Numerical convention

The design follows the cone-adapted frequency decomposition and tight-frame approach in Häuser and Steidl's [Fast Finite Shearlet Transform](https://arxiv.org/abs/1202.1773). SeisView uses its own smooth windows and channel ordering.

- Use a Cartesian FFT grid with no downsampling. Let fₜ and fₓ be frequencies in cycles/sample and cycles/trace. Set r = max(|fₜ|, |fₓ|) and H(u) = sin²[π u² (3−2u) / 2] with u clipped to [0, 1].
- Define A = H(128r−1), B = H(32r−1) and C = H(8r−1). The radial power responses from low pass to fine are 1−A, A−B, B−C and C. The shear step halves for each fourfold increase in radial frequency.
- For |fₜ| ≥ |fₓ| and fₜ ≠ 0 set q = 2−fₓ/fₜ. Elsewhere away from DC set q = fₜ/fₓ. Reduce modulo four and multiply by one quarter of the directional count at that scale. For integer part k and fractional part a, allocate 1−H(a) and H(a) of the radial power to k and its circular successor. On a Nyquist row or column, average the power of mirrored directions for Hermitian symmetry on even grids.
- Each analysis window W is the nonnegative square root of this power response. The windows obey Σ W² = 1 pointwise. Coefficients use W and reconstruction uses W². No thresholding is applied.

## Export

PNG shows the full input and the selected result. NPZ stores `coefficient`, `reconstructed` and `remainder` in sample-by-trace order, plus `sample_index`, `trace_index`, zero-based `band_index` and the selected `analysis_window_rfft`. The arrays `band_levels`, `band_directions`, `angle_deg`, `slope_samples_per_trace` and `energy_fraction` describe all 29 bands. Low-pass slope and angle are NaN. Vertical slope is negative infinity.

To check the saved window, use the original `section` in sample-by-trace order. Convert the input to double precision before the Fourier transform to match SeisView's calculation.

```python
import numpy as np

with np.load("result.npz", allow_pickle=False) as result:
    section = np.asarray(section, dtype=np.float64)
    f = np.fft.rfft2(section)
    w = result["analysis_window_rfft"]
    coeff = np.fft.irfft2(f*w, s=section.shape)
    part = np.fft.irfft2(f*w*w, s=section.shape)
    np.testing.assert_allclose(coeff, result["coefficient"], atol=1e-11)
    np.testing.assert_allclose(part, result["reconstructed"], atol=1e-11)
    np.testing.assert_allclose(part+result["remainder"], section, atol=1e-11)
```
