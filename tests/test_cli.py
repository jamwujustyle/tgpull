from tgpull import cli, tg


def test_defaults_to_inbox_and_reports_missing_login(monkeypatch, capsys):
    monkeypatch.setattr(tg, "load_credentials", lambda: None)
    assert cli.main([]) == 1
    assert "tg-pull login" in capsys.readouterr().err
    assert cli.main(["--again"]) == 1


def test_chat_needs_a_mode(capsys):
    try:
        cli.main(["chat", "goblin"])
    except SystemExit as exc:
        assert exc.code == 2
    assert "one of the arguments --unread --last --since is required" in capsys.readouterr().err


def test_bad_time_is_a_clear_error(monkeypatch, capsys):
    assert cli.main(["chat", "goblin", "--since", "yesterday"]) == 1
    assert "can't read the time" in capsys.readouterr().err
