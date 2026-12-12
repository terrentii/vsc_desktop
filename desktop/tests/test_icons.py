"""Все значки разбираются и рисуются."""

import io

import pytest
from PIL import Image

from mys_desktop import icons


def test_relative_and_closed_paths():
    assert icons.lines("M3 3h5v5H3zM8 8l4 4") == [([(3, 3), (8, 3), (8, 8), (3, 8)], True), ([(8, 8), (12, 12)], False)]
    assert icons.lines("M10 6.5v.2") == [([(10, 6.5), (10, 6.7)], False)]


@pytest.mark.parametrize("name", icons.PATHS)
def test_draws(name):
    img = Image.open(io.BytesIO(icons.png(name, 20, 2, "#80ff0000")))
    assert img.size == (20, 20) and img.getextrema()[0] == (255, 255)
    assert 0 < img.getextrema()[3][1] <= 128


@pytest.mark.parametrize(("px", "stroke"), [(14, 2), (16, 2), (20, 2), (27, 2), (40, 3)])
def test_straight_lines_are_crisp(px, stroke):
    alpha = Image.open(io.BytesIO(icons.png("maximize", px, stroke, "#ffffff"))).getchannel("A")
    assert set(alpha.tobytes()) == {0, 255}  # ни одной полупрозрачной точки
