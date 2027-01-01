"""Prepare expensive playback frames off the GUI thread without moving the playhead early."""
from __future__ import annotations

from copy import copy
from concurrent.futures import ThreadPoolExecutor
import logging
import os

from . import render
from .sampling import section_sample
from .tasks import LatestTask
from .volume import compare_plan, display_face, face_shape


def _targets(datasets, active, sync, position):
    return tuple(min(position, ds.vol.slice_index_range(ds.mode)-1)
                 if sync or k == active else ds.pos[ds.mode]
                 for k, ds in enumerate(datasets))


def _prepare(pipeline, datasets, settings, visible, missing, check):
    """Work exclusively with private cache dictionaries and read-only volume views."""
    pipeline.begin_frame(datasets, settings)
    plan = compare_plan([ds.vol for ds in datasets])
    indices = tuple(k for k, ds in enumerate(datasets) if k in plan.render.get(ds.mode, ()))

    def plane(k):
        check()
        ds = datasets[k]
        window = settings.agc_window_for(ds.mode)
        img = display_face(ds.vol, ds.mode, ds.pos[ds.mode],
                           max_side=settings.decimation, agc_window=window)
        return k, img, window is not None, section_sample(img)

    def paint(k):
        check()
        image, limits = pipeline.panel_cache[k, False]
        return k, render.to_rgba(image, settings.cmap, limits, missing_color=missing)

    # Bounded parallelism for independent NumPy operations. Only this thread
    # mutates the staging pipeline. Large, unthinned frames stay serial.
    changed = [k for k in indices if (k, False) not in pipeline.raw_cache]
    largest = max((r*c for d in datasets for r, c in (face_shape(d.vol, d.mode),)), default=0)
    lanes = min(len(datasets), max(1, (os.cpu_count() or 2)-1))
    if largest > 2_000_000:
        lanes = 1
    with ThreadPoolExecutor(lanes, thread_name_prefix="seisview-frame") as pool:
        for k, img, agc, sample in pool.map(plane, changed):
            pipeline.raw_cache[k, False] = (img, agc)
            pipeline.samples[k] = sample
        check()
        pipeline.shared_base_clim(datasets, settings)
        for k in visible:
            pipeline.panel_image(k, datasets, settings)
        colors = dict(pool.map(paint, visible))
    check()
    return pipeline, colors


class Playback:
    """One frame in flight. Keep every playback frame and combine rapid user seeks."""

    def __init__(self, host):
        self.host = host
        self.worker = LatestTask(host)
        self.requested = None
        self.queued = None
        self.playing = False
        self.due = False

    def cancel(self):
        self.worker.cancel()
        self.requested = self.queued = None
        self.playing = self.due = False

    def finish_seek(self):
        if self.requested is not None and not self.playing:
            self.move(self.queued if self.queued is not None else self.requested)

    def step(self, delta, *, wrap=True):
        """Advance from the latest requested slice even if the plot is one frame behind."""
        h = self.host
        if not h.datasets:
            return
        h._show_live_workspace()
        if h._timer.isActive():
            h._stop()
        if h.tools.pending is not None:
            h.tools.flush_seek()
        current = self.queued if self.queued is not None else self.requested
        target = (h._shown_pos(h.mode) if current is None else current) + delta
        self.request(target % h._navigation_count() if wrap else target)

    def tick(self):
        h = self.host
        if not h.datasets:
            return
        if self.requested is not None:
            self.due = True
            return
        pos = h._shown_pos(h.mode) + 1
        if pos >= h._navigation_count():
            if not h.chk_loop.isChecked():
                h._stop()
                return
            pos = 0
        self.request(pos, playing=True)

    def _context(self):
        h = self.host
        return (h.active, h.chk_sync.isChecked(),
                tuple((id(d.vol), id(d.vol.data), d.mode, d.vol.sampling_key()) for d in h.datasets))

    def request(self, value, *, playing=False, final=False):
        h = self.host
        if not h.datasets:
            return
        value = min(max(0, int(value)), h._navigation_count()-1)
        if self.requested is not None:
            if self.requested == value:
                self.queued = None
                return
            if not final:
                self.queued = value
                return
            self.cancel()
        slots = h.render_slots()
        settings = h._display_settings()
        sync = h.chk_sync.isChecked()
        targets = _targets(h.datasets, h.active, sync, value)
        cost = sum(r*c for k, ds in enumerate(h.datasets)
                   if targets[k] != ds.pos[ds.mode] and k in slots
                   for r, c in (face_shape(ds.vol, ds.mode),))
        if cost < 120_000 or not slots or settings.wiggle_on or settings.pure_waveform:
            self.move(value)
            return
        self.requested = value
        self.playing = playing
        state = self._context()
        pipeline = h.pipeline.fork()
        sources = [copy(ds) for ds in h.datasets]
        for ds, pos in zip(sources, targets):
            ds.pos = {**ds.pos, ds.mode: pos}
        visible = tuple(k for k in slots if h.section_grid.detail in (None, k)
                        and h._content_shown["slice"])
        missing = render.missing_rgba()

        def publish(result):
            queued, due = self.queued, self.due
            self.requested = self.queued = None
            self.playing = self.due = False
            if state != self._context():
                return
            if isinstance(result, Exception):
                h._stop()
                logging.getLogger("seisview.playback").error("切片预览失败: %s", result)
                h.status.notify("切片预览失败，请增大抽稀或关闭自动增益。")
                return
            if settings != h._display_settings() or missing != render.missing_rgba():
                self.request(value if queued is None else queued, playing=playing)
                return
            self.move(value, prepared=result)
            if queued is not None:
                self.request(queued)
            elif due and h._timer.isActive():
                self.tick()

        self.worker.submit(
            lambda check: _prepare(pipeline, sources, settings, visible, missing, check), publish)

    def move(self, value, *, prepared=None):
        """Commit positions, colors, references, curves and labels together."""
        h = self.host
        if prepared is None:
            self.cancel()
        if not h.datasets:
            return
        value = min(max(0, int(value)), h._navigation_count()-1)
        positions = _targets(h.datasets, h.active, h.chk_sync.isChecked(), value)
        changed = False
        for ds, index in zip(h.datasets, positions):
            if ds.pos[ds.mode] != index:
                ds.pos[ds.mode] = index
                changed = True
        if changed:
            if prepared is not None:
                pipeline, colors = prepared
                h.pipeline.adopt(pipeline)
            else:
                colors = None
            h._refresh_all(sync_controls=False, colors=colors)
        else:
            h.playhead.set_position(h._shown_pos(h.mode))
        if h.slice_slider.value() != value:
            h.slice_slider.set_value(value)
