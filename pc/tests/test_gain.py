import numpy as np

from phonebridge.streams import apply_gain


def test_zero_db_passthrough_exact():
    pcm = np.array([0, 1, -1, 12345, -32768, 32767], dtype="<i2")
    assert np.array_equal(apply_gain(pcm, 0.0), pcm)


def test_plus_12_db_small_signal():
    pcm = np.array([100, -200, 1000, -1500], dtype="<i2")
    out = apply_gain(pcm, 12.0).astype(np.float64)
    assert np.allclose(out / pcm, 3.981, rtol=0.01)


def test_loud_input_never_clips():
    pcm = np.array([32767, -32768, 30000, -30000, 20000], dtype="<i2")
    for db in (6, 12, 30):
        out = apply_gain(pcm, db)
        assert out.dtype == np.dtype("<i2")
        assert np.abs(out.astype(np.int32)).max() < 32767


def test_sign_preserved_and_monotonic():
    pcm = np.arange(-32000, 32000, 997).astype("<i2")
    out = apply_gain(pcm, 20.0)
    assert np.all(np.sign(out) == np.sign(pcm))
    assert np.all(np.diff(out.astype(np.int32)) >= 0)


def test_gain_clamped():
    pcm = np.array([10], dtype="<i2")
    assert np.array_equal(apply_gain(pcm, 99.0), apply_gain(pcm, 30.0))
    assert np.array_equal(apply_gain(pcm, -5.0), pcm)
