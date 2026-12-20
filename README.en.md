# SeisView

[中文](README.md) | English

SeisView is a desktop visualization and conversion tool for seismic data. It provides linked 3D volume, 2D slice and single-trace waveform views, multi-dataset comparison, and export of publication-ready figures and data files.

![Side-by-side comparison](assets/workspace-compare.png)

## Workspace in v0.6.10

- Launching again activates the last window used. Open a single file from the shell or command line to focus the window that already has it. For a new file, a populated workspace offers comparison, replacement or a separate window.
- Press **Ctrl+N** or use the arrow beside Open File to start an independent, empty workspace. Windows share recent files, appearance and figure templates. The main workspace has its own restore record. In an empty window, use **最近 → 恢复独立工作区** to reopen one of the last five independent workspaces.
- In [Settings → Startup and Windows](assets/startup-settings.png), turn off the [startup animation](assets/startup.png), disable automatic recovery or choose to start in a new window. An already open file still goes to its owner. Use `--new-window` to force a separate copy.
- Cancelling recovery preserves the previous snapshot. Some compressed formats finish their current read before cancellation takes effect.

### Browse and compare

1. On the [welcome screen](assets/workspace-welcome.png), reopen one of the three most recent entries, try one synthetic volume or compare two. In the comparison, B is twice A, so B − A matches A. To compare your own data, open two or three files together. Check variables, axis order and scales together. If the sampling intervals match, you can copy the first file’s scales to the remaining rows. The batch dialog uses milliseconds for the sampling interval and the sidebar uses seconds.
2. Choose the source and slice direction in the sidebar. Enter a zero-based index or drag the playback track. Click a section or enter the trace index beside the waveform. In the [raw values window](assets/workspace-values.png), click the curve, select a row or type the sample index to locate a value.
3. Difference compares two raw sections. With three sections, choose **2 − 1, 3 − 1 or 3 − 2** using the sidebar numbers. Single traces only participate in waveform comparisons. Sections must match in grid, slice, position and spacing. Confirm the origins, trace order and amplitude units for each file pair. Scroll to zoom, drag with the left button to pan and double-click to reset. All three panels share a window. Switching between aligned pairs preserves the window and updates the statistics. The limit is eight million samples per section.
4. Bookmarks store the main views, positions and display settings for the same ordered set of files and variables. Demo bookmarks last until exit.

![Linked difference inspection](assets/workspace-difference.png)

---

## Features

- **Data loading**: reads `.npy`, `.npz`, `.mat`, `.sgy` / `.segy` and `.su` files. Files can be dragged into the window or opened from the command line.
- **Linked views**: the 3D volume, common-shot slice, common-receiver slice, time slice and single-trace waveform stay linked. Selecting a face on the volume or a trace on a slice keeps the slice position and target trace consistent across views.
- **Multi-dataset comparison**: displays up to three datasets side by side, with synchronized slices and target traces. All panels share one color-scale window, and overlaid curves are colored by dataset order. Datasets of different dimensions can be mixed: a 3D volume next to its 2D slice, a 2D slice with a single-trace waveform overlay, or 3D + 2D + trace together.
- **Recent files & session restore**: the top-bar "Recent" menu lists recently opened files with their variable names (hover for the full path). The main workspace is restored by default when launching without a file.
- **Display controls**: density image or wiggle-only rendering, color-scale mode, contrast, AGC and render decimation. Controls that do not apply to the current view are disabled.
- **Sweep browsing**: the playhead or playback moves through slices continuously for inspecting lateral continuity.
- **Workspace layout**: single-view and split-view modes with several preset layouts. Panels can be reordered, torn off into floating windows, or docked back.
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
| `.npz` | NumPy multi-variable container; choose a variable |
| `.mat` | MATLAB v4 / v5 / v7; v7.3 (HDF5) is not supported |
| `.sgy` / `.segy` | Standard SEG-Y |
| `.su` | Seismic Unix, no file header |

When a `.npy` / `.npz` / `.mat` file is opened for the first time, SeisView asks for the physical meaning of each axis (shot, receiver, time) and remembers the setting per file.

![Confirm the axis order on first open](assets/设置维度轴.png)

### SEG-Y / SU notes

- The shot, receiver and time dimensions are taken from `FieldRecord`, the in-shot `TraceNumber` order and the samples.
- When sources and receivers are at different positions, the receiver axis represents the in-shot trace number, and a time slice is a shot/trace index plane.
- Reliable trace numbering preserves gaps as NaN. Review the summary when trace numbering is ambiguous.
- Regular datasets with supported encodings load on demand. Other files may require a full read.

## Interface and controls

Open [Settings](assets/workspace-settings.png) from the gear on the control panel. Graphite Blue and comfortable spacing are the defaults. Preview a theme or compact spacing and cancel to restore the previous appearance. Export colors stay independent of the interface theme.

