from tgpull import cli, tg


def test_no_arguments_means_saved_messages_and_reports_missing_login(monkeypatch, capsys, tmp_path):
    monkeypatch.setattr(tg, "SESSION_FILE", tmp_path / "none.session")
    assert cli.main([]) == 1
    assert "tg-pull login" in capsys.readouterr().err
    assert cli.main(["--again", "--onward"]) == 1


def test_first_word_is_a_command_or_a_chat():
    assert cli.with_command([]) == ["saved"]
    assert cli.with_command(["--onward"]) == ["saved", "--onward"]
    assert cli.with_command(["alice", "--last", "5"]) == ["chat", "alice", "--last", "5"]
    assert cli.with_command(["chats"]) == ["chats"]
    assert cli.with_command(["--help"]) == ["--help"]
    args = cli.build_parser().parse_args(cli.with_command(["Alice Client", "--from", "the chart"]))
    assert (args.query, args.words, args.last, args.unread) == ("Alice Client", "the chart", None, False)


def test_ranges_exclude_each_other(capsys):
    try:
        cli.main(["goblin", "--last", "3", "--since", "2h"])
    except SystemExit as exc:
        assert exc.code == 2
    assert "not allowed with argument" in capsys.readouterr().err


def test_unexpected_errors_are_one_line(monkeypatch, capsys):
    async def offline():
        raise ConnectionError("Connection to Telegram failed 5 time(s)")
    monkeypatch.setattr(cli, "connect", offline)
    assert cli.main(["status"]) == 1
    assert capsys.readouterr().err.strip() == (
        "tg-pull: can't reach Telegram (Connection to Telegram failed 5 time(s)). "
        "Check the internet connection and try again."
    )


def test_bad_time_is_a_clear_error(monkeypatch, capsys):
    assert cli.main(["chat", "goblin", "--since", "last week"]) == 1
    assert "can't read the time" in capsys.readouterr().err


def test_built_in_keys_unless_you_set_your_own(monkeypatch, tmp_path):
    from tgpull import config
    monkeypatch.delenv("TGPULL_API_ID", raising=False)
    monkeypatch.delenv("TGPULL_API_HASH", raising=False)
    monkeypatch.setattr(config, "CONFIG_DIR", tmp_path)
    monkeypatch.setattr(config, "CREDENTIALS_FILE", tmp_path / "credentials.json")
    assert config.own_credentials() is None
    assert config.load_credentials() == config.BUILT_IN

    config.save_credentials(config.Credentials(12345, "ab" * 16))
    assert config.load_credentials() == config.Credentials(12345, "ab" * 16)
