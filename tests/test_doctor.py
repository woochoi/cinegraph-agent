from cinegraph import doctor


def refuse(*_):
    raise ConnectionError("refused")


def test_healthy_model_passes():
    assert doctor.check_embedding(lambda *_: {"embeddings": [[0.1] * 768]})[0]
    assert run_one(lambda: doctor.check_chat(lambda *_: {"message": {"content": "서울"}})) == 0


def run_one(check):
    return doctor.run([("항목", check)])


def test_connection_failure_is_reported(capsys):
    assert run_one(lambda: doctor.check_embedding(refuse)) == 1
    out = capsys.readouterr().out
    assert "확인 필요" in out and "ConnectionError" in out


def test_key_value_is_never_printed(monkeypatch, capsys):
    monkeypatch.setenv("OPENAI_API_KEY", "dummy-value-for-test")
    run_one(doctor.check_api_key)
    out = capsys.readouterr().out
    assert "OPENAI_API_KEY" in out and "dummy-value-for-test" not in out


def test_missing_documents(tmp_path):
    assert doctor.check_documents(tmp_path)[0] is False


def test_leaked_reasoning_is_not_a_valid_answer():
    leaked = {"message": {"content": "Okay, so I need to figure out the answer. 서울 is the capital."}}
    assert not doctor.check_chat(lambda *_: leaked)[0]