Choose a panel combination in [Default Layout](assets/workspace-layout.png) and select its arrangement. The 3D view starts hidden by default. Drag headers to rearrange views. Press `F8` to focus on the main view while keeping playback controls. Press `F8` again or `Esc` to restore your layout.

| Area | Operation |
| --- | --- |
| Welcome | Open files, browse one sample or compare two |
| Top bar | Open file, recent files, clear data and export / convert when data is loaded |
| Data | Select a source, inspect raw values or expand physical scales to edit the sampling interval and receiver and shot spacing |
| Slice direction | Choose a common-shot, common-receiver or time slice |
| Density plot | Change the color map and contrast. Expand amplitude limits and decimation for more options. AGC exposes a window selector and does not apply to time slices |
| Waveform | Switch between off, overlay and wiggle only. Adjust trace count and gain when enabled. Normalize individual traces independently |
| Comparison | Add or remove sources and toggle index synchronization. If the data card is collapsed, select the current source here |
| Playback strip | Enter a slice index, drag to seek, step, play or pause. Change speed during playback. Turn off looping to stop at the last slice |
| 3D panel | Drag to rotate, wheel to zoom; click a face to switch to that slice |
| Slice panel | Left-drag to pan, wheel to zoom, double-click to reset; click to select the target trace |
| Waveform panel | Shows the current trace; overlays multiple datasets in comparison mode |
| Panel header | Drag to move or tear off; the slice group header moves all panels, while the inner `⇄` grip only swaps dataset order |

With single traces only, slice, density and playback controls disappear until you add section data.

![Main view with playback controls](assets/workspace-controls.png)

## Export and conversion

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

Choose a density style independently of the output dimensions. Opening the dialog still inherits workspace colors and limits. Thumbnails use sampled shot gathers. Check the proof before exporting. Both built-in styles start with the color bar hidden. Enable it manually to keep it visible across style changes.

| Style | Behavior |
| --- | --- |
| Paper | Grayscale, inward ticks and a top horizontal axis. Keeps the current layout. |
| Residual analysis | C shows raw B − A. All panels share a palette and limits and bypass AGC. Optional residual enhancement gives C its own symmetric P98 range. [Example](assets/residual-example.png) |
| My templates | Save, update, rename and delete local styles. The two most recently used appear beside the built-in styles. |

Multi-panel figures use standalone letters such as (a) and (b). Clear C = B − A in the three-panel layout to select C manually. Residuals require matching shapes, shot indices, dt, dx and ds, with up to eight million samples per panel. Confirm origins, trace order and amplitude units separately.

Draw multiple arrows and magnified insets on any density panel. Expand the proof to hide the settings. Drag arrow endpoints or move the entire line. Select a mark to edit color, stroke width and arrowhead size. Move the source and inset independently. Resize the sampled region with its corners, or drag inset corners to change magnification. Choose a rectangle, ellipse or circle and toggle the leader. Magnification ranges from 1.1× to 12×. The source region shrinks if needed to keep the inset inside its panel. [Example](assets/figure-annotations.png)

Use the arrow keys to nudge a selection, Delete to remove it and Ctrl+Z or Ctrl+Y to undo or redo. Marks stay with their data and layout until the dialog closes. Batch export of separate images has no shared annotations. Templates save dimensions, typography, colors, automatic limit settings and axis styling. They exclude data, captions, manual limits, annotations and layout.

Density plots open on the current view with Chinese labels, a top horizontal axis, inward ticks, a four-sided frame and no color bar. Common-shot sections measure distance from the midpoint of the receiver array using the receiver spacing. The vertical axis shows zero-based sample indices and can switch to seconds. [See a synthetic grayscale section](assets/section-example.png).

Colors and amplitude limits (CLim) follow the main view by default. Drag the slider right to narrow the range and increase contrast. P95, P98 and P99 estimate percentiles of absolute amplitudes from display samples. Enter a positive half-width for symmetric limits or specify both endpoints. Active AGC still applies. Values beyond the limits take the endpoint colors without changing the data. Reset restores the workspace colors and limits.

Press Ctrl+E. Select the figure type under Draw figures, or open Convert data to choose a whole volume or individual slices and [preview the raw values](assets/export-data.png).

For section and wiggle plots, select **1 × 2, 1 × 3 or 2 × 2**. Pick a source and a zero-based shot index S for each panel. For example, choose A/12, B/3, C/12 and A/20. You can also reuse one source throughout. Single traces use the waveform view. Each panel uses its own scale and the selected coordinates. Density plots share amplitude limits by default. Export writes one file without changing the main view. Choose the single-panel layout to return to the active slice.

**Share axes** (共享坐标轴) is optional for multi-panel sections and wiggle plots. Panels in the same row can share a vertical axis. A 2 × 2 figure can also share horizontal axes within each column. Tick marks remain on every panel. Titles and numbers appear along the selected outer edges. Each direction requires matching ranges, units and sampling. The preview reports which axes are shared. Saved templates remember the setting.

