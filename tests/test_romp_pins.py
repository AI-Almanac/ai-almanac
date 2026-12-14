"""Keep ROMP's git rev pinned identically across benchmark, analysis, and Modal."""

from __future__ import annotations

import re
import tomllib
from pathlib import Path

ROOT = Path(__file__).parents[1]
BENCHMARK_TOML = ROOT / "src/ai_almanac/envs/benchmark.pixi.toml"
ANALYSIS_TOML = ROOT / "src/ai_almanac/envs/analysis.pixi.toml"
ANALYSIS_LOCK = ROOT / "src/ai_almanac/envs/analysis.pixi.lock"
MODAL_APP = ROOT / "modal/app.py"


def _momp_rev(path: Path) -> str:
    data = tomllib.loads(path.read_text())
    return str(data["pypi-dependencies"]["momp"]["rev"])


def test_benchmark_and_analysis_envs_pin_same_romp_rev():
    bench_rev = _momp_rev(BENCHMARK_TOML)
    analysis_rev = _momp_rev(ANALYSIS_TOML)
    assert bench_rev == analysis_rev
    assert len(bench_rev) == 40
    assert bench_rev in ANALYSIS_LOCK.read_text()


def test_modal_romp_image_is_pinned_by_digest_matching_rev_comment():
    bench_rev = _momp_rev(BENCHMARK_TOML)
    text = MODAL_APP.read_text()
    assert re.search(r"romp@sha256:[0-9a-f]{64}", text)
    assert f"romp:sha-{bench_rev[:7]}" in text
