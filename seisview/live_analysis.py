"""Bounded live previews. Only array operations run off the GUI thread."""
from . import analysis as calc
from .tasks import LatestTask as LivePreview


def spectrum_work(regions, dt, *, amplitude, time_frequency, start, length, spacing, morlet_omega=None,
                  fx_start=None, per_trace=False, edges=None):
    from . import frequency
    def work(check):
        if edges is not None:
            return [frequency.split(section, dt, edges, check) for section in regions.values()]
        if amplitude:
            return [(i, *calc.amplitude(data, dt, check)) for i, data in regions.items()]
        images = []
        for i, data in regions.items():
            check()
            try:
                if fx_start is not None:
                    image = frequency.fx(data, dt, fx_start, per_trace=per_trace, check=check)
                elif time_frequency and morlet_omega is not None:
                    image = calc.morlet(data[:, 0], dt, start, morlet_omega,
                                        allow_silent=True, check=check)
                elif time_frequency:
                    image = calc.spectrogram(data[:, 0], dt, start, length, allow_silent=True)
                else:
                    image = calc.fk(data, dt, spacing or 1., allow_silent=True)
            except ValueError as exc:
                raise ValueError(f"数据 {i+1} · {exc}") from exc
            images.append(image)
        return calc.common_reference(images)

    return work


def statistics_work(regions, ref):
    def work(check):
        results = []
        for k, values in regions.items():
            stats = calc.statistics(values, check)
            if k != ref:
                stats.update(calc.compare(regions[ref], values, check))
            results.append(stats)
        return results

    return work
