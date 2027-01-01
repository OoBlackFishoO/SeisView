"""Present only the changed parts of a workspace frame on the GUI thread."""
from __future__ import annotations

from dataclasses import dataclass

from PySide6 import QtGui

from . import style, view2d
from .volume import face_shape


@dataclass(frozen=True)
class PanelFrame:
    geometry: tuple
    pixels: tuple
    wiggle: tuple | None


class WorkspaceRenderer:
    """Track what is painted, independently of what is cached for analysis.

    No arrays or widgets are retained here. A single-source step can affect
    every color scale, but leaves the other planes and their axes intact.
    Hidden panels catch up once, immediately before becoming visible.
    """

    def __init__(self, host):
        self.host = host
        self.frames: dict[int, PanelFrame] = {}
        self.deferred: set[int] = set()
        self.trace_deferred = False
        self.trace_key = None
        self.stats_key = None

    def reset(self):
        self.host.probe.invalidate()
        self.frames.clear()
        self.deferred.clear()
        self.trace_deferred = False
        self.trace_key = None
        self.stats_key = None

    def draw(self, settings, *, colors_only=False, colors=None):
        h = self.host
        h.probe.invalidate()
        pipeline = h.pipeline
        pipeline.ensure_clim_count(len(h.datasets))
        pipeline.begin_frame(h.datasets, settings)
        shown = h.render_slots()
        shared = pipeline.scale_window(pipeline.shared_base_clim(h.datasets, settings), settings)
        pipeline.set_shared_clim(shared, h.active)
        self.deferred.intersection_update(shown)
        for k in shown:
            if h.section_grid.detail not in (None, k) or not h._content_shown["slice"]:
                self.deferred.add(k)
            else:
                self.present(k, settings, colors_only=colors_only,
                             rgba=colors.get(k) if colors else None)
        if not colors_only:
            h.section_grid.sync_axes()
            if h.active not in shown:
                self.stats_key = None
                pipeline.set_stats(h.vol.take_trace(h.pos["shot"], h.pos["recv"])[:, None])
            else:
                self.update_statistics(h.active, settings)

    def update_statistics(self, k, settings):
        h = self.host
        pipeline = h.pipeline
        if self.stats_key != pipeline.slice_keys[k]:
            sample = pipeline.samples.get(k)
            if sample is None:
                sample, _ = pipeline.processed_image(k, h.datasets, settings)
            pipeline.set_stats(sample)
            self.stats_key = pipeline.slice_keys[k]

    def reveal(self):
        h = self.host
        if not h.datasets or len(h.datasets) != len(h.panels):
            return
        if self.trace_deferred and h._content_shown["trace"]:
            h._refresh_trace()
        if self.deferred and h._content_shown["slice"]:
            settings = h._display_settings()
            for k in h.render_slots():
                if (k in self.deferred and h.section_grid.detail in (None, k)
                        and h.pipeline.slice_keys.get(k) == h.pipeline.slice_key(h.datasets[k], settings)):
                    self.present(k, settings)

    def present(self, k, settings, *, colors_only=False, rgba=None):
        h = self.host
        self.deferred.discard(k)
        ds, panel = h.datasets[k], h.panels[k]
        img, levels = h.pipeline.panel_image(k, h.datasets, settings)
        styles = view2d.screen_line_styles(len(h.datasets))
        pure = settings.pure_waveform
        wiggle = settings.wiggle_on or pure
        extent = ds.vol.extent_of(ds.mode)
        full = face_shape(ds.vol, ds.mode)
        xlabel, ylabel, suffix = ds.vol.axis_labels_of(ds.mode, ds.pos[ds.mode])
        frame = PanelFrame(
            (id(panel), ds.mode, full, extent, img.shape, xlabel, ylabel),
            (h.pipeline.slice_keys[k], settings.cmap, levels, style.GL_BG),
            (pure, settings.wiggle_traces, settings.wiggle_gain, styles[k]) if wiggle else None)
        prev = self.frames.get(k)
        if frame != prev:
            if prev and prev.geometry == frame.geometry and not (prev.wiggle or wiggle):
                if rgba is None:
                    panel.view.recolor(img, settings.cmap, levels)
                else:
                    panel.view.set_rgba(rgba)
            else:
                sets = [h.pipeline.wiggle_set(k, h.datasets, settings, styles)] if wiggle else None
                panel.view.set_slice(img, extent, settings.cmap, levels, xlabel, ylabel,
                                     full_shape=full, wiggle=settings.wiggle_traces if wiggle else 0,
                                     gain=settings.wiggle_gain, wiggle_sets=sets, show_image=not pure)
            self.frames[k] = frame
        if not colors_only:
            self._title(k, suffix, styles[k])
            h._update_reference_panel(k)

    def _title(self, k, suffix, line):
        h = self.host
        multi = len(h.datasets) > 1
        ds = h.datasets[k]
        title = f"{k+1} · {ds.display_name}"
        note = h._limit_note(ds) if multi else ""
        badge = h.panels[k].limit_note
        if note:
            badge.setText(note)
            css = f"color: {style.WARN}; font-weight: 600"
            if badge.styleSheet() != css:
                badge.setStyleSheet(css)
        badge.setVisible(bool(note))
        if multi and ds.vol.slice_index_range(ds.mode) <= 1:
            title += "（固定）"
        elif not note and not (h.chk_sync.isChecked() and ds.mode == h.mode
                  and ds.pos[ds.mode] == h._shown_pos(h.mode)):
            title += "　" + suffix
        h.panels[k].set_title(title, QtGui.QColor(line[0]).getRgb(), show=multi, line_style=line)
        h.panels[k].set_reorder_affordance(multi)
