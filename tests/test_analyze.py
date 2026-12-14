from news_detective.analyze import analyse

S = 1000


def q(t, m, half=0.005):
    return (t * S, round(m - half, 4), round(m + half, 4))


def run(series, pub, recv, predicted=None):
    return analyse(series, pub * S, recv * S, pre_s=600, post_s=1800,
                   min_move=0.02, act_ms=500, predicted=predicted)


def test_market_moves_after_we_hear():
    series = [q(0, 0.40), q(1000, 0.40), q(1010, 0.45), q(1020, 0.50)]
    r = run(series, pub=995, recv=1000, predicted="up")
    assert r.moved and abs(r.move - 0.10) < 1e-9
    assert r.frac_at_recv == 0
    assert r.lag_start_ms == 10 * S and r.lag50_ms == 10 * S and r.lag90_ms == 20 * S
    assert abs(r.capture_oracle - (0.50 - 0.405)) < 1e-9
    assert r.capture_model == r.capture_oracle and r.direction_correct is True


def test_market_already_moved_before_we_hear():
    series = [q(0, 0.40), q(980, 0.50)]
    r = run(series, pub=990, recv=1000, predicted="up")
    assert r.frac_at_pub == 1 and r.frac_at_recv == 1
    assert r.lag50_ms == -20 * S
    assert r.capture_oracle < 0  # paid the spread for nothing


def test_down_move_wrong_prediction():
    series = [q(0, 0.60), q(1005, 0.50)]
    r = run(series, pub=1000, recv=1000, predicted="up")
    assert r.move < 0 and r.direction_correct is False
    assert r.capture_model < 0 < r.capture_oracle


def test_no_move_and_no_tape():
    assert not run([q(0, 0.5), q(1500, 0.51)], 1000, 1000).moved
    assert run([q(900, 0.5)], 1000, 1000).status == "no_tape"  # nothing before the pre window
