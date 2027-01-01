# SeisView

[中文](README.md) | English

SeisView is a desktop visualization and conversion tool for seismic data. It provides linked 3D volume, 2D slice and single-trace waveform views, multi-dataset comparison, and export of publication-ready figures and data files.

![Side-by-side comparison](assets/workspace-compare.png)

## Find a tool

Press **Ctrl+K** in the main or analysis window and search by Chinese name, abbreviation or shortcut. Try “Morlet 对比”, “相位对比”, “NMO” or “SSIM”. Use ↑ and ↓ to select, Enter to open and Esc to return. In the search field, **Ctrl+Tab** changes the category and **Ctrl+D** toggles a bookmark. Favorites and recent tools store command IDs only.

Press **F1** to see the offline guide for the current method, including its specific A/B mode. In the tool list, toggle 指南 with F1 and use ↑ or ↓ to review each tool's inputs, controls and interpretation tips. F1 is also available in the velocity, migration and shearlet windows, including during geometry setup. In-app notes are in Chinese.

With no data open, choose an analysis tool and click 用示例体验 or press **Ctrl+Enter**. The first group of examples covers a single volume, a twofold amplitude gain and a delay of three samples (6 ms) with zero fill. Choose 剖面处理 on the welcome screen to explore [CMP velocity and NMO](docs/velocity.en.md), [zero-offset migration](docs/migration.en.md) and [shearlets](docs/shearlet.en.md).

With focus on a main plot, Space toggles playback and **Page Up / Page Down** step through slices. When the track has keyboard focus, ← and → step through slices and Home and End jump to the first and last slices. On short displays the spectrum readout spans both plots.

## Four-way comparison

Open or drop up to four compatible datasets. With one dataset open, click ＋ 添加对比数据 below the filename to add another. Comparison controls appear when the second dataset loads. Single traces join the waveform comparison without occupying a section cell.

With index synchronization enabled, hover over a section to read raw amplitudes from matching grids and slices in the status bar. With two matches, the status bar also shows the second value minus the first. AGC, display clipping and decimation leave these values unchanged.

The 对比 panel has two independent options. Both are off by default and saved with the workspace.

- **鼠标位置联动** marks the corresponding sample on other visible sections with a hollow circle. This also works with independent navigation when the grid, orientation and slice index match. Hovering preserves the active dataset, trace and zoom.
- **高亮当前剖面** adds a colored outline and header tint to the active section. The dataset list identifies the active source even when all sections have matching borders.

Hover over a sample and press **Ctrl+C** to copy zero-based shot, receiver and time indices, raw amplitudes and the difference when available. The tab-separated table retains full precision and leaves missing values blank. With both synchronization and mouse linking off, only the hovered dataset is copied. Text fields keep their own copy shortcut.

The three view switches stay in the upper-right toolbar. The 3D switch stays dimmed when only 2D sections are open. Loading a volume enables it again.

With four visible sections, click the layout icon immediately left of the swap arrows in the upper-right toolbar to switch between a **2 × 2 grid** and a **1 × 4 row**. The icon shows the current arrangement. The grid fills the section area. In automatic sizing, switching to the grid draws the right edge inward to keep the plots close to square. The top-left corner and height stay fixed. Maximized, full-screen, fixed-size and manually sized smart windows keep their dimensions. Switching keeps the dataset order, slice, trace selection and zoom.

- Drag a section title onto another plot to swap them. With three or four sections in a single row, drop at the highlighted edge to insert. In the 2 × 2 grid, dragging across rows swaps two plots. Drag either vertical divider to resize both rows together.
- Drag rows in the 数据 list to reorder any source, including single traces. Press Esc to cancel. Playback pauses during a drag and resumes on drop or cancellation. Analysis sources, comparison pairs, slice positions, selections and picks follow their data.
- Drag a group header to preview the new layout. The window stays the same size. Press **Esc** or release outside a highlighted target to cancel. Reduce motion in Settings to keep previews without transitions.
- **Double-click a section title** for a larger view. Press **Ctrl+Tab** to cycle through the sources. Press **Esc**, click 返回四图 or double-click the title again to restore the grid. Double-clicking the plot still resets the zoom.
- Three or four sections initially hide the 3D view. The grid also hides the waveform pane, while the row keeps it open. Under 设置 → 默认布局 → 四图默认排列, choose the last arrangement, grid or row. This applies when you open a new set of four sections or reset the layout. During the session each arrangement remembers its pane switches. Restoring a saved workspace recovers its arrangement and switches. Removing sections restores the previous pane combination.
- Synchronized plots with matching grids and ranges share horizontal labels below each column in the grid or vertical labels on the left in the row.
- With synchronization enabled, matching sections share zoom, pan and trace selection. All four use a common color scale. The difference page has two named selectors for the result and reference. Swap them to reverse the sign.

## Analysis window

Click 范围 or the current range in the top bar to edit inclusive indices. Drawing, moving and resizing a signal window refreshes its analysis in the background at full sampling. Copy and export check that the result matches the current selection.

Press **F6** to open the analysis window. Its bottom track uses zero-based shot (S), receiver (R) or time (T) indices and hides for a single slice. Spectra need a time axis, so a time slice opens as a shot gather on the spectrum page.

- Click or drag the track, type an index or press **Page Up / Page Down**. Dragging updates the section together with its spectrum or regional statistics. Both inputs and the difference image update together. Fast drags can skip intermediate slices. Releasing always selects the final index.
- The analysis window follows the main workspace until you seek locally. Click the marker on the timeline to return to the workspace slice. Right-click the timeline to send the analysis slice back to the workspace. Following resumes when the two positions match. When workspace synchronization is off, only the selected analysis source or comparison pair moves.
- Matching grids share the analysis position along the same axis. Changing slices preserves trace and region selections and section zoom. Measurement points are kept separately for each source, axis and slice while the analysis window stays open.

### Transforms, attributes and comparison

**质量分析** uses raw samples within the selected region. Drag the timeline or move the region for a live preview. Regions above 100,000 samples use a coarser preview grid. The final map uses the full selection and export waits for that calculation. Moving between shots updates the markers on cached shot curves. SNR, PSNR, local Pearson correlation, SSIM and per-shot curves compare matching grids A and B. The error is B minus A. PSNR uses the absolute peak of A over the selected region. SSIM uses twice this peak for its range, population moments and rectangular windows. Click the curves to inspect a shot. Structural coherence, zero-lag semblance and apparent dip need only one section. Dip is measured in index coordinates, positive down to the right. Interpret it as a local event orientation. Export maps as PNG or NPY with JSON and shot curves as PNG or CSV. Analysis controls remember their values across sessions.

Press **F6** and choose 信号分析 (signals), 变换域分析 (Radon transforms), 属性与测量 (attributes, measurements, statistics and zero-offset sections), 对比分析 (difference and correlation), or 质量分析 (quality diagnostics). Drag a window on the left section to analyze raw samples. Tools that need a time axis open a shot gather when the workspace shows a time slice. Check the sample interval and spatial spacing in 数据 → 物理标尺 before interpreting physical units.

Heatmaps bound zoom and pan to the data. Double-click to reset. Hover to read a value, then move away to return to your pinned pick. Seeking on the same grid preserves zoom. While dragging the track, each preview shows the section and result for one slice. Radon previews during slice navigation use all selected channels at 41 scan parameters. A pause or release fills the remaining columns, reusing the preview. Narrow peaks between preview columns may appear only in the completed result. Export waits for completion.

Each analysis tool retains its own selection, including separate gates for single-trace and averaged amplitude spectra. Dragging a Radon gate previews all selected traces at 5, 9, 21 or 41 parameters, depending on the workload. Release to complete the scan. A yellow point marks the strongest absolute stack. A hollow ring marks a manual pick. Toggle 显示轨迹 to show or hide its dashed trajectory.

