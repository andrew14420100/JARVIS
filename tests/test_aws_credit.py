from jarvis.system.aws_credit import credit_status

def test_aws_credit_within_100():
    s = credit_status(start_ts=0, now=30 * 86400)
    assert s["spent_is_estimate"] and 30 < s["spent_usd"] < 45
    assert s["remaining_usd"] > 50 and not s["protective_stop"]
    assert s["days_of_credit_left"] > 30

def test_aws_credit_protective_stop():
    s = credit_status(spent_usd=96.0)
    assert s["protective_stop"] and s["remaining_usd"] == 4.0
    assert 95 in s["thresholds_crossed_usd"]
