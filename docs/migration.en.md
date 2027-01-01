# Two-dimensional zero-offset migration

[中文](migration.md) · [User guide](../README.en.md)

## Start with a multi-shot survey

Open 属性与测量 → 零偏移距剖面. Each column on the right represents one coincident trace per shot. Click a column to inspect its source. You can export the assembled section here.

For constant-velocity migration, click 用此剖面成像. Verify the preview of the extracted section and confirm shot spacing. The input requires at least eight shots and 16 samples per shot, up to one million samples overall. Resolve gaps, invalid samples and recording delays first. The tool will never substitute a single shot for the extracted section.

## Check the built-in example

With the workspace empty, press Ctrl+K, type Stolt and press Ctrl+Enter. The example has 201 traces at 8 m spacing, 601 samples at 2 ms, three point diffractors and a horizontal reflection at 940 ms. The medium velocity is 2000 m/s.

| Distance | Two-way time t₀ | Equivalent depth |
|---:|---:|---:|
| 400 m | 320 ms | 320 m |
| 800 m | 680 ms | 680 m |
| 1200 m | 460 ms | 460 m |

Click 下一定位点 to cycle through the points and 包络 to see the envelope peaks. Set the speed to 1600 m/s to see the focus deteriorate and the predicted arrival shift away from the input event. Click 恢复 2000 m/s to restore the known speed.

## Input and operation

Use one regularly spaced zero-offset line or a post-stack section that approximates zero offset. The first sample must be at 0 ms. Shot gathers need preprocessing. Load a trace-by-time array or select a slice and search for Stolt. The analysis window supplies the entire current reference section and leaves the gate untouched. A time slice switches to a section with a time axis. Check the title for the data source and slice.

Confirm the sample interval in ms, the spacing between **image points** in m and the full constant medium velocity in integer m/s. Verify any prefilled spacing against the post-stack geometry. Distance increases from zero at the first trace. Move over the right image to preview an arrival, click to pin it or right-click to clear. Both views share the same zoom and pan. The left view always shows raw amplitude in two-way time. Changing the sample or trace spacing clears the pin.

## Calculation and limits

The [Stolt mapping](https://sepwww.stanford.edu/sep/prof/toc_html/iei/omk/paper_html/node11.html) uses half the medium velocity in the [exploding reflector model](https://sep.stanford.edu/data/media/public/docs/sep79/intime1/paper_html/node1.html). For full medium velocity v and two-way time t₀ the equivalent depth is v t₀ / 2. See also the [SEG overview](https://wiki.seg.org/wiki/Stolt_migration).

- A half-cosine taper covers 5% of traces at each end by default. The count is rounded to the nearest integer. FFT sizes are at least four times the original duration and twice the line length.
- At output frequency f₀ ≥ 0 and horizontal wavenumber kₓ in cycles/m, sample the spectrum at f = √(f₀² + (v kₓ/2)²) and multiply by f₀/f. Preserve joint DC and set out-of-band values to zero. Interpolate the phase-centred complex spectrum with four-point Lagrange interpolation, linear in the two end intervals. Crop to the input extent after inversion.
- The envelope is the magnitude of the analytic signal along time. Signed peaks may shift with wavelet phase and aperture. Each view reports its own peak scale. For a pin at (x₀, t₀) the predicted arrival follows t(x) = √(t₀² + [2(x−x₀)/v]²). Velocity changes preserve t₀.
- The implementation assumes 2D constant velocity. Lateral changes, multipathing, topography and irregular sampling require further processing. Finite aperture, edge effects and spatial aliasing can cause artifacts. Use amplitudes for relative interpretation. True-amplitude compensation is outside the model. Supply finite real values on at least 8 traces with 16 samples each, up to one million values per section.

## Export

NPZ contains signed `migrated` amplitudes and `envelope` in time-by-trace order. Coordinates are `time_s`, `depth_m` and `distance_m`. Metadata includes source, method, `dt_s`, `dx_m`, `velocity_m_s`, `taper_percent`, `taper_traces` and `padded_shape` (time, space). A pin adds `pick_distance_m`, `pick_time_s` and `pick_depth_m`.

PNG shows the complete input, the selected amplitude or envelope in time or depth, independent colour scales, parameters and the pinned location. Temporary hover positions are excluded.
