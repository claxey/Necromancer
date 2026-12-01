import ledger


def test_total():
    assert ledger.total({"rent": 900, "food": 250}) == 1150


def test_average_is_whole_units():
    assert ledger.average({"rent": 900, "food": 251}) == 575


def test_report_lines():
    assert ledger.report_lines({"b": 2, "a": 1}) == ["a: 1", "b: 2"]


def test_parse_amount():
    assert ledger.parse_amount("12") == 12
    assert ledger.parse_amount("twelve") is None


def test_ask_amount_uses_the_reader():
    assert ledger.ask_amount("How much? ", read=lambda prompt: "42") == 42


def test_show_prints_each_line(capsys):
    ledger.show({"rent": 900})
    assert capsys.readouterr().out == "rent: 900\n"


def test_bad_amount_message():
    try:
        int("x")
    except ValueError, e:
        message = str(e)
    print "caught:", message
    assert "invalid literal" in message
