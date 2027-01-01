# Velocity analysis and NMO for one CMP gather

[中文](velocity.md) · [Back to the manual](../README.en.md)

## Check the synthetic example

Choose 剖面处理 → 速度谱拾取 on the welcome screen. The gather has 41 traces with 841 samples each, a 2 ms sample interval, and full offsets from 40 to 1640 m in 40 m steps. The orange dots mark the three known reflectors.

| Zero-offset time | Reference stacking velocity |
|---:|---:|
| 400 ms | 1600 m/s |
| 840 ms | 2200 m/s |
| 1240 ms | 2800 m/s |

Compare the input gather with the corrected events across live traces. Choose 叠加道 to view the average stack. Click 调整速度 to reveal the spectrum and the three reference picks. Click 清空 and Shift+click near each bright peak. 恢复示例点 restores the reference picks. Closing the example leaves the workspace unchanged.

## Header suggestions

A pre-sorted CMP can span several field records. When each has one trace, the nonzero CDP number is shared and the source–receiver midpoints agree, check the offsets and delay proposed in display order. Inconsistent start times require review.

Integer offsets can be rounded. If horizontal distances from length coordinates differ, use 改用坐标距离 to inspect the alternative. The sign comes from the recorded offset. Confirm the units and coordinate quality before applying.

## Supply your own data

1. Sort traces by common midpoint and verify the trace order. A two-dimensional trace × time array can use the receiver and time dimensions. A third dimension may index individual CMPs. Choose one gather before opening the tool. SeisView does not sort shot records into CMP gathers.
2. Search for NMO with Ctrl+K or choose 变换域分析 → 速度谱与动校正. The tool uses the local slice, including reference A on the difference page. A time slice switches to a section with a time axis. Check the displayed dataset and index. Click 返回原分析 to restore the original method, slice and selection.
3. Inspect the input on the left. Check the sample interval and nonnegative first sample time in milliseconds. Click 修改 to edit these or the inclusive, zero-based trace range.
4. Enter **full source–receiver offsets** in metres. Signed offsets are accepted. For regular sampling, enter the offset at original trace 0 and the increment per trace, which can be negative. The origin remains trace 0 when you select a subset. For irregular spacing, paste the full list or the selected range in original order, separated by spaces, commas, tabs or newlines.
5. For SEG-Y and SU slices along the shot axis, the tool tries to read full offsets in display order and a common recording delay. SEG-Y offsets marked as feet are converted to metres. Check the units and CMP membership yourself. If you lack geometry, click 用示例体验 to try a separate synthetic gather.
6. Click 确认 CMP 并试算. The initial scan uses the strongest valid semblance cell for a constant-velocity preview. Check whether the corresponding event flattens. Other events may still curve. Gray areas are missing or muted.
7. Click 调整速度 for the middle spectrum. Click a different peak or type a time and velocity to update the same preview. Click 确认拾取 to commit the first pick. Click further peaks to add picks. Alternatively, click 取消试算 to start picking manually. During a trial only the spectrum NPZ is available. It excludes the trial correction.
8. Expand 扫描参数 to change the velocity range, step, semblance window and moveout limit. The scan steps up to the last velocity at or below the upper bound. Changes trigger a background scan. Export waits for the current result.

Long scans show the number of completed velocity columns and a progress bar. Click 停止扫描 to stop and keep the geometry and picks. Click 重新扫描 to restart at the first column or change a parameter to start a new scan.

## Pick and inspect

- Hover over the middle panel to read semblance, zero-offset time, velocity and live fold. The dashed curve on the left shows the predicted arrival. The three views share their vertical zoom range. Input and corrected gathers share their horizontal trace range.
- Click to pick a grid cell. Shift+click searches at most three velocity bins on either side at the same time and snaps to the highest valid semblance. Right-click a pick to remove it. For a numerical pick, enter t₀ and velocity and click 添加 / 更新. An existing time updates its velocity. A new time adds a pick.
- Use Ctrl+Z and Ctrl+Y for undo and redo. One pick defines a constant velocity. Multiple picks interpolate linearly in zero-offset time and hold the endpoint velocities outside the picked interval. Changing confirmed gather geometry clears picks and undo history.
- Each main window keeps the last eight confirmed gathers in memory, with geometry, scan settings and committed picks keyed by source, slice orientation, position and sampling. Export CSV for use in a later session.

## Conventions and limits

For a PP reflection, the predicted time is `t = √(t₀² + (x/v)²)`, with full offset x and stacking velocity v. If the acquisition table uses half-offset h, supply x = 2h. See [Stanford SEP on the half-offset convention](https://sepwww.stanford.edu/data/media/public/docs/sep129/rgunther1.pdf#page=2).

Linear interpolation samples the input along each curve. The centred window has an odd number of samples. A zero-width window uses only the centre. With amplitude a and instantaneous live fold n, the score is `Σtime(Σtraces a)² / Σtime(n × Σtraces a²)`. At least three and at least one quarter of the selected traces must be live at the centre. Times below that threshold also drop out of the sums. Energy-free and unsupported cells are blank. See [TU Delft on semblance](https://ocw.tudelft.nl/wp-content/uploads/Intro_reflection_seismics_Chapter_5._Processing_of_Seismic_Reflection_Data.pdf#page=16).

The default 40% limit rejects `t > 1.4 × t₀`. Out-of-range times, missing data and folded portions of the NMO mapping are muted. The stack averages only live samples without AGC or amplitude compensation. These are stacking velocities. Dips and velocity variations matter for subsurface interpretation. See [SEG on velocity analysis](https://wiki.seg.org/wiki/Dictionary%3AVelocity_analysis/en).

Use at least three traces, eight samples per trace and more than one absolute offset. Limits are two million input samples, six million scan cells, 601 velocities and 2001 window samples.

## Result files

| File | Contents |
|---|---|
| CSV | Header `time_ms,velocity_m_s`. Times are in milliseconds, velocities in m/s. Import requires unique times and velocities within the actual scan grid. |
| NPZ | Available before picking. `time_s`, `trace_index`, `full_offset_m` and `scan_velocity_m_s` describe the axes. `semblance` and `scan_fold` are time × velocity arrays. |
| NPZ after correction | Also includes `pick_time_s`, `pick_velocity_m_s`, `nmo_velocity_m_s`, `nmo` (time × trace), `nmo_fold` and `stack`. Missing or muted amplitudes are NaN. NPZ times use seconds. |
| PNG | A white three-panel figure showing the input gather, picked spectrum and either the corrected gather or the average stack. |

The original data remain unchanged. Retain the input file, axis assignments and geometry to reproduce the analysis.
