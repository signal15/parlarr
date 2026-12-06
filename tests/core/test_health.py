from parlarr.core.health import CheckResult


def test_check_result_defaults_and_json() -> None:
    result = CheckResult(ok=True, message="Connected")
    assert result.details == {}
    detailed = CheckResult(ok=False, message="x", details={"status": 401, "audio": True})
    assert detailed.model_dump(mode="json") == {
        "ok": False,
        "message": "x",
        "details": {"status": 401, "audio": True},
    }
