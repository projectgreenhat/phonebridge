import numpy as np

from phonebridge import video_fx
from phonebridge.video_fx import Background, compose, upright_rotation


def _img(w=1280, h=720):
    img = np.zeros((h, w, 3), dtype=np.uint8)
    img[: h // 2, : w // 2] = (255, 0, 0)  # red top-left quadrant marks orientation
    return img


def test_passthrough_16x9():
    out = compose(_img(), 0)
    assert out.shape == (720, 1280, 3) and out.flags["C_CONTIGUOUS"]
    assert out[10, 10, 0] > 200 and out[700, 1270, 0] < 50


def test_portrait_fill_has_no_bars():
    img = np.full((720, 1280, 3), 200, dtype=np.uint8)
    out = compose(img, 90)
    assert out.shape == (720, 1280, 3)
    assert out.min() > 150  # no black anywhere


def test_portrait_fit_is_pillarboxed():
    out = compose(_img(), 90, "fit")
    assert out.shape == (720, 1280, 3)
    assert out[:, :200].max() == 0 and out[:, -200:].max() == 0


def test_rotate_90_moves_marker_to_top_right():
    out = compose(_img(), 90, "fit")  # clockwise: top-left goes to top-right
    assert out[10, 700, 0] > 200 or out[10, 800, 0] > 200
    assert out[10, 480, 0] < 50


def test_mirror_moves_marker_right():
    out = compose(_img(), 0, mirror=True)
    assert out[10, 1270, 0] > 200 and out[10, 10, 0] < 50


def test_fill_crop_centre_is_42_percent():
    img = np.zeros((1280, 720, 3), dtype=np.uint8)
    cropped = video_fx.fill_crop(img)
    assert cropped.shape[:2] == (405, 720)
    top = cropped.base is img and (cropped.__array_interface__["data"][0] - img.__array_interface__["data"][0]) // (720 * 3)
    assert abs(top + 405 / 2 - 0.42 * 1280) <= 1


def test_upright_rotation_formula():
    assert upright_rotation(90, 0, "back") == 90
    assert upright_rotation(90, 90, "back") == 180
    assert upright_rotation(270, 0, "front") == 270
    assert upright_rotation(270, 90, "front") == 180
    assert upright_rotation(270, 270, "front") == 0
    assert upright_rotation(90, 270, "back") == 0


def test_background_none_passthrough():
    bg = Background()
    img = _img()
    assert bg.apply(img) is img


def test_background_missing_model_returns_input(tmp_path):
    bg = Background(tmp_path / "nope.tflite")
    bg.configure("blur")
    img = _img()
    assert bg.apply(img) is img
    assert bg.apply(img) is img  # second call: no retry storm


def test_background_bad_hash_refused(tmp_path):
    f = tmp_path / "m.tflite"; f.write_bytes(b"not the model")
    bg = Background(f)
    bg.configure("color", "#ff0000")
    img = _img()
    assert bg.apply(img) is img