- **线性 Radon** scans 161 slopes along `t = τ + p(x − x_center)`. The stack averages linearly interpolated traces with zero padding outside the selection. Click the τ–p map to trace an event back to the section. The map shows absolute amplitude relative to the peak, with a default display range of 40 dB. Select a range from 30 to 100 dB. The NPY file preserves signed stack amplitudes.
- **变换域分析 → 抛物线 / 双曲线** adds parabolic and hyperbolic stacking. The apex follows the gate center until you enter a channel index. Click 居中 to resume automatic centering. Parabolic moveout is measured at the gate edge farthest from the apex. The hyperbolic scan assumes uniform spacing. With calibrated sampling and a common recording delay, it uses the header start time by default. Clear the start-time checkbox to use zero at the first sample. The JSON sidecar records the effective origin in `time_origin_ms`. Interpret velocity as a curve parameter. Check the geometry before using physical units. [Radon trajectories](https://pylops.readthedocs.io/en/v1.9.1/api/generated/pylops.signalprocessing.Radon2D.html)
- **互相关时移** compares aligned gathers at the same slice index. Positive lag means the target arrives later. An isolated peak with neighbors of like polarity supports three-point parabolic interpolation. The signed Pearson coefficient and gain refer to the strongest absolute integer peak. Check the trace order and physical origins. Revisit weak or ambiguous matches and peaks at the lag limit. CSV retains integer delays alongside the fractional estimates, with blanks for unavailable estimates.
- **单道自相关** computes linear autocorrelation on one demeaned trace window, normalized by zero-lag energy. Inspect a lag, limit the range, display nonnegative lags only and save PNG or CSV. A yellow dot marks the strongest nonzero positive peak, a possible repeat interval. The dim dot mirrors it across the dashed zero-lag line. A hollow ring marks a manual pick.
- **互相关时移** links A (reference), B (target) and the lag map. Click or drag the green line on any of the three plots to select a trace. The peak marker, readout and expanded waveforms follow the selected trace. A horizontal double arrow indicates the draggable line. Use 框选 and drag on either section to set a shared gate. Drawing, moving or resizing the gate previews the lag map using all selected traces and at least eight time samples. Trace selection resumes automatically. Clicks and drags beyond the gate select its nearest boundary trace. Moving or resizing the gate also keeps the selected trace inside its horizontal bounds. The lag overlay switches between dots and lines as you zoom. Open 图例与显示 to set the threshold, force either style or hide the overlay. Click 详情 in the footer for the fractional offset, integer peak, signed coefficient and gain. Weak picks fade. The line breaks at weak picks, missing traces and large jumps. Expand 单道波形 and enable 对齐 B to shift the displayed B waveform without modifying the input. A positive lag means B arrives later.
- **属性与测量 → 瞬时属性** shows envelope, phase in degrees and instantaneous frequency in Hz or cycles per sample. Draw, move or resize the selection to preview the attribute map. Color limits stay steady during a drag and update on release. Click to compare the raw amplitude and attribute at the same point. The analytic signal is computed on complete traces before selecting the time gate. Phase and frequency are masked below a configurable fraction of each trace's peak envelope, initially 1%. A nonfinite sample invalidates its complete trace. The export preserves unclipped values and uses NaN for masked samples. [Analytic signal](https://docs.scipy.org/doc/scipy/reference/generated/scipy.signal.hilbert.html)

Export the section and result together as PNG or save the matrix as NPY with a JSON coordinate file. Cross-correlation exports all three panels in one PNG and per-trace delays, coefficients and gains as CSV.

## Workspace

Click the version badge or select [设置 → 关于 SeisView](assets/about.png) to read release notes and the MIT license offline, open the GitHub repository or report an issue. Only the Check for updates button queries GitHub for a stable release. It sends no workspace data and leaves installation to you.

- In Settings → Appearance, select 减少动态效果 to skip transitions for the sidebar, settings groups, layouts and 3D camera. The startup animation has its own setting.
- The [analysis window](assets/workspace-single-analysis.png) shows difference analysis when at least two sources can display sections in the current direction. If their grids differ, the page explains why subtraction is unavailable. Single traces hide the f-x, f-k and three-band section tools.
- Switching analysis pages keeps the window size. Minimize to the 分析 button and press F6 to resume with the same selection, measurements and zoom.

- The startup sweep keeps moving independently as the workspace loads. Skip restoration to start with an empty window.
- Hover over or drag the green reference line to see shot and receiver numbers. The label flips near the right edge.
- SeisView distinguishes identical filenames by the nearest differing directory or by variable name. Source numbers and colors follow the current workspace order.
- Use **…** beside any source, including a single file, to replace or remove it, copy its path or open its folder. For arrays with editable axes, select 重新确认轴序… in this menu to review the axis order. Double-click a source name or press **F2** to edit its display name. Enter confirms, Esc cancels, and a blank name restores automatic naming. Workspaces, recent entries and figure projects retain aliases. Source files and variable names stay unchanged.
- In 设置 → 启动与窗口, 智能适应 fits the main window to the section shape and count, then respects manual resizing. 保持当前尺寸 keeps the current window size. 始终适应数据 recalculates it on data, layout and orientation changes. 保存时恢复推荐尺寸 resets the size once on save. The analysis window remembers its own size and split ratio.
- After clearing data, use **Ctrl+Z** in the empty workspace or restore the previous group from Recent in the same window. Restoration rereads unchanged files and restores axis order, positions and display settings. The undo record expires when you close the window.
- Figure projects default to Documents/SeisView/绘图工程. Subsequent saves start in the last project folder. Recent provides a project picker and the last six projects. Reopening a project proposes an image with the same stem in the project folder.

- Under 数据 → 物理标尺, matching shapes share missing intervals independently for each axis. Conflicting headers leave that axis indexed for sources with missing values. You can edit each interval and undo an application to all sources even after reordering.
- Under 设置 → 坐标与标尺, automatic mode uses physical units on known axes and indices elsewhere. Spectra use cycles per sample until a time interval is available. Index mode keeps file values for later use. Physical mode fills missing intervals from your presets. An edited axis is marked 手动. Click the 手动 button with the reset icon to restore automatic selection. Use 启用参考值 to accept the remaining reference intervals. Batch copies skip unconfirmed intervals and show one prompt before overriding conflicting header values. Check assumed values before interpreting measurements.
- Compare gathers with equal cross sections and different shot counts by index. The shorter gather shows a last-shot badge. Select 仅播放共同范围 to stop at the common limit. Difference and cross-correlation also check grid compatibility. A is the reference and B is the target. The residual is B − A and positive lag means B arrives later.
- Missing sources keep their places after a partial restore. Retry, relocate or remove the pending record from the data list or Recent menu. If all files are offline, opening a new group keeps the old one in the five most recent independent workspaces.
- Press **F5** to reload the active file and variable while keeping axis assignments, positions, zoom, display controls, comparisons and layout. Header-derived values follow the file. Manual overrides carry over until you click the reset icon on that axis to restore the file value. A change notification offers Reload and Ignore. A failed read or incompatible shape leaves the existing view in place.
- Use **×** on a section header or right-click a source to remove it from the comparison. The file stays on disk. With synchronization enabled, matching grids share panning, zoom, reset and trace selection.
- Use **Ctrl+O** or drop a **.svfig** project onto the window to resume editing. A populated workspace opens the project in a separate window.

- Launching again activates the last window used. Open a single file from the shell or command line to focus the window that already has it. For a new file, a populated workspace offers comparison, replacement or a separate window.
- Press **Ctrl+N** to start an independent, empty workspace. You can also select 新建窗口 from the arrow beside Open File or by right-clicking the button. Windows share recent files, appearance and figure templates. The main workspace has its own restore record. In an empty window, use **最近 → 恢复独立工作区** to reopen one of the last five independent workspaces.
- In [Settings → Startup and Windows](assets/startup-settings.png), turn off the [startup animation](assets/startup.png), disable automatic recovery or choose to start in a new window. An already open file still goes to its owner. Use `--new-window` to force a separate copy.
- Cancelling recovery preserves the previous snapshot. Some compressed formats finish their current read before cancellation takes effect.

### Browse and compare

1. On the [welcome screen](assets/workspace-welcome.png), reopen one of the three most recent entries, try one synthetic volume or compare two. In the comparison, B is twice A, so B − A matches A. To compare your own data, open two to four files together. Check variables, axis order and scales together. If the sampling intervals match, you can copy the first file’s scales to the remaining rows. The batch dialog uses milliseconds for the sampling interval and the sidebar uses seconds.
2. Choose the source and slice direction in the sidebar. Enter a zero-based index or drag the playback track. Click a section or enter the trace index beside the waveform. In the [raw values window](assets/workspace-values.png), click the curve, select a row or type the sample index to locate a value.
3. Open 分析 → 对比分析 → 差值分析 to compare two raw sections. The default is the second section minus the first. With three sections, choose **2 − 1, 3 − 1 or 3 − 2** using the sidebar numbers. Single traces support correlation but do not participate in section subtraction. Matching sections are subtracted automatically by index. Check the origins, trace order and amplitude units before interpreting differences. When only slice direction or position differs, 同步并计算 aligns the second input to the first once, leaving the remaining datasets and global synchronization unchanged. Incompatible grids, inconsistent sampling intervals and insufficient seismic headers block subtraction. Scroll to zoom, drag with the left button to pan and double-click to reset. All three panels share a window. Switching between aligned pairs preserves the window and updates the statistics. The limit is eight million samples per section.
   Select 交换顺序 to reverse subtraction. Move the pointer to read both inputs and the difference at the same sample. By default all three panels follow the main palette, lower and upper limits, and contrast. When the main view applies AGC, the difference page uses raw amplitudes and calculates shared limits from the two original sections. The label 原始振幅 · 未用 AGC identifies this mode. To increase contrast in the difference image alone, scroll or drag upward on its color bar. You can also enter a positive half-width for symmetric limits, including scientific notation. Double-click the bar or clear the value to restore shared limits.
   The adaptive setting uses the maximum absolute difference. P99 and P95 use absolute differences across all finite samples in the entire section, independent of zoom. A zero percentile falls back to the maximum absolute difference. A section with no finite nonzero differences uses the shared limit. The controls leave input images, statistics and figure export settings unchanged.
4. Recent files groups the last 30 distinct files by path. Click a file row with several entries to expand its variables. Choose 选择其他变量… to browse additional members. The home screen keeps three shortcuts. A green check marks loaded entries. Right-click or use the ellipsis to open the containing folder, copy the path or remove an entry. Use 重新定位 to locate a missing file. The record changes only after a successful import.

![Linked difference inspection](assets/workspace-difference.png)

---

## Features

- **Data loading**: reads `.npy`, `.npz`, `.mat`, `.sgy` / `.segy` and `.su` files. Files can be dragged into the window or opened from the command line.
- **Linked views**: the 3D volume, common-shot slice, common-receiver slice, time slice and single-trace waveform stay linked. Selecting a face on the volume or a trace on a slice keeps the slice position and target trace consistent across views.
- **Multi-dataset comparison**: displays up to four datasets, with synchronized slices and target traces. All panels share one color-scale window, and overlaid curves are colored by dataset order. Datasets of different dimensions can be mixed: a 3D volume next to its 2D slice, a 2D slice with a single-trace waveform overlay, or 3D + 2D + trace together.
- **Recent files & session restore**: the top-bar "Recent" menu lists recently opened files with their variable names (hover for the full path). The main workspace is restored by default when launching without a file.
- **Display controls**: density image or wiggle-only rendering, color-scale mode, contrast, AGC and render decimation. Controls specific to other data types stay hidden. Temporarily unavailable actions appear dimmed.
- **Sweep browsing**: the playhead or playback moves through slices continuously for inspecting lateral continuity.
- **Workspace layout**: single-view and split-view modes with several preset layouts. Drag panel titles to rearrange the workspace. **Ctrl+N** opens a separate workspace.
- **Export and conversion** supports whole volumes, individual slices, section figures, wiggle plots and waveforms. Combine shots from multiple sources into a single PNG or SVG.
- **Diagnostics**: run logs and crash logs are written locally; error dialogs offer a button to open the log folder.

## Typical use cases

- Inspect data dimensions, axis order, amplitude range and valid traces.
- Compare data before / after processing, different processing results or different display settings.
- Perform basic quality control, such as locating missing traces, dead traces and abnormal amplitudes.
- Produce consistent slice and waveform figures for reports, papers or presentations.

## Quick start

### Windows package

Download `SeisView-*-win64.zip` from [Releases](https://github.com/OoBlackFishoO/SeisView/releases), extract the whole folder, and double-click `SeisView.exe`. Python is not required.

> The release is an onedir package. Keep the complete directory together; copying only the exe will not work.

### Run from source

```bash
pip install -r requirements.txt
python main.py
```

A file path can also be passed directly:

```bash
python main.py D:\data\volume.npz
python main.py --new-window D:\data\volume.npz
```

Click **浏览一份数据** to view the built-in synthetic data. Running `python make_sample.py` generates additional sample files.

## Supported formats

| Format | Notes |
| --- | --- |
| `.npy` | NumPy array |
| `.npz` | NumPy container with multiple selectable arrays |
| `.mat` | MATLAB v4 / v5 / v7; v7.3 (HDF5) is not supported |
| `.sgy` / `.segy` | Standard SEG-Y |
| `.su` | Seismic Unix, no file header |

For complex NPY, NPZ or MAT variables, choose the real part, imaginary part, magnitude or phase in radians for display and analysis. Full matrix conversion to NPY, NPZ or MAT preserves the complex values. Conversion of complex matrices to SEG-Y and SU is blocked.

If a reader reports multiple arrays, including NPZ members or MAT variables, check several rows or use Ctrl or Shift to select them. The workspace holds up to four datasets. When opening multiple files, use ＋ 变量 to add a different member from the same source. In the sidebar, double-click a variable to compare it. If it is already loaded, ＋ 对比 is disabled and double-clicking the row locates the corresponding panel. Use 替换当前 to replace just the active dataset.

When a `.npy` / `.npz` / `.mat` file is opened for the first time, SeisView asks for the physical meaning of each axis (shot, receiver, time) and remembers each variable separately. New members with the same shape can share one axis confirmation.

![Confirm the axis order on first open](assets/设置维度轴.png)

### SEG-Y / SU notes

- The shot, receiver and time dimensions are taken from `FieldRecord`, the in-shot `TraceNumber` order and the samples.
- When sources and receivers are at different positions, the receiver axis represents the in-shot trace number, and a time slice is a shot/trace index plane.
- Reliable trace numbering preserves gaps as NaN. Review the summary when trace numbering is ambiguous.
- The reader verifies byte order, extended textual header count and fixed record lengths. Regular datasets with supported encodings load on demand. Some formats need a full read. Variable-length traces and indeterminate extended headers are unsupported.
- Spacing estimates use sampled X/Y coordinates after sorting by shot and channel, accounting for coordinate scalars, gaps and feet. Verify irregular lines and angular coordinates. SU has no binary measurement-system flag, so verify linear units are metres.
- Ambiguous SU files prompt for byte order when record size, trace headers and amplitudes cannot resolve it. Where incomplete shots share a plausible channel range, inspect the missing positions and confirm the channel grid or keep compact ordering. These choices are stored for this version of the file.
- Verify conflicting sample intervals before analysis and resample if the actual intervals differ. When preserving geometry in SU, blank trace intervals are filled from a consistent source interval.
- The main time axis is relative to the record start. Before subtracting, the difference view checks recording delays, trace order and available coordinates across the volume. If they disagree, 仍按索引比较 explicitly compares matching sample indices without resampling. Check full registration and amplitude units separately.

## Interface and controls

Open [Settings](assets/workspace-settings.png) from the gear on the control panel. Graphite Blue and comfortable spacing are the defaults. Preview a theme or compact spacing and cancel to restore the previous appearance. Export colors stay independent of the interface theme.

Choose a panel combination in [Default Layout](assets/workspace-layout.png) and select its arrangement. The 3D view starts hidden by default. Drag headers to rearrange views. Press `F8` to focus on the main view while keeping playback controls. Press `F8` again or `Esc` to restore your layout.

| Area | Operation |
| --- | --- |
| Welcome | Open files, browse one sample or compare two |
| Top bar | Open file, recent files, clear data, analyze and export / convert when data is loaded |
| Data | Edit the sampling interval and spacings. Missing scales follow equal-shaped sources unless independently set. Apply to all copies applicable axes in the workspace and supports undo. No samples are resampled. |
| Slice direction | Choose a common-shot, common-receiver or time slice |
| Density plot | Change the color map and contrast. Expand amplitude limits and decimation for more options. AGC exposes a window selector and does not apply to time slices |
| Waveform | Switch between off, overlay and wiggle only. Adjust trace count and gain when enabled. Normalize individual traces independently |
| Comparison | Add sources and toggle index synchronization. With the data card collapsed, select the active source here or right-click to remove it |
| Playback strip | Enter a slice index, drag to seek, step, play or pause. Change speed during playback. Turn off looping to stop at the last slice |
| 3D panel | Drag to rotate, wheel to zoom; click a face to switch to that slice |
| Slice panel | Left-drag to pan, wheel to zoom, double-click to reset; click to select the target trace |
| Waveform panel | Shows the current trace; overlays multiple datasets in comparison mode |
| Panel header | Drag to move a group or use a section title to reorder individual datasets |

With single traces only, slice, density and playback controls disappear until you add section data.

![Main view with playback controls](assets/workspace-controls.png)

The status bar estimates RMS from the displayed values after decimation and gain. It uses all values on small sections and up to 50,000 stratified samples per section on larger images. Use regional statistics for RMS on the original samples. Hover over a skipped-source warning for the specific grid mismatch.

## Analysis

Press **F6** or choose 分析. You can minimize the analysis window and use the main workspace. Press **F6** again to bring it back. In 属性与测量, switch between 两点测量 and 区域统计 without losing the two points or region on the same slice. 清除测点 and 清除选区 clear the current selection. The fit button appears after zooming or panning and restores the view while preserving points and selections. In 区域统计, drag to draw a region, drag inside to move it, drag an edge to resize it, or drag outside to start again. Drag across the fixed section to pick traces for amplitude, time-frequency and single-trace autocorrelation analysis. For spectral analysis, click 框选 to draw a selection. Drag inside to move it or drag an edge or corner to resize. The fields use inclusive indices. In measurement mode, pan within the data bounds, zoom with the wheel and double-click to reset. Calculations use original samples. Verify the time and spatial intervals in the workspace before interpreting physical units. Press **F8** for focus mode and **Esc** to exit.

- **Amplitude spectrum** uses a one-sided FFT of each demeaned, Hann-windowed trace with amplitude correction. Click a trace or select a region to average magnitudes. The peak excludes DC. The band covers contiguous half-power bins around the peak. Matching grids can be overlaid.
- **Spectrogram** switches between STFT (adjustable Hann window, times at window centers) and complex Morlet CWT on the same trace and gate. The time, balanced and frequency presets use ω₀ of 4, 6 and 10. Morlet amplitudes cover every selected sample (16–65536 points) on up to 128 linear frequency bins. The cursor flags measurements within √2 scales of a gate boundary. The JSON sidecar includes scales and edge margins in samples.
- **f-x** shows the one-sided spectrum of each trace. Click either panel or drag the green cursor to locate the same trace in both views. Enable 逐道归一 to compare spectral shapes independently of trace amplitudes.
- **Frequency bands** links the raw section and three complementary bands with two adjustable crossovers. Drag the green line in any panel to update all four traces together. Select a region on any panel with 框选. The three arrays sum to the input window.
- **Component preview** lets you select a band in the amplitude spectrum for the entire section. On the f-k spectrum, click a bin to see its slope or choose a propagation direction or a custom fan to filter the selection. Keep or exclude the component, hold 按住原图 to compare and use 清除 to reset. Input samples remain unchanged. Finite windows and transition bands can introduce leakage.
- **f-k** uses a two-dimensional Hann taper on a time section with at least two channels and four time samples, up to 8 million samples. Positive wavenumbers represent propagation in the positive horizontal direction. Units are cycles per metre or per channel if spatial calibration is unavailable.
- **Two-point measurements** report index differences, calibrated distances and time differences when available. Apparent velocity uses absolute distance divided by absolute time difference. Time slices omit velocity.
- **Zero-offset section** (切片方向 → 零偏移距剖面) takes one unprocessed trace per shot from a shot × receiver × time cube. Click a column on the right to inspect its source on the left. The same-index mode assumes coincident shot and receiver indices. When known pitches differ, the default uses exact matches on two regular grids with the same origin and direction. Only integer receivers satisfying `shot × shot pitch = receiver × receiver pitch` qualify. For SEG-Y and SU, the tool first looks for unique matches in the trace headers using X/Y coordinates or the offset field when populated. Check the assumed trace order if the headers are missing. Unmatched or ambiguous shots keep empty columns. The raw output matrix is limited to 512 MiB. The example uses receiver 24 at shot 12.
- **Regional statistics** use the same section and inclusive indices across compatible datasets. Energy sums the squared finite amplitudes. Pearson correlation and relative L2 error use common finite samples. Colored dots and numbers identify datasets in a fixed order. Hover over a header for its full name. Changing the reference moves the highlight and recalculates comparisons. Copied results and CSV files retain full names and the reference label.

Move the pointer over any spectrum to see values below the plot for the same frequency bin across datasets. Readings remain visible when the pointer leaves. A new selection, trace or spectrum type clears them.

With two to four datasets, click 下一份 or press **Ctrl+Tab** to cycle through them in load order. The source selector also switches the section and spectrum together. Matching grids retain the slice, channel and selection. Amplitude spectra overlay by default and the active curve is thicker. Clear 叠加 for one curve.

**Compare spectra** with 频谱对比 in the amplitude, STFT, Morlet CWT, f-x or f-k view. Choose reference A and target B. Both use the same slice, selection, transform settings and linear magnitude scale. The left panel shows A. Use A, B and 结果 on the right to inspect either input or the result. **Ctrl+Tab** swaps the two sources. Check channel order, time origin, units and sampling before comparing. SeisView does not align or resample the inputs.

- **Magnitude difference** subtracts the magnitude of A from that of B. Red indicates an increase and blue a decrease.
- **Gain** computes 20 log₁₀ of the B/A magnitude ratio. Bins below the common peak threshold in either spectrum are blank. In the comparison example, doubling the input gives +6.02 dB and swapping gives −6.02 dB.
- **Residual spectrum** transforms the raw sample difference B − A. It reveals differences such as reversed polarity even when the two magnitude spectra match.

Lower 色限 to 25% to reveal weak features beside a strong peak. The two inputs share a peak reference. Differences and residuals use their own absolute peak. Gain maps use a symmetric dB range and show excluded bins in gray. Color limits affect only the rendering.

Save a three-panel PNG or the result alone. Amplitude CSV files include both spectra and the result. Two-dimensional results are saved as NPY with JSON metadata for coordinates, source order and calculation settings. Invalid gain values are empty in CSV and NaN in NPY.

**Compare transforms and attributes.** Choose 变换对比 for a linear, parabolic or hyperbolic Radon scan or 属性对比 for instantaneous amplitude, phase or frequency. A and B share the gate, parameters and input scale. Press Ctrl+Tab to swap. The single-input Radon map shows dB relative to the peak. Paired maps use signed stack amplitudes. Phase differences follow the shortest arc in [−180°, 180°]. For A = 179° and B = −179°, the result is +2°. The phase-difference map is white at zero, blue for negative angles and orange for positive ones. Both ends meet at purple (±180°). Readouts and numerical exports retain the sign of a half-turn. An invalid input produces an invalid difference. Heatmaps show these samples in gray, while single-trace curves leave a gap. Frequency uses Hz or cycles per sample. Color limits affect only the display.

**Transform tools** are available directly from 变换域分析 or Ctrl+K. Shearlets and velocity analysis use the entire time section within the analysis window. Switch sources and slices here, then choose 返回原分析 to return to your previous method, slice and selection. Choose 零偏移距成像 to open Stolt migration in a separate window.

- **Velocity analysis and normal moveout** use one sorted CMP gather. Check the sampling and full offsets, then click 确认 CMP 并试算 to preview constant-velocity NMO. Choose 调整速度 to see the spectrum. Try another peak or confirm the first pick and add others. Exports exclude trial corrections. See [velocity analysis and NMO](docs/velocity.en.md).
- **Zero-offset migration** requires a regular zero-offset line or a post-stack approximation with time starting at zero. Confirm the sample interval, image-point spacing and constant medium velocity. Pin a location to show the predicted diffraction on the input. See [2D Stolt migration](docs/migration.en.md).
- **Shearlets** separate events by scale and direction. Click 沿线选方向 and draw along a reflection. Compare the selected contribution (保留该方向) and remainder (去掉该方向). Expand 方向与尺度 for individual bands, coefficients and energies. See [directional decomposition](docs/shearlet.en.md).

Time-frequency, f-x and f-k maps use the full panel. Pan or zoom once and switch datasets to compare the same view. Double-click to reset. 统一色标 uses the highest spectral amplitude across aligned selections as 0 dB. A factor of two corresponds to 6.02 dB. Check that amplitude units agree. Hover for same-bin readings across datasets. Clear 统一色标 to normalize to the current dataset alone. Incompatible grids are excluded from joint comparisons and reopen at their own slice when selected. The main export button previews a high-resolution PNG using the active tool’s layout. Click the image for a 1:1 view, drag to pan and click again to fit. Switch the labels and background in the preview. Save always writes the entire image and remembers these options. Canceling the file chooser returns to the preview. Use its arrow to choose a result alone, a composite with selection and pick markers, or another format.

| Analysis | Additional outputs |
|---|---|
| Amplitude | SVG or CSV with one frequency column and one column per curve |
| Bands and component previews | PNG comparison or NPY plus JSON. Band matrices are ordered low, mid and high, each with samples in rows and traces in columns. |
| Spectrogram, f-x and f-k | SVG or the current dB matrix as NPY with axes, units, sampling, window and normalization in a JSON sidecar |
| Autocorrelation | Waveform and correlation curve, or a CSV of the displayed lag range |
| Radon and instantaneous attributes | Section and result, or NPY and JSON. A 2 × 2 PNG shows the selected data, envelope, phase and frequency together |
| Paired transforms and attributes | PNG showing A, B and B − A together or the result alone. The NPY and JSON always describe B − A, including when A or B is selected. |
| Velocity and NMO | CSV picks, NPZ arrays with axes and live fold, or a three-panel PNG with the corrected gather or mean stack |
| Zero-offset section | All shots as PNG, or raw amplitudes as NPY (sample × shot) with JSON receiver indices and validity per shot |
| Zero-offset migration | NPZ with amplitudes, envelope, coordinates and pin, or a paired PNG with predicted arrivals |
| Shearlets | NPZ with coefficients, reconstruction, remainder, analysis window and energy fractions, or a paired PNG |
| Cross-correlation | Both inputs and the lag map, plus the trace overlay when expanded. Matrix and axis data or per-trace CSV are also available |
| Measurement | Measurement line and result table together, or copy the values |
| Region | Save a PNG table with its reference labeled in the column header, copy the values or save CSV. The upper-right selector sets the reference for correlation and relative error |
| Difference | Single or three-panel PNG, or the full raw difference slice as NPY with a JSON sidecar |

The title and file names sit above the plots, with parameters and picks below. Select **PNG 仅保留图表** to hide both margins and retain axes, units, color scales and short legend keys. Measurement and statistics tables use three horizontal rules. PNG output defaults to white. Select PNG 背景跟随软件主题 in the export menu to use the interface colors. The long edge is 2400 pixels for a single plot and 3200–4560 pixels for a composite, independent of window size. Zoomed heatmaps include the full bins at the edges. The four-panel attribute layout always covers the full selection. SVG embeds raster heatmaps. Numeric spectra cover the full analysis selection. Keep each JSON file with its matrix.

Use 复制图片 or **Ctrl+C** in the PNG preview to copy the full-resolution image. Export names include the selected trace or gate when applicable. Existing files receive a numbered suggestion. After saving, open the destination folder directly from the analysis window.

Use 剖面排版 next to the export button to compose seismic sections at the current analysis slice without moving the main workspace. A selection crops the section. Single-trace tools crop only the time window. Cross-correlation sends both source sections. Difference analysis sends the two inputs and the residual with their current view and color limits. Use the export or copy button for analysis plots and tables.

Spectra require finite samples. From a time slice, spectra use the current shot gather. Measurement and statistics tables can be copied to a spreadsheet.

## Export and conversion

For SEG-Y or SU sources, the default preserves the original 240-byte trace headers, order, delay, sampling interval and missing trace positions. Samples are written as IEEE float32. Manual workspace overrides do not replace file scales in this mode. SU cannot retain the binary feet flag, so keep such files in SEG-Y.

To rebuild headers, choose a fixed receiver line (receiver X = R × spacing), a rolling line (receiver X = source X + R × spacing), or no coordinates. Rebuilt geometry starts at zero time and zero coordinates. Offsets are rounded to whole metres. For matrix input, the default is a fixed receiver line. Analysis JSON includes source names, variables, scales and version. Processing NPZ files also include the app version.

The top-bar **Export / Convert** button (`Ctrl+E`) provides the following content types:

| Content | Formats | Notes |
| --- | --- | --- |
| Whole volume | `.npy` / `.npz` / `.mat` / SEG-Y / SU | All samples, shaped shot × receiver × time |
| Per-slice | `.npy` / `.npz` / `.mat` | One file per slice along a selected direction; optional slice range |
| Section figure | PNG / SVG | Current slice, separate figures by source or a multi-shot figure |
| Wiggle section | PNG / SVG | Overlaid curves or a multi-shot figure |
| Waveform | PNG / SVG | Current trace with optional source comparisons |

Exports pause playback and stage files before replacing their targets. Completed files remain after a batch cancellation. Matrix exports omit sampling metadata and preserve NaN for detected gaps. Figures are redrawn from the full-resolution slice or trace data (independent of on-screen decimation) and use the current color scale, contrast and AGC settings; they do not include the UI theme or window decoration.

### Figure presets and preview

Choose a density style independently of the output dimensions. Opening the dialog still inherits workspace colors and limits. Thumbnails use sampled sections. Check the proof before exporting. Both built-in styles start with the color bar hidden. Enable it manually to keep it visible across style changes.

| Style | Behavior |
| --- | --- |
| Paper | Grayscale, inward ticks and a top horizontal axis. Keeps the current layout. |
| Residual analysis | C shows raw B − A. All panels share a palette and limits and bypass AGC. Optional residual enhancement gives C its own symmetric P98 range. [Example](assets/residual-example.png) |
| My templates | Save, update, rename and delete local styles. The two most recently used appear beside the built-in styles. |

The initial layout remains a single panel. Press 按当前对比排版 to arrange renderable sections in workspace order as one panel, 1 × 2, 1 × 3 or 2 × 2. This carries over the slice direction, positions, color map, limits and visible sample ranges. Link the indices for a shared navigation track. Drag a panel onto another in selection mode to swap them with their annotations. Hold Shift while zoomed in.

For a custom residual, choose 选择差值… in a density cell and select the two inputs. The left input is the minuend. With shared limits, 增强残差 gives all computed differences a separate common symmetric P98 scale. Subtraction disables AGC for the whole sheet. Figure projects retain the direction and operand order.

Multi-panel figures use standalone letters such as (a) and (b). Clear C = B − A in the three-panel layout to select C manually. Residuals require matching shapes, slice indices, dt, dx and ds, with up to eight million samples per panel. Confirm origins, trace order and amplitude units separately.

Draw multiple arrows and magnified insets on any density panel. Expand the proof to hide the settings. Drag arrow endpoints or move the entire line. Select a mark to edit color, stroke width and arrowhead size. Move the source and inset independently. Resize the sampled region with its corners, or drag inset corners to change magnification. Choose a rectangle, ellipse or circle and toggle the leader. Magnification ranges from 1.1× to 12×. The source region shrinks if needed to keep the inset inside its panel. [Example](assets/figure-annotations.png)

Use the arrow keys to nudge a selection, Delete to remove it and Ctrl+Z or Ctrl+Y to undo or redo. Save a project before closing the dialog to keep your marks. Single-panel density export defaults to all available sections, one file per dataset. Switch the preview source to annotate each one independently. Templates save dimensions, typography, colors, automatic limit settings and axis styling. They exclude data, captions, manual limits, annotations and layout.

**Linked panels**　Open 联动与范围 in a 1 × 2, 1 × 3 or 2 × 2 sheet to link shot indices or display windows. Trace and sample indices start at zero and include both endpoints. Density panels can share color limits or use individual bounds. Axis sharing remains independent. Residuals use matching windows and a common color map. Select a magnifier and click 联动各图 to move, resize or style the group together. Unlinking keeps the individual marks. Check the origin and trace order before linking. Incompatible grids block linked windows and insets.

**Figure projects**　Use 保存工程 or **Ctrl+S** to save a .svfig project and **Ctrl+Shift+S** to save a copy. It records paths, variables, axis assignments, scales, panel positions, layout, typography, color limits and marks. Paths are relative where possible. Arrays and undo history are excluded. Reopening checks file metadata and samples the beginning, middle and end. A changed source prompts you to use the new data, relocate the file or cancel. Sampling cannot detect every local edit. Keep the corresponding input versions for reproducible results.

Density plots open on the current view with Chinese labels, a top horizontal axis, inward ticks, a four-sided frame and no color bar. Common-shot sections measure distance from the midpoint of the receiver array using the receiver spacing. The vertical axis shows zero-based sample indices and can switch to seconds. [See a synthetic grayscale section](assets/section-example.png).

Colors and amplitude limits (CLim) follow the main view by default. Drag the slider right to narrow the range and increase contrast. P95, P98 and P99 estimate percentiles of absolute amplitudes from display samples. Enter a positive half-width for symmetric limits or specify both endpoints. Active AGC still applies. Values beyond the limits take the endpoint colors without changing the data. Reset restores the workspace colors and limits.

Press Ctrl+E. Select the figure type under Draw figures, or open Convert data to choose a whole volume or individual slices and [preview the raw values](assets/export-data.png).

For section and wiggle plots, select **1 × 2, 1 × 3 or 2 × 2**. Pick a source and a zero-based shot, receiver or time index for each panel. For example, choose A/12, B/3, C/12 and A/20. You can also reuse one source throughout. Single traces use the waveform view. Each panel uses its own scale and the selected coordinates. Density plots share amplitude limits by default. Export writes one file without changing the main view. Choose the single-panel layout to return to the active slice.

**Share axes** (共享坐标轴) is optional for multi-panel sections and wiggle plots. Panels in the same row can share a vertical axis. A 2 × 2 figure can also share horizontal axes within each column. Tick marks remain on every panel. Titles and numbers appear along the selected outer edges. Each direction requires matching ranges, units and sampling. The preview reports which axes are shared. Saved templates remember the setting.

Select 默认 to restore 180 mm width, 300 DPI and automatic height, font size and line width. Fixed publication sizes include double-column (180 × 130 mm, 300 DPI) and single-column (90 × 70 mm, 600 DPI). For a 16∶9 slide, enter 254 × 142.9 mm and 192 DPI. Automatic sizing uses the physical width and height available to each panel. The preview shows the current point size, which stays the same when only DPI changes. For grayscale, follow a grayscale workspace or select grayscale for export only.

Presets keep the title, axis labels, time selection and destination. Choose a separate export color map without changing the workspace. Advanced settings include fonts, ticks and curve styles. When exporting multiple sections, switching preview sources keeps the selected batch intact.

Zoom at the pointer with the wheel (up to 12×). Drag the background in selection mode or use the middle button with any tool. Double-click the background or press **Ctrl+0** to fit. Maximize the editor with **F11** and restore it with **Esc**. Preview uses display samples and increases resolution up to 3600 px on the longest side. Export uses the full data regardless of preview zoom or position.

![Figure presets and preview](assets/figure-studio.png)

### Optional AI adjustments (beta)

AI adjustments are disabled by default. In Settings → 实验性功能, select 启用 AI 微调（测试版） to show the tool in the figure editor. Save a full Chat Completions HTTPS endpoint and model name in Settings, or enter both when opening [AI adjustments (beta)](assets/figure-assistant.png). Loopback services can also use HTTP. Check the service and enter any required API key. The key stays in the current export dialog and clears when you change the address.

Describe a change such as “Keep the dimensions, use English labels and move the color bar to the bottom.” Request suggestions, review the changes and apply them. Undo is available until the next edit.

Requesting suggestions sends your instruction and drawing parameters to the selected service and may incur charges. The app does not automatically send seismic samples, previews, paths or existing titles. The model can suggest supported figure settings only. Shot selection, rendering and file writing stay local. Manual controls work offline.

### Publication figure settings

Figure export provides the following settings:

- A single density section defaults to 180 × 180 mm at 300 DPI. Automatic sizing adjusts the height for the selected layout. Choosing a preset or editing either dimension disables automatic sizing until you turn it back on.
- With automatic height at 180 mm wide and no color bar, the default section uses 14 pt for a single panel, 7.8 pt for 1 × 2 and 2 × 2, and 5.9 pt for 1 × 3. The lower limit is 5 pt. Increase figure width if needed. Adjust stroke width in 0.1 pt steps.
- Enter a font size to lock it across layouts. Select **自动字号** to restore automatic sizing. Templates remember this choice. Older templates keep their saved point size.
- Four-sided axes; ticks can point inward or outward; only major ticks are shown; tick numbers and axis titles can be placed on the top / bottom and left / right sides independently.
- Separate major tick intervals for the horizontal and vertical axes: seconds or sample indices for the time axis, meters for the distance axis, amplitude for the waveform axis; `0` means automatic. The first and last tick values can be forced on either axis.
- Figure text in Chinese or English; axis titles can be customized or hidden; no title is added when the title field is empty.
- Color bar on the right or bottom, with optional labels; transparent background.
- For common-shot slices, the horizontal axis can show centered distance, receiver positions or offset.
- Single-panel wiggle and trace figures can show all datasets or just the active dataset. Choose legend visibility and position directly. Expand 图例名称与线型 to edit names, colors and line styles. Choose a corner or enter horizontal and vertical percentages from the top left. Wiggle overlays require matching grids. Disable per-trace normalization to preserve relative amplitudes.
- The waveform figure can export a selected time range, adjustable in 0.1 s steps.
- The export preview supports wheel zoom and drag-to-pan.

## Build the Windows application

In a fresh Python 3.10 environment, install `python -m pip install -r requirements.lock.txt -r requirements.build.txt`. Run `build.bat` and test the extracted application with `SeisView.exe --desktop-check`. The executable is located here.

```text
dist\SeisView\SeisView.exe
```

## Requirements

- Python 3.10+
- PySide6, pyqtgraph, PyOpenGL, numpy, scipy, segyio
- OpenGL 4.x for the 3D view (if unavailable, slice and waveform views still work and a message is shown in the right panel)

## Regression and performance tests

Run `python -X faulthandler -m unittest discover -s tests -t tests -v` from the project root. On a Windows desktop, run `python main.py --desktop-check` for a native UI check.

Run `python tests/benchmark_workspace.py --steps 36` to exercise four synthetic volumes of 9 shots × 601 traces × 1,024 samples with AGC off and with a 101-sample window. It checks shot order, cache counts and the final pixels after a rapid seek. The report includes elapsed time, GUI-thread section updates and actual intervals for a 10 ms timer. Offscreen timings do not measure monitor frame rates.

## Changelog

### v0.10.0 compared with v0.9.13

- **Spectral comparisons** Compare two datasets in the amplitude spectrum, STFT, Morlet CWT, f-x and f-k views. Inspect amplitude differences, gain or the spectrum of the residual. The two input spectra share an amplitude scale. Swap inputs and export the three panels or their numerical values.
- **Radon and instantaneous attribute comparisons** Compare signed amplitudes for linear, parabolic and hyperbolic Radon transforms, as well as instantaneous amplitude, phase and frequency. Phase differences follow the shortest angle. Hyperbolic Radon can use the recorded time origin or start at zero and records the choice on export.
- **Zero-offset profiles and imaging** Assemble one coincident trace per shot by matching indices, known spacing or header coordinates. Missing traces stay blank. Click through to the original shot or send a suitable section directly to 2D constant-velocity Stolt migration. Check focused points against predicted diffraction curves.
- **Velocity analysis and NMO** Confirm full offsets for a single sorted CMP gather, scan velocities and try a velocity before accepting a pick. Compare original and corrected gathers, inspect the stack, and import or export picks.
- **Shearlets** Draw along an event to retain or remove a direction. Explore scales, coefficients, reconstructed components and their energy fractions.
- **Tool search and examples** Press Ctrl+K to find and bookmark tools or F1 for an offline guide. Try the new time-shift, velocity picking, migration and shearlet examples without importing a file.
- **Linked readouts** Compare raw amplitudes and differences in the status bar. Press Ctrl+C to copy the location and values. Linked cursor markers and active section highlighting can be enabled independently. Both start off and are saved with the workspace.
- **Data I/O** Improved SEG-Y and SU checks for byte order, extended text headers, sample intervals and coordinates. Review shared trace numbers when traces are missing. Conversion preserves original headers and order by default. Reordering preserves integer and double precision values. Inspect individual complex components or preserve the complex data in whole-volume NPY, NPZ and MAT exports.
- **Data checks** Confirm index-based differences when recording origins or acquisition coordinates conflict. When a figure project detects a changed source file, choose whether to use it, locate a replacement or cancel.
- **Navigation and stability** Smoother layout changes, better use of small windows, a slice-number preview on hover and preserved selections and zoom across theme changes. Fixed three-panel drag and drop, changes to the statistics reference when switching tools and a possible crash on the first transform.

### v0.9.13 compared with v0.8.11

- **Compare datasets.** Open multiple variables from one NPZ or MAT file. Switch four sections between a 2 × 2 grid and a single row. Reorder datasets without losing measurements, selections or zoom. Recent files groups up to 30 files by path.
- **Signal analysis.** Switch between STFT and Morlet CWT on the same trace. Explore f-x spectra, separate three frequency bands and inspect single-trace autocorrelation. Preview and export a frequency band or a directional component in the f-k plane.
- **Transforms and attributes.** Pick a point on a linear, parabolic or hyperbolic Radon map to see the corresponding trajectory on the section. Inspect instantaneous amplitude, phase and frequency within a selection.
- **Cross-correlation.** Keep the same pair when switching between differences and time shifts. Select a trace across three linked views, inspect sub-sample delays and compare aligned waveforms.
- **Quality diagnostics.** Explore local SNR, PSNR, Pearson correlation, SSIM, per-shot errors and correlations, coherence and apparent dip. Preview changes while dragging and recompute at full resolution on release.
- **Coordinates.** Choose automatic, index or physical coordinates. See each axis's source, restore file values and undo a bulk change. Batch operations skip unconfirmed reference intervals.
- **Browsing and export.** Smoother playback, panel transitions and sidebar resizing, with a reduced-motion option. Analysis tools remember common parameters. Inspect high-resolution PNGs before saving, export matrices with coordinates and save trace-by-trace delays.

### v0.8.11 compared with v0.7.8

- Compare four sections in a 2 × 2 grid. Drag titles to reorder panels and double-click to inspect a section.
- Scrub through slices with live previews. Follow the main window or browse independently and send the selected slice back.
- Switch analysis pages without resizing the window. Minimize to the toolbar and press F6 to resume.
- Inspect aligned amplitudes in each plot header and expand the difference statistics on demand.
- Export spectral curves and regional tables as CSV, save matrices with JSON metadata, or export annotated measurements and three-panel comparisons.
- Match the workspace layout, swap panels with their annotations and compare multiple residuals on one scale.
- Choose how the main window adapts to data. Loading, restoring and clearing data now involve fewer layout changes. Equivalent Windows paths share one recent entry per variable.

### v0.7.8 compared with v0.6.10

- Explore amplitude spectra, time-frequency maps and f-k spectra. Switch datasets while viewing the corresponding section and spectrum together.
- Measure two points or resize a region to compare statistics. Inspect raw differences between aligned sections and adjust the difference color limits independently.
- Save data references, figure layouts and annotations in .svfig projects. Link shots, limits, ranges and magnifiers across panels. Overlay waveforms and customize legends.
- Refresh results with F5, distinguish identical filenames by folder and restore the previous group after clearing data with Ctrl+Z.
- Enjoy smoother sidebar and preview updates, reduced motion under Appearance and manual update checks in About.

### v0.6.10 compared with v0.5.0

- Start independent workspaces with Ctrl+N, restore sessions separately and cancel restoration from the startup screen.
- Combine shots from multiple datasets, scale type to each panel, optionally share axes and save personal figure templates.
- Edit arrows and magnifiers directly in the preview and adjust export colors separately. MATLAB script export was retired.
- Graphite Blue became the default theme. The start page offers comparison examples, playback speed sits next to Play and the 3D view has improved camera controls.

### v0.5.0

- **Cross-dimension comparison**: datasets no longer need identical shapes. A 3D volume can sit next to its own 2D common-shot slice (the 2D panel stays fixed while the volume sweeps), a 2D slice can overlay a single-trace waveform, and 3D + 2D + trace can be compared all at once — two slice panels, three waveform curves, the 3D panel as usual. Panel eligibility is decided per dimension; data that cannot produce a panel or match the time axis is rejected with a clear reason.
- **MATLAB script export**: slice / wiggle / waveform figures can be exported as a `.m` script with a companion `_data.mat` that rebuilds an editable figure in MATLAB (save it as a native `.fig` with `savefig`). Color map, physical size, fonts and figure language follow the export settings; Chinese captions switch to a CJK font automatically.
- **Recent files & session restore**: a top-bar "Recent" menu lists recently opened files and variables (long names elided in the middle, full path on hover). The current set of datasets is remembered on exit and restored on the next launch, including slice direction, position and the active panel; auto-restore can be disabled in the menu.
- **Import flow reworked to "choose variable first, then axis order"**: multi-variable files show a variable list first, then the axis-order dialog, with a single disk read per import (previously switching variables re-read the whole file and re-asked axis order). Single-variable files skip the list. Dragging in several files only asks on the first one; command-line launches never ask.
- **Readouts & feedback**: slice coordinate readouts moved to a bottom-right overlay (long file names no longer squeeze them to zero width); it hides automatically when the mouse leaves. The workspace refresh button spins once when clicked; screen curves now use color + line-style dual encoding, synchronized between the header legend and the waveform legend; animation durations and easing are unified (120 / 190 / 280 / 380 ms, ease-out).
- **More robust loading and export**: large files load on a worker thread with a cancellable progress bar (SEG-Y can be truly interrupted; `.npz` / `.mat` are single-shot calls, so cancel takes effect when the read finishes); SEG-Y files with irregular trace headers that must be read in full show an estimated memory footprint and ask before loading; failed exports delete the half-written file, and multi-figure failures are merged into one message.
- **Diagnostics**: new run logs and crash logs; uncaught exceptions record the full stack and offer to open the log folder; every error dialog has an "Open log" button.
- **Fixes**: slice widths in three-dataset comparison no longer become uneven (the third panel had a hidden minimum width caused by its title text, and even splitting used ratios instead of exact pixels); "Open file" no longer silently replaces the current dataset when one is loaded (it now asks compare or replace); the disabled primary button no longer looks clickable; very long names no longer stretch the "Recent" menu off-screen; SVG export no longer fails on newer Qt (PySide6 6.12), where paths and matrices are space-separated — a compatibility shim now handles both the old and the new syntax.
- **Engineering**: added GitHub Actions (Windows × Python 3.10 / 3.11 running the full test suite); pinned dependencies with `requirements.lock.txt`; the version number now has a single source (`make_version_info.py` generates the exe version resource from `__version__`). Tests grew from 125 to 198.

### v0.4.0

- **Publication figures**: added four-sided axes, inward / outward ticks, movable tick numbers and axis titles, Chinese / English figure text, custom or hidden axis titles, optional title, color-bar position and label switches, and transparent background. The color bar can be placed on the right or bottom, and a bottom bar preserves the slice plot's aspect ratio. Common-shot slices can use an offset axis. Added a separate wiggle slice figure export. Wiggle and waveform figures support per-dataset curve colors and line styles, with a show / hide legend option.
- **Figure parameters**: output by physical size and DPI; default font 14 pt and line width 1 pt, adjustable in 0.1 pt steps; separate major tick intervals for the horizontal and vertical axes, with an option to force the first and last tick values; larger spacing between tick numbers and tick marks, with end ticks fully visible; waveform export time range adjustable in 0.1 s steps; export preview with zoom and pan.
- **Color scale**: automatic mode now uses a P99 floor, with P95 / P98 / P99 / manual options. Exported figures use the same color scale, contrast and AGC settings as the on-screen view.
- **Export workflow**: the settings area scrolls on small screens; default output names do not collide with the current data source, and the source file is protected from accidental overwrite; a file suffix that does not match the selected format is rejected; multi-figure exports can be cancelled, keeping files already written.
- **Robustness**: NaN / Inf no longer affect the color scale, waveform peak or export bounds; zero-length dimensions are rejected; damaged `.npy` / `.npz` / `.mat` files produce a clear message; replacing a dataset in comparison mode requires the same shape, and a failed comparison import restores the previous data source panel.
- **Large files and caching**: reopening large `.mat` and SEG-Y / SU files reuses already-read data, and memory is released when data is cleared; a wait cursor and status message are shown while large files are opened, scanned or read.
- **Interaction**: dragging the reference line on a slice also updates the corresponding 3D slice (time slices stay fixed); the sidebar toggle now collapses all groups when any group is expanded.
- **Interface**: cleaned up redundant interface text by removing repeated descriptions and extra hints, making the settings area and export dialogs more compact.
- **Fixes**: fixed missing components that prevented PNG / SVG export in the packaged release; fixed end tick labels in exported figures being clipped or misaligned with their tick marks.
- **Dependencies**: `pyqtgraph ≥ 0.14`, `segyio ≥ 1.9.14`.

### v0.3.1

- 2D slices and 3D face textures use the same AGC, decimation and color-scale settings; time slices never apply AGC; comparison panels share one color-scale window.
- Slice reset only changes the view and no longer changes the selected trace.
- The slice area moves as one group; a single slice inside the group only swaps dataset order and can no longer be torn off alone; panels keep their normal width in comparison mode.
- Fixed stale images after clearing comparison data, panel resizing on hover, and window resizing when reordering by drag.
- Settings groups keep their scroll position when toggled; leaving a slice shows `—`; the on-screen legend is now a compact header legend.
- Collapsing the sidebar resizes the window by the same amount; changing layouts in fullscreen / maximized mode no longer exits it; restoring returns to the previous window size; tearing off a panel exits fullscreen.
- `.mat` / `.npz` serialization shows progress text.
- Contrast range extended to 10%–1000%.
- New Rose and Frosted Grey themes; new splash screen and faster startup; faster SEG-Y / SU file opening.

### v0.3.0

- Added multi-dataset comparison for up to three datasets of the same shape, with synchronized slices and target traces, and colors following dataset order.
- The waveform panel now uses time on the horizontal axis and amplitude on the vertical axis, with overlaid datasets in comparison mode.
- Added wiggle-only display, drag-and-drop import and import-intent confirmation.
- Export / conversion unified into whole volume, per-slice, slice figure and waveform figure; per-slice export supports slice ranges.
- 2D data automatically hides the 3D panel.
- Workspace changed to single-view / split-view modes with several preset layouts; panels can be torn off and docked back.
- Left settings now use an icon rail with configurable groups; window settings manage groups, themes, window sizing and split layouts.
- Added multiple interface themes and window sizing that follows the layout.

### v0.2.0

- Added export / format conversion for matrices and SEG-Y / SU, with confirmation before writing.
- Added per-slice export.
- Higher contrast values now produce a harder image.
- Display settings grouped by function; inapplicable controls are disabled.
- Slice interaction changed to left-drag pan, wheel zoom and double-click reset.
- NaN / Inf no longer break the color scale.
- Fixed wheel changes on controls and export dialogs that did not shrink back.

### v0.1.0

- First release: linked 3D volume / slice / waveform views, three orthogonal faces, sweep playback, color scale and AGC, wiggle overlay, `npy` / `npz` / `mat` / `sgy` / `su` readers, onedir packaging.

## License

[MIT](LICENSE)
