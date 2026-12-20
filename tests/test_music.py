from handlers.music import _build_af, _parse_lrc, _synced_window, _to_latin


def test_parse_lrc_and_synced_window():
    sample = "\n".join([
        "[00:05.00] Line one",
        "[00:10.00] Line two",
        "[00:15.50] Line three",
        "[00:20.00] Line four",
        "[00:25.00] Line five",
        "[00:30.00] Line six",
    ])
    parsed = _parse_lrc(sample)
    assert len(parsed) == 6

    idx, block = _synced_window(parsed, 16.0)
    assert idx == 2  # Line three
    lines = block.splitlines()
    assert len(lines) == 5  # 2 past + current + 2 upcoming
    assert "**▸  Line three**" in lines[2]
    assert lines[0].startswith("-# Line one")
    assert lines[4].startswith("-# Line five")


def test_build_af_filters():
    assert _build_af("normal", [], 100) == ""
    af = _build_af("nightcore", ["extra_bass", "echo"], 120)
    assert "asetrate=48000*1.22" in af
    assert "equalizer=f=55" in af
    assert "aecho=" in af
    assert "volume=1.20" in af


def test_to_latin_hinglish():
    out = _to_latin("मेरा दिल तेरे लिए")
    assert all(ord(c) < 128 or c in "’‘“”—–…" for c in out)
    assert "mera" in out.lower()
    assert "dil" in out.lower()
    assert "tere" in out.lower()
    assert _to_latin("Hello world ♪") == "Hello world"