Choose a double-column figure (180 × 130 mm, 300 DPI), a single-column figure (90 × 70 mm, 600 DPI) or a widescreen presentation (1920 × 1080 PNG). Automatic sizing uses the physical width and height available to each panel. The preview shows the current point size, which stays the same when only DPI changes. For grayscale, follow a grayscale workspace or select grayscale for export only.

Presets keep the title, axis labels, time selection and destination. Choose a separate export color map without changing the workspace. Advanced settings include fonts, ticks and curve styles. When exporting multiple sections, switching preview sources keeps the selected batch intact.

Quick preview uses display samples and caps the longest side at 1200 px. Open the full-size preview for full sampling.

![Figure presets and preview](assets/figure-studio.png)

### Optional AI adjustments (beta)

Save a full Chat Completions HTTPS endpoint and model name in Settings, or enter both when opening [AI adjustments (beta)](assets/figure-assistant.png). Loopback services can also use HTTP. Check the service and enter any required API key. The key stays in the current export dialog and clears when you change the address.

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
- Wiggle and waveform figures support per-dataset curve colors and line styles, with a legend that can be shown or hidden.
- The waveform figure can export a selected time range, adjustable in 0.1 s steps.
- The export preview supports wheel zoom and drag-to-pan.

## Build the Windows application

Run `build.bat`; the output is:

```text
dist\SeisView\SeisView.exe
```

## Requirements

- Python 3.10+
- PySide6, pyqtgraph, PyOpenGL, numpy, scipy, segyio
- OpenGL 4.x for the 3D view (if unavailable, slice and waveform views still work and a message is shown in the right panel)

## Changelog

### v0.6.10

- The themed seismic animation runs during loading and fades when the workspace is ready. Reactivating a window skips the animation.
- Use Ctrl+N for an independent window or open selected variables there with their axis assignments and scales.
- Separate workspace histories protect the main session. Recovery uses one cancellable progress dialog for the entire set.

### v0.6.9

- Share axes in multi-panel section and wiggle figures. The setting applies to the preview, PNG and SVG and can be saved in a custom template.
- Open a recent file or an example from the welcome screen. Loading data restores the sidebar and its expanded groups.

### v0.6.0rc9 (preview)

- Scale type and stroke by physical panel size. Thin automatic horizontal ticks when labels crowd, preserving the zero of centered axes.
- Separate file selection from sample data. The two comparison volumes now differ only in amplitude.
- Keep sample coordinates fixed when moving a magnified inset.

### v0.6.0rc8 (preview)

- Graphite Blue is the new default. Manage appearance, panel visibility, default layouts and AI connection settings in one window.
- Focus mode keeps the playback strip visible. Enter slice and trace indices directly. Playback controls wrap to two rows in narrow windows.
- Link sample selection between plots and tables. Copy scales during batch import and expand detailed statistics during difference inspection.
- A narrower figure panel keeps layout and amplitude controls visible. Expand dimensions, labels and typography as needed.

### v0.6.0rc7 (preview)

- Residual panels share colors and limits by default. Separate contrast enhancement is optional.
- Save multiple named local templates. Use 1 × 2 for comparisons and the widescreen size for slides.
- Draw and edit arrows and magnified insets on single or multi-panel sections. Expand the preview for fine adjustments.

### v0.6.0rc6 (preview)

- Color bars are opt-in for all built-in figure styles. Sidebar groups keep a stable width and changes to display settings refresh only the affected views.
- The 3D panel now opens at an oblique angle. Manual interaction and reset interrupt ongoing camera animations. Axis labels have a contrast background.
- Run `SeisView.exe --desktop-check` on Windows for an interactive-window smoke test. It uses synthetic data, isolates settings, saves screenshots and a report to a fresh SeisView-check-* temporary directory, then exits automatically.

### v0.6.0rc5 (preview)

- Added four section styles, one reusable local template, standalone panel letters and single-section annotations.
- Removed the sidebar flash and retained the previous proof while rendering. Dragging highlights the drop area and commits the layout on release.

### v0.6.0rc4 (preview)

- Fixed alternating row contrast in the [raw sample table](assets/workspace-values.png). The sidebar now shows section icons only when collapsed. Click an icon to jump to its section.
- Added automatic sizing, centered distance and sample indices to section exports. Adjust amplitude limits independently of the workspace and share them across panels.

### v0.6.0rc3 (preview)

- Simplified the sidebar with expandable scale and rendering settings and a three-way waveform selector. Existing bookmarks still work.
- Moved speed and loop controls next to Play. Synchronized playback now continues beyond the end of the shorter source.

### v0.6.0rc2 (preview)

- Reorganized figure export and data conversion. Added multi-shot figures, raw sample previews and optional AI adjustments with undo.
- Removed MATLAB script export and retained MAT data import and export. Choose grayscale in the section color settings.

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
