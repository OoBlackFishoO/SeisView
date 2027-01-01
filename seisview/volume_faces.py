"""Prepare orthogonal textures without blocking Qt or accessing GL on a worker."""
from __future__ import annotations

from copy import copy
import logging

from . import render, style
from .display_pipeline import DisplayPipeline
from .tasks import LatestTask
from .volume import display_face

MODES = ("shot", "recv", "time")


def _prepare(sources, ref, settings, current, modes, missing, limits, check):
    ds = sources[ref]
    pipeline = DisplayPipeline()
    pipeline.face_clim_cache = limits
    textures = {}
    for mode in modes:
        check()
        if mode == ds.mode:
            # Match the displayed panel exactly, even with AGC or a shared scale.
            image, levels = current
        else:
            image = display_face(ds.vol, mode, ds.pos[mode], max_side=settings.decimation,
                                 agc_window=settings.agc_window_for(mode))
            levels = pipeline.clim_for_face(sources, mode, settings, ref, ds.mode,
                                            active_image=image, check=check)
        check()
        textures[mode] = render.to_rgba(render.face_orientation(image, mode),
                                        settings.cmap, levels, missing_color=missing)
    return textures, limits


class VolumeFaces:
    """Overlap disk reads with GL initialization. Only publish a consistent set.

    A new shot may arrive during a slow time-plane read. Keep the unchanged
    axes from that job and prepare only the latest missing planes next.
    """

    def __init__(self, host):
        self.host = host
        self.worker = LatestTask(host)
        self.busy = False
        self.ready = {}

    def cancel(self):
        self.worker.cancel()
        self.ready.clear()
        self.busy = False

    def refresh(self, settings):
        h = self.host
        view = h.view3d
        ref = h.reference_index
        ds = h.datasets[ref]
        if view is not None and view._vol is not ds.vol:
            view.set_volume(ds.vol)
        if self.busy:
            return
        current = h.pipeline.panel_image(ref, h.datasets, settings)
        missing = render.missing_rgba()
        keys = {}
        for mode in MODES:
            keys[mode] = (ref, mode == ds.mode, settings.cmap, missing, settings.decimation,
                          settings.agc_window_for(mode), settings.clim_mode,
                          settings.manual_halfwidth, settings.contrast,
                          tuple((id(d.vol), id(d.vol.data), d.pos[mode]) for d in h.datasets),
                          current[1] if mode == ds.mode else None)
        painted = view.face_keys if view is not None else {}
        changed = [m for m in MODES if painted.get(m) != keys[m]]
        needed = [m for m in changed if m not in self.ready or self.ready[m][0] != keys[m]]
        if not needed:
            if view is None:
                return  # The GL attach timer will call us again.
            if changed:
                pos = ds.pos
                view.update_faces(pos["shot"], pos["recv"], pos["time"],
                                  {m: self.ready[m][1] for m in changed})
                view.face_keys = keys
                if view.isHidden():
                    from .motion import Reveal
                    arriving = h._view3d_placeholder.isVisible()
                    h._view3d_placeholder.hide()
                    view.show()
                    if arriving:
                        Reveal.tint(h._view3d_slot, style.PANEL, .42, style.MOTION["reveal"])
                    h.status.notify("三维视图已就绪。")
            self.ready.clear()
            h._update_face_info()
            return

        sources = [copy(d) for d in h.datasets]
        for source in sources:
            source.pos = source.pos.copy()
        limits = h.pipeline.face_clim_cache.copy()
        self.busy = True

        def work(check):
            return _prepare(sources, ref, settings, current, needed, missing, limits, check)

        def publish(result):
            self.busy = False
            if not h.datasets or not h._content_shown["right"]:
                self.cancel()
                return
            if isinstance(result, Exception):
                self.ready.clear()
                logging.getLogger("seisview.volume").error("三维切片准备失败: %s", result)
                h._view3d_placeholder.setText("三维切片加载失败，请尝试增大抽稀。")
                h.status.notify("三维切片加载失败，请尝试增大抽稀。")
                return
            textures, levels = result
            h.pipeline.face_clim_cache = levels
            self.ready.update({m: (keys[m], image) for m, image in textures.items()})
            # Re-read the current positions, theme and limits before committing.
            self.refresh(h._display_settings())

        if h._gl_async:
            self.worker.submit(work, publish)
        else:
            publish(work(lambda: None))
