from jarvis.system.aws_credit import credit_status

def test_aws_credit_within_100():
    s = credit_status(start_ts=0, now=30 * 86400)
    assert s["instance_type"] == "c7i-flex.large"
    assert s["spent_is_estimate"] and 65 < s["spent_usd"] < 80
    assert 20 < s["remaining_usd"] < 35 and not s["protective_stop"]
    assert 5 < s["days_of_credit_left"] < 20

def test_aws_credit_protective_stop():
    s = credit_status(spent_usd=96.0)
    assert s["protective_stop"] and s["remaining_usd"] == 4.0
    assert 95 in s["thresholds_crossed_usd"]
