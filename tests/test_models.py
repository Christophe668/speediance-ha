"""Model parsing edge cases."""

from custom_components.speediance.models import _int, _num, parse_workouts


def test_inf_nan_do_not_raise():
    assert _num(float("inf")) is None
    assert _num(float("nan")) is None
    assert _int(float("inf")) == 0
    assert _int(float("nan"), 7) == 7


def test_null_training_id_falls_back_to_id():
    (w,) = parse_workouts([{"trainingId": None, "id": 42, "title": "x"}])
    assert w.training_id == 42


def test_record_without_any_id_is_skipped():
    assert parse_workouts([{"trainingId": None, "id": None}, {"title": "y"}]) == []
    assert parse_workouts([{"trainingId": 0}]) == []
