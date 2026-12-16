from shorts_engine.music import nearest_beat


def test_nearest_beat():
    beat, error = nearest_beat(1.04, [0, .5, 1, 1.5])
    assert beat == 1
    assert round(error) == 40

